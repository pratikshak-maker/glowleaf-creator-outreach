"""Campaign orchestration: launch, idempotent sending, inbox processing, reminders,
escalations, deadline handling and the single consolidated summary."""
from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from email.utils import make_msgid
from typing import Any, Callable

from . import db
from .classifier import ClassifierUnavailable, Classification, get_classifier
from .config import settings
from .emails import (creator_email, deadline_exception_email, escalation_email, summary_email, to_html,
                     validation_report_email)
from .excel_validator import ValidationResult, validate_workbook
from .gmail_client import GmailAuthError, GmailError, get_gmail, is_connected, strip_quoted_reply
from . import negotiation as N

log = logging.getLogger("glowleaf.outreach")

# Injectable clock (tests move time forward).
clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)

engine_lock = threading.RLock()
MAX_SEND_ATTEMPTS = 5
MANAGER_KINDS = {"ESCALATION", "SUMMARY", "DEADLINE_EXCEPTION", "VALIDATION_REPORT", "TEST"}
CREATOR_REPLY_KINDS = {"CLARIFICATION", "OFFER_CONFIRM", "MAX_COUNTER", "CONFIRMATION", "REJECTION",
                       "DECLINE_ACK", "UNCLEAR_CLOSE", "ESCALATION_ACK"}
INVITE_TAG_RE = re.compile(r"\[([A-Za-z0-9][A-Za-z0-9_-]{0,39})\]")
OPT_OUT_RE = re.compile(r"\b(unsubscribe|stop (e-?mailing|contacting|sending)|remove me|do not (e-?mail|contact)|"
                        r"don'?t (e-?mail|contact)|no more (e-?mails|emails))\b", re.I)
AUTO_REPLY_RE = re.compile(r"^(auto(matic)?[ -]?reply|out of (the )?office|autoreply|away from)", re.I)


class DuplicateLaunchError(Exception):
    pass


class SuppressedRecipientError(Exception):
    pass


class GmailNotConnectedError(Exception):
    pass


def _ts(dt: datetime | None = None) -> str:
    return (dt or clock()).astimezone(timezone.utc).isoformat(timespec="seconds")


def _sender_domain() -> str:
    addr = settings.sender_email or db.kv_get("gmail_email") or "glowleaf.local"
    return addr.rsplit("@", 1)[-1]


# ===========================================================================
# Validation & launch
# ===========================================================================

def validate_upload(content: bytes) -> ValidationResult:
    existing = [r["invite_id"] for r in db.query("SELECT invite_id FROM invitations")]
    suppressed = [r["email"] for r in db.query("SELECT email FROM suppressions")] + \
                 [r["email"] for r in db.query("SELECT email FROM creators WHERE do_not_contact = 1")]
    result = validate_workbook(content, existing, suppressed)
    if result.workbook_hash and db.query_one("SELECT 1 AS x FROM campaigns WHERE workbook_hash = ?",
                                             (result.workbook_hash,)):
        from .excel_validator import Issue
        result.errors.append(Issue("Workbook", None, None,
                                   "This exact workbook has already been launched. Duplicate launches are blocked."))
        result.ok = False
    return result


def create_campaign(content: bytes, filename: str) -> dict[str, Any]:
    """Validate again server-side and persist the campaign atomically. Sends nothing."""
    if not is_connected():
        raise GmailNotConnectedError("Connect Gmail before launching a campaign.")
    result = validate_upload(content)
    if not result.ok:
        return {"ok": False, "validation": result.to_dict()}

    campaign_id = "CMP-" + uuid.uuid4().hex[:8].upper()
    names = sorted({i["campaign"] for i in result.invitations})
    campaign_name = " / ".join(names)
    now = _ts()
    creators = {c["creator_id"]: c for c in result.creators}
    try:
        with db.tx() as conn:
            conn.execute(
                "INSERT INTO campaigns(campaign_id, campaign_name, workbook_name, workbook_hash, created_at, status) "
                "VALUES (?,?,?,?,?, 'LAUNCHING')", (campaign_id, campaign_name, filename, result.workbook_hash, now))
            for c in result.creators:
                conn.execute(
                    "INSERT INTO creators(creator_id, name, email, niche, standard_fee, max_fee, do_not_contact, updated_at) "
                    "VALUES (?,?,?,?,?,?,0,?) ON CONFLICT(creator_id) DO UPDATE SET name=excluded.name, "
                    "email=excluded.email, niche=excluded.niche, standard_fee=excluded.standard_fee, "
                    "max_fee=excluded.max_fee, updated_at=excluded.updated_at",
                    (c["creator_id"], c["name"], c["email"], c["niche"], c["standard_fee"], c["max_fee"], now))
            for inv in result.invitations:
                c = creators[inv["creator_id"]]
                suppressed = db_is_suppressed(conn, c["email"])
                conn.execute(
                    "INSERT INTO invitations(invite_id, campaign_id, creator_id, creator_name, creator_email, "
                    "campaign_name, deliverables, post_deadline, manager_email, standard_fee, max_fee, current_offer, "
                    "status, stage, decline_reason, last_activity, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (inv["invite_id"], campaign_id, c["creator_id"], c["name"], c["email"], inv["campaign"],
                     inv["deliverables"], inv["post_deadline"], inv["manager_email"], c["standard_fee"], c["max_fee"],
                     None, "DECLINED" if suppressed else "QUEUED", N.CLOSED if suppressed else "NOT_SENT",
                     "DO_NOT_CONTACT (previous opt-out)" if suppressed else None, now, now))
            db.audit(conn, "CAMPAIGN_CREATED", actor="manager", campaign_id=campaign_id,
                     details={"file": filename, "invitations": len(result.invitations)})
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            raise DuplicateLaunchError("This workbook or one of its invite IDs was already launched.") from exc
        raise
    return {"ok": True, "campaign_id": campaign_id, "campaign_name": campaign_name,
            "validation": result.to_dict()}


