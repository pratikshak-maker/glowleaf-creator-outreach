"""Gmail API integration: OAuth credentials, sending (threaded), reading, retries.

Nothing here fakes delivery. A send is only recorded as SENT_API_ACCEPTED when the
Gmail API returns a message id; every failure is raised to the caller.
"""
from __future__ import annotations

import base64
import html
import logging
import re
import threading
import time
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from typing import Any

from .config import GMAIL_SCOPES, settings
from . import db

log = logging.getLogger("glowleaf.gmail")

TOKEN_URI = "https://oauth2.googleapis.com/token"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
RETRYABLE_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "backendError"}


class GmailError(Exception):
    temporary = False


class GmailTemporaryError(GmailError):
    temporary = True


class GmailPermanentError(GmailError):
    temporary = False


class GmailAuthError(GmailPermanentError):
    """Credentials missing, revoked or expired — the user must reconnect Gmail."""


def get_refresh_token() -> str | None:
    return db.kv_get("google_refresh_token") or settings.google_refresh_token or None


def is_connected() -> bool:
    return bool(settings.gmail_configured and get_refresh_token())


def _credentials():
    from google.oauth2.credentials import Credentials

    if not settings.gmail_configured:
        raise GmailAuthError("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET are not configured.")
    refresh = get_refresh_token()
    if not refresh:
        raise GmailAuthError("Gmail is not connected. Use 'Connect Gmail' in the dashboard to authorise.")
    return Credentials(
        token=None, refresh_token=refresh, token_uri=TOKEN_URI,
        client_id=settings.google_client_id, client_secret=settings.google_client_secret, scopes=GMAIL_SCOPES,
    )


def _classify_http_error(exc: Exception) -> GmailError:
    from googleapiclient.errors import HttpError

    if isinstance(exc, HttpError):
        status = getattr(exc.resp, "status", 0)
        try:
            status = int(status)
        except (TypeError, ValueError):
            status = 0
        reason = ""
        try:
            reason = exc.error_details[0].get("reason", "") if exc.error_details else ""
        except Exception:
            pass
        msg = f"Gmail API HTTP {status}: {exc._get_reason() if hasattr(exc, '_get_reason') else exc}"
        if status in RETRYABLE_STATUS or (status == 403 and reason in RETRYABLE_REASONS):
            return GmailTemporaryError(msg)
        if status == 401:
            return GmailAuthError(msg)
        return GmailPermanentError(msg)
    return GmailTemporaryError(f"{type(exc).__name__}: {exc}")


class GmailService:
    """Thin, retrying wrapper around the Gmail REST API."""

    def __init__(self, max_attempts: int = 4, base_delay: float = 1.0):
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self._lock = threading.RLock()
        self._service = None
        self._last_send = 0.0

    # ---- plumbing ----
    def _svc(self):
        if self._service is None:
            from googleapiclient.discovery import build
            self._service = build("gmail", "v1", credentials=_credentials(), cache_discovery=False)
        return self._service

    def reset(self) -> None:
        with self._lock:
            self._service = None

    def _execute(self, make_request, what: str):
        from google.auth.exceptions import RefreshError

        last: GmailError | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                with self._lock:
                    return make_request(self._svc()).execute(num_retries=0)
            except GmailAuthError:
                raise
            except RefreshError as exc:
                self.reset()
                raise GmailAuthError(f"OAuth token refresh failed — reconnect Gmail. ({exc})") from exc
            except Exception as exc:  # HttpError, socket errors, etc.
                err = _classify_http_error(exc)
                if isinstance(err, GmailAuthError):
                    self.reset()
                    raise err from exc
                last = err
                if not err.temporary or attempt == self.max_attempts:
                    raise err from exc
                delay = self.base_delay * (2 ** (attempt - 1))
                log.warning("Gmail %s failed (attempt %s/%s): %s — retrying in %.1fs",
                            what, attempt, self.max_attempts, err, delay)
                self.reset()
                time.sleep(delay)
        raise last or GmailTemporaryError(f"Gmail {what} failed")

    def _rate_limit(self) -> None:
        gap = settings.send_min_interval_seconds
        wait = self._last_send + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last_send = time.monotonic()

    # ---- public API ----
    def get_profile_email(self) -> str:
        res = self._execute(lambda s: s.users().getProfile(userId="me"), "getProfile")
        return res.get("emailAddress", "")

    def send(self, *, to: str, subject: str, body_text: str, body_html: str | None = None,
             rfc_message_id: str, thread_id: str | None = None, in_reply_to: str | None = None,
             references: str | None = None) -> dict[str, str]:
        msg = EmailMessage()
        sender = settings.sender_email or db.kv_get("gmail_email") or ""
        msg["From"] = formataddr((settings.sender_name, sender)) if sender else settings.sender_name
        msg["To"] = to
        msg["Subject"] = subject
        msg["Message-ID"] = rfc_message_id
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = references or in_reply_to
        msg.set_content(body_text)
        if body_html:
            msg.add_alternative(body_html, subtype="html")
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        body: dict[str, Any] = {"raw": raw}
        if thread_id:
            body["threadId"] = thread_id
        self._rate_limit()
        res = self._execute(lambda s: s.users().messages().send(userId="me", body=body), "send")
        if not res.get("id"):
            raise GmailPermanentError("Gmail accepted the request but returned no message id.")
        return {"id": res["id"], "threadId": res.get("threadId", thread_id or "")}

    def find_by_rfc_message_id(self, rfc_message_id: str) -> dict | None:
        """Used for crash recovery: was a message with this Message-ID already sent?"""
        q = f"rfc822msgid:{rfc_message_id.strip('<>')}"
        res = self._execute(lambda s: s.users().messages().list(userId="me", q=q, includeSpamTrash=False),
                            "find")
        msgs = res.get("messages") or []
        return msgs[0] if msgs else None

    def list_inbox_message_ids(self, newer_than_days: int = 3, max_results: int = 100) -> list[dict]:
        q = f"in:inbox newer_than:{newer_than_days}d -from:me"
        res = self._execute(lambda s: s.users().messages().list(userId="me", q=q, maxResults=max_results),
                            "list")
        return res.get("messages") or []

    def get_message(self, message_id: str) -> dict:
        res = self._execute(lambda s: s.users().messages().get(userId="me", id=message_id, format="full"), "get")
        return parse_gmail_message(res)

    def get_rfc_message_id(self, message_id: str) -> str | None:
        res = self._execute(lambda s: s.users().messages().get(
            userId="me", id=message_id, format="metadata", metadataHeaders=["Message-ID"]), "get-metadata")
        for h in res.get("payload", {}).get("headers", []):
            if h.get("name", "").lower() == "message-id":
                return h.get("value")
        return None

    def mark_read(self, message_id: str) -> None:
        self._execute(lambda s: s.users().messages().modify(
            userId="me", id=message_id, body={"removeLabelIds": ["UNREAD"]}), "modify")