def db_is_suppressed(conn, email: str) -> bool:
    email = (email or "").lower()
    return conn.execute(
        "SELECT 1 FROM suppressions WHERE email = ? UNION SELECT 1 FROM creators WHERE lower(email)=? AND do_not_contact=1",
        (email, email)).fetchone() is not None


def launch_campaign(campaign_id: str) -> None:
    """Send the initial invitations. Safe to call repeatedly (idempotent)."""
    with engine_lock:
        invs = db.query("SELECT * FROM invitations WHERE campaign_id = ? AND status IN ('QUEUED','SEND_FAILED') "
                        "ORDER BY invite_id", (campaign_id,))
        for inv in invs:
            try:
                send_initial(inv)
            except GmailAuthError as exc:
                log.error("Launch halted, Gmail auth problem: %s", exc)
                db.audit_now("LAUNCH_HALTED_AUTH", campaign_id=campaign_id, details=str(exc))
                break
            except Exception as exc:  # recorded on the email row already
                log.warning("Initial send failed for %s: %s", inv["invite_id"], exc)
        launched = _ts()
        deadline = _ts(clock() + timedelta(minutes=settings.campaign_deadline_minutes))
        with db.tx() as conn:
            conn.execute("UPDATE campaigns SET status='ACTIVE', launched_at=COALESCE(launched_at, ?), "
                         "deadline_at=COALESCE(deadline_at, ?) WHERE campaign_id=? AND status='LAUNCHING'",
                         (launched, deadline, campaign_id))
            db.audit(conn, "CAMPAIGN_LAUNCHED", campaign_id=campaign_id)


def send_initial(inv: dict[str, Any]) -> None:
    subject, body = creator_email("INITIAL", inv)
    send_tracked(idem_key=f"{inv['invite_id']}:INITIAL", kind="INITIAL", to=inv["creator_email"], subject=subject,
                 body=body, invite_id=inv["invite_id"], campaign_id=inv["campaign_id"])


# ===========================================================================
# Idempotent, tracked sending
# ===========================================================================

def send_tracked(*, idem_key: str, kind: str, to: str, subject: str, body: str, invite_id: str | None = None,
                 campaign_id: str | None = None, thread_id: str | None = None, in_reply_to: str | None = None,
                 references: str | None = None) -> dict[str, Any]:
    """Send exactly once per idempotency key. Records every attempt and failure."""
    if kind not in MANAGER_KINDS:
        for addr in [a.strip() for a in to.split(",")]:
            if db.is_suppressed(addr):
                raise SuppressedRecipientError(f"{addr} is on the do-not-contact list")

    gmail = get_gmail()
    now = _ts()
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM email_messages WHERE idempotency_key = ?", (idem_key,)).fetchone()
        row = dict(row) if row else None
        if row and row["delivery_status"] in ("SENT_API_ACCEPTED", "DELIVERED_REPLY_RECEIVED", "BOUNCED",
                                              "FAILED_PERMANENT"):
            return row  # already handled — never send twice
        if row and row["attempts"] >= MAX_SEND_ATTEMPTS:
            conn.execute("UPDATE email_messages SET delivery_status='FAILED_PERMANENT', updated_at=? WHERE id=?",
                         (now, row["id"]))
            row["delivery_status"] = "FAILED_PERMANENT"
            return row
        if row is None:
            rfc_id = make_msgid(idstring=re.sub(r"[^A-Za-z0-9]", "", idem_key)[:40], domain=_sender_domain())
            cur = conn.execute(
                "INSERT INTO email_messages(rfc_message_id, thread_id, invite_id, campaign_id, sender, recipient, subject, "
                "body, in_reply_to, references_hdr, direction, kind, idempotency_key, delivery_status, attempts, "
                "timestamp, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?, 'OUTBOUND', ?, ?, 'PENDING', 0, ?, ?) RETURNING id",
                (rfc_id, thread_id, invite_id, campaign_id, settings.sender_email or db.kv_get("gmail_email"), to,
                 subject, body, in_reply_to, references, kind, idem_key, now, now))
            new_id = dict(cur.fetchone())["id"]
            row = dict(conn.execute("SELECT * FROM email_messages WHERE id = ?", (new_id,)).fetchone())
            previously_attempted = False
        else:
            previously_attempted = row["attempts"] > 0 or row["delivery_status"] == "PENDING"
        conn.execute("UPDATE email_messages SET delivery_status='PENDING', attempts=attempts+1, updated_at=? WHERE id=?",
                     (now, row["id"]))

    # Crash recovery: a previous attempt may have reached Gmail before we recorded it.
    if previously_attempted:
        try:
            found = gmail.find_by_rfc_message_id(row["rfc_message_id"])
        except GmailError:
            found = None
        if found:
            return _mark_sent(row, found["id"], found.get("threadId") or row["thread_id"])

    try:
        res = gmail.send(to=row["recipient"], subject=row["subject"], body_text=row["body"],
                         body_html=to_html(row["body"]), rfc_message_id=row["rfc_message_id"],
                         thread_id=row["thread_id"], in_reply_to=row["in_reply_to"], references=row["references_hdr"])
    except GmailError as exc:
        status = "FAILED_TEMPORARY" if exc.temporary else "FAILED_PERMANENT"
        with db.tx() as conn:
            conn.execute("UPDATE email_messages SET delivery_status=?, error=?, updated_at=? WHERE id=?",
                         (status, str(exc)[:1000], _ts(), row["id"]))
            db.audit(conn, "EMAIL_SEND_FAILED", invite_id=invite_id, campaign_id=campaign_id,
                     details={"kind": kind, "status": status, "error": str(exc)[:500]})
            if kind == "INITIAL" and invite_id:
                conn.execute("UPDATE invitations SET status='SEND_FAILED', last_activity=? "
                             "WHERE invite_id=? AND status IN ('QUEUED','SEND_FAILED')", (_ts(), invite_id))
        if not exc.temporary and kind == "INITIAL" and invite_id:
            _escalate_send_failure(invite_id, str(exc))
        raise
    return _mark_sent(row, res["id"], res.get("threadId"))


def _mark_sent(row: dict[str, Any], gmail_id: str, thread_id: str | None) -> dict[str, Any]:
    now = _ts()
    with db.tx() as conn:
        conn.execute("UPDATE email_messages SET delivery_status='SENT_API_ACCEPTED', message_id=?, thread_id=?, "
                     "error=NULL, updated_at=?, timestamp=? WHERE id=?",
                     (gmail_id, thread_id, now, now, row["id"]))
        _apply_sent_effects(conn, row["kind"], row["invite_id"], row["campaign_id"], thread_id, now)
        db.audit(conn, "EMAIL_SENT", invite_id=row["invite_id"], campaign_id=row["campaign_id"],
                 details={"kind": row["kind"], "gmail_id": gmail_id, "to": row["recipient"]})
        out = dict(conn.execute("SELECT * FROM email_messages WHERE id = ?", (row["id"],)).fetchone())
    return out


def _apply_sent_effects(conn, kind: str, invite_id: str | None, campaign_id: str | None,
                        thread_id: str | None, now: str) -> None:
    if kind == "INITIAL" and invite_id:
        conn.execute("UPDATE invitations SET status='PENDING', stage='INVITED', current_offer=standard_fee, "
                     "thread_id=?, last_outbound_at=?, last_activity=? WHERE invite_id=? "
                     "AND status IN ('QUEUED','SEND_FAILED')", (thread_id, now, now, invite_id))
    elif kind == "REMINDER" and invite_id:
        conn.execute("UPDATE invitations SET reminder_count=reminder_count+1, last_outbound_at=?, last_activity=? "
                     "WHERE invite_id=?", (now, now, invite_id))
    elif kind in CREATOR_REPLY_KINDS and invite_id:
        conn.execute("UPDATE invitations SET last_outbound_at=?, last_activity=? WHERE invite_id=?",
                     (now, now, invite_id))
    elif kind == "ESCALATION" and invite_id:
        conn.execute("UPDATE invitations SET escalation_sent=1, last_activity=? WHERE invite_id=?", (now, invite_id))
    elif kind == "SUMMARY" and campaign_id:
        conn.execute("UPDATE campaigns SET summary_sent_at=?, status='COMPLETED', completed_at=COALESCE(completed_at, ?) "
                     "WHERE campaign_id=?", (now, now, campaign_id))
    elif kind == "DEADLINE_EXCEPTION" and campaign_id:
        conn.execute("UPDATE campaigns SET deadline_exception_sent_at=? WHERE campaign_id=?", (now, campaign_id))


def _escalate_send_failure(invite_id: str, error: str) -> None:
    """An invitation that cannot be sent at all is a manager decision (e.g. bad address)."""
    inv = db.query_one("SELECT * FROM invitations WHERE invite_id=?", (invite_id,))
    if not inv or inv["status"] in N.TERMINAL_STATUSES:
        return
    reason = f"The invitation email could not be delivered to the creator: {error[:300]}"
    with db.tx() as conn:
        conn.execute("UPDATE invitations SET status='ESCALATED', stage='CLOSED', escalation_reason=?, last_activity=? "
                     "WHERE invite_id=?", (reason, _ts(), invite_id))
        conn.execute("INSERT INTO negotiation_history(invite_id, decision, status_after, timestamp) VALUES (?,?,?,?)",
                     (invite_id, f"Send failure escalated: {error[:200]}", "ESCALATED", _ts()))
    _send_escalation(invite_id, creator_message="(no reply — delivery failure)", ai_reason="n/a",
                     intent="DELIVERY_FAILURE", reason=reason, requested_fee=None)