# ---------------------------------------------------------------------------
# Message parsing helpers (pure)
# ---------------------------------------------------------------------------

def _b64(data: str) -> str:
    if not data:
        return ""
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad).decode("utf-8", errors="replace")


def _html_to_text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", "", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s)


def _walk(part: dict, out: dict) -> None:
    mime = part.get("mimeType", "")
    data = part.get("body", {}).get("data")
    if mime == "text/plain" and data and "plain" not in out:
        out["plain"] = _b64(data)
    elif mime == "text/html" and data and "html" not in out:
        out["html"] = _b64(data)
    for p in part.get("parts", []) or []:
        _walk(p, out)


def parse_gmail_message(res: dict) -> dict:
    payload = res.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    bodies: dict[str, str] = {}
    _walk(payload, bodies)
    text = bodies.get("plain") or _html_to_text(bodies.get("html", "")) or res.get("snippet", "")
    from_name, from_addr = parseaddr(headers.get("from", ""))
    return {
        "id": res.get("id"),
        "threadId": res.get("threadId"),
        "labelIds": res.get("labelIds", []),
        "internalDate": res.get("internalDate"),
        "from": from_addr.lower(),
        "from_name": from_name,
        "to": headers.get("to", ""),
        "subject": headers.get("subject", ""),
        "rfc_message_id": headers.get("message-id"),
        "in_reply_to": headers.get("in-reply-to"),
        "references": headers.get("references"),
        "auto_submitted": headers.get("auto-submitted", ""),
        "body_text": text,
    }


_QUOTE_MARKERS = [
    re.compile(r"^\s*On .{0,300}wrote:\s*$", re.I),
    re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}", re.I),
    re.compile(r"^\s*From:\s.+", re.I),
    re.compile(r"^\s*_{5,}\s*$"),
]


def strip_quoted_reply(text: str) -> str:
    """Keep only the new part of a reply (drop quoted history and '>' lines)."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    kept: list[str] = []
    for i, line in enumerate(lines):
        if any(p.match(line) for p in _QUOTE_MARKERS):
            break
        # Gmail sometimes wraps "On ... wrote:" across two lines
        if i + 1 < len(lines) and re.match(r"^\s*On .{0,300}$", line, re.I) and lines[i + 1].strip().endswith("wrote:"):
            break
        if line.lstrip().startswith(">"):
            continue
        kept.append(line)
    out = "\n".join(kept).strip()
    return out or (text or "").strip()


_gmail_singleton: GmailService | None = None


def get_gmail() -> GmailService:
    global _gmail_singleton
    if _gmail_singleton is None:
        _gmail_singleton = GmailService()
    return _gmail_singleton


def set_gmail(service: Any) -> None:
    """Dependency injection hook for tests."""
    global _gmail_singleton
    _gmail_singleton = service