def retry_failed_sends() -> int:
    """Retry temporary failures (exponential backoff happens inside the Gmail client)."""
    rows = db.query("SELECT * FROM email_messages WHERE direction='OUTBOUND' AND "
                    "delivery_status IN ('FAILED_TEMPORARY') AND attempts < ? ORDER BY id", (MAX_SEND_ATTEMPTS,))
    stale = db.query("SELECT * FROM email_messages WHERE direction='OUTBOUND' AND delivery_status='PENDING' "
                     "AND updated_at < ?", (_ts(clock() - timedelta(minutes=5)),))
    n = 0
    for row in rows + stale:
        try:
            send_tracked(idem_key=row["idempotency_key"], kind=row["kind"], to=row["recipient"],
                         subject=row["subject"], body=row["body"], invite_id=row["invite_id"],
                         campaign_id=row["campaign_id"], thread_id=row["thread_id"],
                         in_reply_to=row["in_reply_to"], references=row["references_hdr"])
            n += 1
        except SuppressedRecipientError:
            with db.tx() as conn:
                conn.execute("UPDATE email_messages SET delivery_status='CANCELLED_DO_NOT_CONTACT', updated_at=? "
                             "WHERE id=?", (_ts(), row["id"]))
        except GmailAuthError:
            raise
        except GmailError:
            pass
    # Exhausted temporary failures for initial invites become escalations.
    for row in db.query("SELECT * FROM email_messages WHERE kind='INITIAL' AND delivery_status='FAILED_TEMPORARY' "
                        "AND attempts >= ?", (MAX_SEND_ATTEMPTS,)):
        with db.tx() as conn:
            conn.execute("UPDATE email_messages SET delivery_status='FAILED_PERMANENT' WHERE id=?", (row["id"],))
        _escalate_send_failure(row["invite_id"], row["error"] or "repeated temporary failures")
    return n


# ===========================================================================
# Creator replies (threaded)
# ===========================================================================

def _thread_headers(invite_id: str) -> tuple[str | None, str | None, str | None]:
    """thread_id, In-Reply-To, References for the next message in this invitation's thread."""
    inv = db.query_one("SELECT thread_id FROM invitations WHERE invite_id=?", (invite_id,))
    msgs = db.query("SELECT rfc_message_id FROM email_messages WHERE invite_id=? AND rfc_message_id IS NOT NULL "
                    "AND kind NOT IN ('ESCALATION','SUMMARY','DEADLINE_EXCEPTION') "
                    "AND delivery_status NOT IN ('FAILED_PERMANENT','FAILED_TEMPORARY','PENDING') ORDER BY timestamp, id",
                    (invite_id,))
    ids = [m["rfc_message_id"] for m in msgs if m["rfc_message_id"]]
    last = ids[-1] if ids else None
    return (inv or {}).get("thread_id"), last, " ".join(ids[-10:]) if ids else None


def send_creator_email(kind: str, invite_id: str, key_suffix: str) -> None:
    inv = db.query_one("SELECT * FROM invitations WHERE invite_id=?", (invite_id,))
    subject, body = creator_email(kind, inv)
    thread_id, in_reply_to, refs = _thread_headers(invite_id)
    send_tracked(idem_key=f"{invite_id}:{kind}:{key_suffix}", kind=kind, to=inv["creator_email"], subject=subject,
                 body=body, invite_id=invite_id, campaign_id=inv["campaign_id"], thread_id=thread_id,
                 in_reply_to=in_reply_to, references=refs)


def _send_escalation(invite_id: str, *, creator_message: str, ai_reason: str, intent: str, reason: str,
                     requested_fee: int | None) -> None:
    inv = db.query_one("SELECT * FROM invitations WHERE invite_id=?", (invite_id,))
    subject, body = escalation_email(inv, creator_message, ai_reason, intent, reason, requested_fee)
    try:
        send_tracked(idem_key=f"{invite_id}:ESCALATION", kind="ESCALATION", to=inv["manager_email"], subject=subject,
                     body=body, invite_id=invite_id, campaign_id=inv["campaign_id"])
    except GmailError as exc:
        log.warning("Escalation email for %s failed (will retry): %s", invite_id, exc)


# ===========================================================================
# Inbox processing
# ===========================================================================

def process_inbox() -> int:
    gmail = get_gmail()
    handled = 0
    for ref in gmail.list_inbox_message_ids():
        if handled >= settings.max_inbound_per_tick:
            break  # keep each cycle short (serverless time limits); the rest are picked up next cycle
        gid = ref["id"]
        if db.query_one("SELECT 1 AS x FROM processed_inbound WHERE gmail_message_id=?", (gid,)):
            continue
        if db.query_one("SELECT 1 AS x FROM email_messages WHERE message_id=? AND direction='OUTBOUND'", (gid,)):
            continue
        msg = gmail.get_message(gid)
        try:
            if handle_inbound(msg):
                handled += 1
        except ClassifierUnavailable as exc:
            log.warning("Classifier unavailable, will retry message %s: %s", gid, exc)
            db.kv_set("last_classifier_error", f"{_ts()} {exc}")
            # Surface it on the dashboard; the reply stays unprocessed and is retried next cycle.
            raise
    if handled:
        db.kv_set("last_classifier_error", None)
    return handled


def _record_processed(gid: str, invite_id: str | None, outcome: str) -> None:
    with db.tx() as conn:
        conn.execute("INSERT OR IGNORE INTO processed_inbound(gmail_message_id, invite_id, outcome, processed_at) "
                     "VALUES (?,?,?,?)", (gid, invite_id, outcome, _ts()))


def _store_inbound(msg: dict, invite_id: str | None, campaign_id: str | None, body: str, status: str) -> None:
    with db.tx() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO email_messages(message_id, rfc_message_id, thread_id, invite_id, campaign_id, sender, "
            "recipient, subject, body, direction, kind, delivery_status, timestamp, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?, 'INBOUND', 'INBOUND', ?, ?, ?)",
            (msg["id"], msg.get("rfc_message_id"), msg.get("threadId"), invite_id, campaign_id, msg.get("from"),
             msg.get("to"), msg.get("subject"), body[:20000], status, _ts(), _ts()))
        conn.execute("UPDATE email_messages SET delivery_status=?, updated_at=? WHERE message_id=?",
                     (status, _ts(), msg["id"]))


def _match_invitation(msg: dict) -> dict | None:
    if msg.get("threadId"):
        inv = db.query_one("SELECT * FROM invitations WHERE thread_id=?", (msg["threadId"],))
        if inv:
            return inv
        em = db.query_one("SELECT invite_id FROM email_messages WHERE thread_id=? AND invite_id IS NOT NULL "
                          "AND direction='OUTBOUND' AND kind NOT IN ('ESCALATION','SUMMARY','DEADLINE_EXCEPTION') LIMIT 1",
                          (msg["threadId"],))
        if em:
            return db.query_one("SELECT * FROM invitations WHERE invite_id=?", (em["invite_id"],))
    for tag in INVITE_TAG_RE.findall(msg.get("subject") or ""):
        inv = db.query_one("SELECT * FROM invitations WHERE upper(invite_id)=upper(?)", (tag,))
        if inv:
            return inv
    sender = (msg.get("from") or "").lower()
    if sender:
        rows = db.query("SELECT * FROM invitations WHERE lower(creator_email)=? AND status='PENDING' "
                        "ORDER BY created_at DESC", (sender,))
        if len(rows) == 1:
            return rows[0]
    return None


def _is_bounce(msg: dict) -> bool:
    sender = (msg.get("from") or "").lower()
    return sender.startswith("mailer-daemon@") or sender.startswith("postmaster@")


def handle_inbound(msg: dict) -> bool:
    """Process one incoming Gmail message. Returns True if it changed an invitation."""
    gid = msg["id"]
    own = (settings.sender_email or db.kv_get("gmail_email") or "").lower()
    if own and msg.get("from") == own:
        _record_processed(gid, None, "IGNORED_OWN_MESSAGE")
        return False

    if _is_bounce(msg):
        return _handle_bounce(msg)

    inv = _match_invitation(msg)
    body = strip_quoted_reply(msg.get("body_text", ""))
    if inv is None:
        # Privacy: unrelated inbox mail is never stored — only sender + subject, for traceability.
        _store_inbound(msg, None, None, "", "UNMATCHED")
        _record_processed(gid, None, "UNMATCHED")
        db.audit_now("INBOUND_UNMATCHED", details={"from": msg.get("from"), "subject": msg.get("subject")})
        return False

    iid = inv["invite_id"]
    # Sender verification: only the rostered creator can move their own negotiation.
    if (msg.get("from") or "").lower() != inv["creator_email"].lower():
        _store_inbound(msg, iid, inv["campaign_id"], body, "UNVERIFIED_SENDER")
        _record_processed(gid, iid, "IGNORED_UNVERIFIED_SENDER")
        db.audit_now("INBOUND_UNVERIFIED_SENDER", invite_id=iid, details={"from": msg.get("from")})
        return False

    _mark_thread_delivered(iid)

    if AUTO_REPLY_RE.match(msg.get("subject") or "") or (msg.get("auto_submitted") or "no").lower() not in ("", "no"):
        _store_inbound(msg, iid, inv["campaign_id"], body, "AUTO_REPLY_IGNORED")
        _record_processed(gid, iid, "AUTO_REPLY_IGNORED")
        return False

    if inv["status"] != N.PENDING:
        # Closed or not yet contacted: log it, honour opt-outs, do not renegotiate.
        _store_inbound(msg, iid, inv["campaign_id"], body, "RECEIVED_AFTER_CLOSE")
        if OPT_OUT_RE.search(body):
            _suppress(inv, gid)
        with db.tx() as conn:
            conn.execute("UPDATE invitations SET last_response=?, last_inbound_at=?, last_activity=? WHERE invite_id=?",
                         (body[:500], _ts(), _ts(), iid))
        _record_processed(gid, iid, "LOGGED_AFTER_CLOSE")
        return False

    _store_inbound(msg, iid, inv["campaign_id"], body, "RECEIVED")
    classification: Classification = get_classifier().classify(
        body=body, creator_name=inv["creator_name"], campaign=inv["campaign_name"], deliverables=inv["deliverables"],
        current_offer=inv["current_offer"], stage=inv["stage"])
    return apply_decision(inv["invite_id"], gid, body, classification)


def apply_decision(invite_id: str, gid: str, body: str, c: Classification) -> bool:
    with engine_lock:
        with db.tx() as conn:
            if conn.execute("SELECT 1 FROM processed_inbound WHERE gmail_message_id=?", (gid,)).fetchone():
                return False  # duplicate delivery of the same message
            inv = dict(conn.execute("SELECT * FROM invitations WHERE invite_id=?", (invite_id,)).fetchone())
            if inv["status"] != N.PENDING:
                conn.execute("INSERT INTO processed_inbound VALUES (?,?,?,?)", (gid, invite_id, "LOGGED_AFTER_CLOSE", _ts()))
                return False
            state = N.InvitationState(
                standard_fee=inv["standard_fee"], max_fee=inv["max_fee"],
                current_offer=inv["current_offer"] or inv["standard_fee"], stage=inv["stage"], status=inv["status"],
                clarification_count=inv["clarification_count"], max_counter_sent=bool(inv["max_counter_sent"]))
            d = N.decide(state, c, settings.classification_min_confidence)
            N.check_invariants(state, d)
            now = _ts()
            conn.execute(
                "UPDATE invitations SET status=?, stage=?, current_offer=?, agreed_fee=COALESCE(?, agreed_fee), "
                "clarification_count=COALESCE(?, clarification_count), max_counter_sent=COALESCE(?, max_counter_sent), "
                "escalation_reason=COALESCE(?, escalation_reason), decline_reason=COALESCE(?, decline_reason), "
                "last_response=?, last_inbound_at=?, last_activity=? WHERE invite_id=?",
                (d.status, d.stage, d.current_offer, d.agreed_fee, d.clarification_count,
                 None if d.max_counter_sent is None else int(d.max_counter_sent), d.escalation_reason,
                 d.decline_reason, body[:500], now, now, invite_id))
            conn.execute(
                "INSERT INTO negotiation_history(invite_id, inbound_message_id, creator_message, classified_intent, "
                "requested_fee, ai_json, offer_made, decision, status_after, timestamp) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (invite_id, gid, body[:5000], c.intent, c.requested_fee, c.model_dump_json(),
                 d.current_offer if d.email in (N.EMAIL_OFFER_CONFIRM, N.EMAIL_MAX_COUNTER) else None,
                 f"Rule {d.rule}: {d.decision}", d.status, now))
            conn.execute("INSERT INTO processed_inbound VALUES (?,?,?,?)", (gid, invite_id, f"RULE_{d.rule}", now))
            if d.opt_out:
                conn.execute("INSERT OR IGNORE INTO suppressions(email, reason, invite_id, created_at) VALUES (?,?,?,?)",
                             (inv["creator_email"].lower(), "Creator opted out", invite_id, now))
                conn.execute("UPDATE creators SET do_not_contact=1 WHERE lower(email)=?", (inv["creator_email"].lower(),))
            db.audit(conn, "DECISION", invite_id=invite_id, campaign_id=inv["campaign_id"],
                     details={"rule": d.rule, "intent": c.intent, "requested_fee": c.requested_fee,
                              "status": d.status, "offer": d.current_offer})

    # Side effects after commit (each idempotent, each retried on failure).
    if d.email and not d.opt_out:
        try:
            send_creator_email(d.email, invite_id, gid)
        except (GmailError, SuppressedRecipientError) as exc:
            log.warning("Reply email %s for %s failed: %s", d.email, invite_id, exc)
    if d.escalate:
        _send_escalation(invite_id, creator_message=body, ai_reason=c.reason, intent=c.intent,
                         reason=d.escalation_reason or "", requested_fee=c.requested_fee)
    _mark_read_quietly(gid)
    return True


def _suppress(inv: dict, gid: str) -> None:
    with db.tx() as conn:
        conn.execute("INSERT OR IGNORE INTO suppressions(email, reason, invite_id, created_at) VALUES (?,?,?,?)",
                     (inv["creator_email"].lower(), "Opt-out received after invitation closed", inv["invite_id"], _ts()))
        conn.execute("UPDATE creators SET do_not_contact=1 WHERE lower(email)=?", (inv["creator_email"].lower(),))
        db.audit(conn, "OPT_OUT_AFTER_CLOSE", invite_id=inv["invite_id"])


def _mark_thread_delivered(invite_id: str) -> None:
    with db.tx() as conn:
        conn.execute("UPDATE email_messages SET delivery_status='DELIVERED_REPLY_RECEIVED', updated_at=? "
                     "WHERE invite_id=? AND direction='OUTBOUND' AND delivery_status='SENT_API_ACCEPTED' "
                     "AND kind NOT IN ('ESCALATION','SUMMARY','DEADLINE_EXCEPTION')", (_ts(), invite_id))


def _mark_read_quietly(gid: str) -> None:
    try:
        get_gmail().mark_read(gid)
    except Exception as exc:
        log.debug("mark_read failed for %s: %s", gid, exc)


def _handle_bounce(msg: dict) -> bool:
    gid = msg["id"]
    row = None
    if msg.get("threadId"):
        row = db.query_one("SELECT * FROM email_messages WHERE thread_id=? AND direction='OUTBOUND' "
                           "ORDER BY id DESC LIMIT 1", (msg["threadId"],))
    if row is None:
        for tag in INVITE_TAG_RE.findall((msg.get("subject") or "") + " " + (msg.get("body_text") or "")[:2000]):
            row = db.query_one("SELECT * FROM email_messages WHERE upper(invite_id)=upper(?) AND direction='OUTBOUND' "
                               "ORDER BY id DESC LIMIT 1", (tag,))
            if row:
                break
    _store_inbound(msg, row["invite_id"] if row else None, row["campaign_id"] if row else None,
                   msg.get("body_text", "")[:3000] if row else "", "BOUNCE_NOTICE")
    _record_processed(gid, row["invite_id"] if row else None, "BOUNCE")
    if not row:
        return False
    with db.tx() as conn:
        conn.execute("UPDATE email_messages SET delivery_status='BOUNCED', error=?, updated_at=? WHERE id=?",
                     ("Bounce notice received from mail server", _ts(), row["id"]))
        db.audit(conn, "EMAIL_BOUNCED", invite_id=row["invite_id"], details={"kind": row["kind"]})
    if row["invite_id"] and row["kind"] not in MANAGER_KINDS:
        inv = db.query_one("SELECT * FROM invitations WHERE invite_id=?", (row["invite_id"],))
        if inv and inv["status"] == N.PENDING:
            _escalate_send_failure(inv["invite_id"], f"{row['kind']} email bounced (undeliverable address)")
    return True


# ===========================================================================
# Reminders, deadline, summary
# ===========================================================================

def _awaiting_creator(inv: dict) -> bool:
    if inv["status"] != N.PENDING or inv["stage"] not in N.AWAITING_STAGES or not inv["last_outbound_at"]:
        return False
    # A reply that arrived but is still waiting to be classified (e.g. Claude API down) means the
    # creator HAS responded: never remind them or mark them NO_RESPONSE.
    if db.query_one("SELECT 1 AS x FROM email_messages e WHERE e.invite_id=? AND e.direction='INBOUND' "
                    "AND e.delivery_status='RECEIVED' AND NOT EXISTS (SELECT 1 FROM processed_inbound p "
                    "WHERE p.gmail_message_id = e.message_id)", (inv["invite_id"],)):
        return False
    li, lo = db.parse_ts(inv["last_inbound_at"]), db.parse_ts(inv["last_outbound_at"])
    return li is None or li < lo


def _close_no_response(conn, inv: dict, why: str) -> None:
    conn.execute("UPDATE invitations SET status='NO_RESPONSE', stage='CLOSED', last_activity=? WHERE invite_id=?",
                 (_ts(), inv["invite_id"]))
    conn.execute("INSERT INTO negotiation_history(invite_id, decision, status_after, timestamp) VALUES (?,?,?,?)",
                 (inv["invite_id"], f"Rule I: {why}", "NO_RESPONSE", _ts()))
    db.audit(conn, "NO_RESPONSE", invite_id=inv["invite_id"], campaign_id=inv["campaign_id"])


def run_reminders() -> None:
    interval = timedelta(minutes=settings.reminder_interval_minutes)
    now = clock()
    for inv in db.query("SELECT * FROM invitations WHERE status='PENDING'"):
        if not _awaiting_creator(inv) or now - db.parse_ts(inv["last_outbound_at"]) < interval:
            continue
        if db.is_suppressed(inv["creator_email"]):
            with db.tx() as conn:
                conn.execute("UPDATE invitations SET status='DECLINED', stage='CLOSED', decline_reason='OPT_OUT' "
                             "WHERE invite_id=?", (inv["invite_id"],))
            continue
        if inv["reminder_count"] < 1:
            _send_reminder(inv)
        else:
            with db.tx() as conn:
                _close_no_response(conn, inv, "No reply after the single reminder.")


def _send_reminder(inv: dict) -> None:
    subject, body = creator_email("REMINDER", inv)
    thread_id, in_reply_to, refs = _thread_headers(inv["invite_id"])
    try:
        send_tracked(idem_key=f"{inv['invite_id']}:REMINDER", kind="REMINDER", to=inv["creator_email"],
                     subject=subject, body=body, invite_id=inv["invite_id"], campaign_id=inv["campaign_id"],
                     thread_id=thread_id, in_reply_to=in_reply_to, references=refs)
    except GmailError as exc:
        log.warning("Reminder for %s failed: %s", inv["invite_id"], exc)


def _accounted(inv: dict) -> bool:
    return inv["status"] in ("CONFIRMED", "DECLINED", "NO_RESPONSE") or \
        (inv["status"] == "ESCALATED" and inv["escalation_sent"] == 1)


def run_deadlines() -> None:
    now = clock()
    hard_stop_extra = timedelta(minutes=2 * settings.reminder_interval_minutes)
    for camp in db.query("SELECT * FROM campaigns WHERE status='ACTIVE' AND deadline_at IS NOT NULL"):
        deadline = db.parse_ts(camp["deadline_at"])
        if now < deadline:
            continue
        cid = camp["campaign_id"]
        if not camp["deadline_exception_sent_at"]:
            pending = [i for i in db.query("SELECT * FROM invitations WHERE campaign_id=?", (cid,))
                       if not _accounted(i)]
            for inv in pending:
                if inv["status"] == N.PENDING and _awaiting_creator(inv) and inv["reminder_count"] >= 1:
                    with db.tx() as conn:
                        _close_no_response(conn, inv, "Deadline reached; reminder already sent, no reply.")
                elif inv["status"] == N.PENDING and _awaiting_creator(inv) and inv["reminder_count"] == 0 \
                        and not db.is_suppressed(inv["creator_email"]):
                    _send_reminder(inv)
            still = [i for i in db.query("SELECT * FROM invitations WHERE campaign_id=?", (cid,)) if not _accounted(i)]
            if still:
                managers = sorted({i["manager_email"] for i in still})
                subject, body = deadline_exception_email(camp, still, camp["deadline_at"])
                try:
                    send_tracked(idem_key=f"{cid}:DEADLINE_EXCEPTION", kind="DEADLINE_EXCEPTION",
                                 to=", ".join(managers), subject=subject, body=body, campaign_id=cid)
                except GmailError as exc:
                    log.warning("Deadline exception email failed: %s", exc)
            else:
                with db.tx() as conn:
                    conn.execute("UPDATE campaigns SET deadline_exception_sent_at=? WHERE campaign_id=?",
                                 (_ts(), cid))
        if now >= deadline + hard_stop_extra:
            # Hard stop: don't wait forever. Close what qualifies, report the rest honestly.
            for inv in db.query("SELECT * FROM invitations WHERE campaign_id=? AND status='PENDING'", (cid,)):
                if _awaiting_creator(inv) and inv["reminder_count"] >= 1:
                    with db.tx() as conn:
                        _close_no_response(conn, inv, "Processing window closed after the single reminder.")
            maybe_send_summary(cid, force=True)


def maybe_send_summary(campaign_id: str, force: bool = False) -> bool:
    camp = db.query_one("SELECT * FROM campaigns WHERE campaign_id=?", (campaign_id,))
    if not camp or camp["summary_sent_at"] or camp["status"] != "ACTIVE":
        return False
    invs = db.query("SELECT * FROM invitations WHERE campaign_id=? ORDER BY invite_id", (campaign_id,))
    if not invs:
        return False
    if not all(_accounted(i) for i in invs) and not force:
        return False
    completed = _ts()
    subject, body = summary_email(camp, invs, completed)
    managers = sorted({i["manager_email"] for i in invs})
    try:
        send_tracked(idem_key=f"{campaign_id}:SUMMARY", kind="SUMMARY", to=", ".join(managers), subject=subject,
                     body=body, campaign_id=campaign_id)
    except GmailError as exc:
        log.warning("Summary email failed (will retry): %s", exc)
        return False
    return True


def run_summaries() -> None:
    for camp in db.query("SELECT campaign_id FROM campaigns WHERE status='ACTIVE' AND summary_sent_at IS NULL"):
        maybe_send_summary(camp["campaign_id"])


# ===========================================================================
# Scheduler tick
# ===========================================================================

def tick() -> dict[str, Any]:
    """One monitoring cycle. Each step is isolated so one failure doesn't block the others."""
    report: dict[str, Any] = {"at": _ts(), "errors": []}
    if not is_connected():
        report["errors"].append("Gmail not connected")
        db.kv_set("last_tick", json.dumps(report))
        return report
    if not acquire_lease("tick", seconds=120):
        report["skipped"] = "another monitoring cycle is running"
        return report
    try:
        return _tick_locked(report)
    finally:
        release_lease("tick")


def acquire_lease(name: str, seconds: int) -> bool:
    """Cross-process mutex stored in the DB (works on SQLite and Postgres, and across serverless instances)."""
    now = _ts(datetime.now(timezone.utc))
    until = _ts(datetime.now(timezone.utc) + timedelta(seconds=seconds))
    with db.tx() as conn:
        row = conn.execute(
            "INSERT INTO kv(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value "
            "WHERE kv.value IS NULL OR kv.value < ? RETURNING key", (f"lease:{name}", until, now)).fetchone()
    return row is not None


def release_lease(name: str) -> None:
    with db.tx() as conn:
        conn.execute("DELETE FROM kv WHERE key = ?", (f"lease:{name}",))


def _tick_locked(report: dict[str, Any]) -> dict[str, Any]:
    with engine_lock:
        # Resume campaigns interrupted mid-launch (e.g. server restart).
        for camp in db.query("SELECT campaign_id FROM campaigns WHERE status='LAUNCHING'"):
            _safe(report, "launch", lambda c=camp: launch_campaign(c["campaign_id"]))
        _safe(report, "inbox", lambda: report.__setitem__("inbound_processed", process_inbox()))
        _safe(report, "retries", retry_failed_sends)
        _safe(report, "reminders", run_reminders)
        _safe(report, "deadlines", run_deadlines)
        _safe(report, "summaries", run_summaries)
    db.kv_set("last_tick", json.dumps(report))
    return report


def _safe(report: dict, step: str, fn: Callable[[], Any]) -> None:
    try:
        fn()
    except Exception as exc:
        log.exception("Tick step %s failed", step)
        report["errors"].append(f"{step}: {type(exc).__name__}: {exc}")


def send_validation_report(errors: list[dict], filename: str, recipients: list[str]) -> dict:
    subject, body = validation_report_email(errors, filename)
    key = f"VALIDATION:{uuid.uuid4().hex[:10]}"
    return send_tracked(idem_key=key, kind="VALIDATION_REPORT", to=", ".join(recipients), subject=subject, body=body)
