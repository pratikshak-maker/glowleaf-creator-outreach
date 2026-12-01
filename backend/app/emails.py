"""Email templates. Commercial numbers are always filled in by code, never by the AI."""
from __future__ import annotations

import html
from datetime import date, datetime
from typing import Any

SIGNATURE = "Best,\nGlowleaf Team"


def inr(amount: int | None) -> str:
    if amount is None:
        return "-"
    # Indian digit grouping: 1,50,000
    s = str(int(amount))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return f"₹{s}"


def nice_date(iso: str) -> str:
    try:
        d = date.fromisoformat(iso[:10])
    except (ValueError, TypeError):
        return iso
    return f"{d.day} {d.strftime('%B %Y')}"


def _first_name(name: str) -> str:
    return (name or "there").split()[0]


def to_html(text: str) -> str:
    body = html.escape(text).replace("\n", "<br>")
    return (f'<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.55;color:#1f2a24">'
            f"{body}</div>")


def creator_email(kind: str, inv: dict[str, Any]) -> tuple[str, str]:
    """Return (subject, text_body) for a creator-facing email."""
    iid, name = inv["invite_id"], _first_name(inv["creator_name"])
    campaign = inv["campaign_name"]
    offer = inv.get("current_offer")
    tag = f"[{iid}]"
    brief = (f"- Campaign: Glowleaf {campaign}\n- Deliverables: {inv['deliverables']}\n"
             f"- Posting deadline: {nice_date(inv['post_deadline'])}")

    if kind == "INITIAL":
        subject = f"{tag} Glowleaf Creator Collaboration – {campaign}"
        body = (f"Hi {name},\n\nWe would love to collaborate with you for Glowleaf's {campaign} campaign. "
                f"Glowleaf is a Mumbai-based skincare brand, and we think your content would be a great fit.\n\n"
                f"The proposed collaboration includes:\n\n- Deliverables: {inv['deliverables']}\n"
                f"- Posting deadline: {nice_date(inv['post_deadline'])}\n- Proposed fee: {inr(inv['standard_fee'])}\n\n"
                f"Please reply to this email confirming whether you are comfortable with the proposed fee. "
                f"If you have a different commercial expectation, please share your expected fee.\n\n"
                f"Looking forward to collaborating with you!\n\n{SIGNATURE}")
    elif kind == "REMINDER":
        subject = f"{tag} Re: Glowleaf Creator Collaboration – {campaign}"
        body = (f"Hi {name},\n\nJust a gentle reminder about our collaboration proposal for Glowleaf's {campaign} "
                f"campaign. The fee currently on offer is {inr(offer)}.\n\n{brief}\n\n"
                f"Could you reply to let us know whether you'd like to go ahead at {inr(offer)}, or share your "
                f"expected fee? We'd love to have you on board.\n\n{SIGNATURE}")
    elif kind == "CLARIFICATION":
        subject = f"{tag} Re: Glowleaf Creator Collaboration – {campaign}"
        body = (f"Hi {name},\n\nThank you for getting back to us! We just want to make sure we understood you "
                f"correctly.\n\nCould you please confirm one of the following:\n"
                f"1. You accept the collaboration at {inr(offer)}, or\n2. Your expected fee (a specific amount), or\n"
                f"3. That you'd prefer not to take part this time.\n\n{brief}\n\n{SIGNATURE}")
    elif kind == "OFFER_CONFIRM":
        subject = f"{tag} Revised Offer – {inr(offer)}"
        body = (f"Hi {name},\n\nThank you for sharing your expectation. We're happy to proceed at {inr(offer)} "
                f"for the {campaign} campaign.\n\n{brief}\n- Fee: {inr(offer)}\n\n"
                f"Please reply with a clear \"Yes, I confirm {inr(offer)}\" so we can lock in the collaboration. "
                f"The collaboration is confirmed only once we receive your confirmation.\n\n{SIGNATURE}")
    elif kind == "MAX_COUNTER":
        subject = f"{tag} Revised Offer – {inr(offer)}"
        body = (f"Hi {name},\n\nThank you for your interest and for sharing your expected fee. We really value "
                f"your work.\n\nThe maximum approved budget for this collaboration is {inr(offer)}. This is our "
                f"final offer and we are unable to go beyond this amount.\n\n{brief}\n- Fee: {inr(offer)}\n\n"
                f"Please reply to let us know if you'd like to go ahead at {inr(offer)}.\n\n{SIGNATURE}")
    elif kind == "CONFIRMATION":
        subject = f"{tag} Collaboration Confirmation"
        body = (f"Hi {name},\n\nWonderful — your collaboration with Glowleaf is confirmed!\n\n{brief}\n"
                f"- Agreed fee: {inr(inv.get('agreed_fee'))}\n\nOur team will be in touch shortly with the product "
                f"and creative brief. Thank you for partnering with us!\n\n{SIGNATURE}")
    elif kind == "REJECTION":
        subject = f"{tag} Collaboration Update"
        body = (f"Hi {name},\n\nThank you for considering this collaboration. Unfortunately we're unable to go "
                f"beyond our maximum approved budget of {inr(inv.get('max_fee'))} for the {campaign} campaign, so "
                f"we won't be able to proceed this time.\n\nWe genuinely appreciate your time and hope to work "
                f"together on a future campaign.\n\n{SIGNATURE}")
    elif kind == "DECLINE_ACK":
        subject = f"{tag} Collaboration Update"
        body = (f"Hi {name},\n\nThank you for letting us know. We completely understand and hope to collaborate "
                f"with you on a future Glowleaf campaign.\n\n{SIGNATURE}")
    elif kind == "UNCLEAR_CLOSE":
        subject = f"{tag} Collaboration Update"
        body = (f"Hi {name},\n\nThank you for your reply. As we weren't able to confirm the collaboration details, "
                f"we'll close this invitation for the {campaign} campaign for now. We hope to work together in "
                f"future.\n\n{SIGNATURE}")
    elif kind == "ESCALATION_ACK":
        subject = f"{tag} Re: Glowleaf Creator Collaboration – {campaign}"
        body = (f"Hi {name},\n\nThank you for your reply. We've shared your request with our brand team, who "
                f"will review it and get back to you directly.\n\n{SIGNATURE}")
    else:
        raise ValueError(f"Unknown creator email kind {kind}")
    return subject, body


def escalation_email(inv: dict[str, Any], creator_message: str, ai_reason: str, intent: str,
                     escalation_reason: str, requested_fee: int | None) -> tuple[str, str]:
    subject = f"ESCALATION [{inv['invite_id']}]"
    body = (
        f"A creator reply needs your decision. The system has neither agreed to nor rejected this request.\n\n"
        f"Invitation ID: {inv['invite_id']}\nCreator: {inv['creator_name']}\nCreator email: {inv['creator_email']}\n"
        f"Campaign: {inv['campaign_name']}\nDeliverables: {inv['deliverables']}\n"
        f"Posting deadline: {nice_date(inv['post_deadline'])}\n"
        f"Standard fee: {inr(inv['standard_fee'])}\nMaximum approved fee: {inr(inv['max_fee'])}\n"
        f"Fee currently on offer: {inr(inv.get('current_offer'))}\n"
        f"Fee mentioned by creator: {inr(requested_fee)}\n\n"
        f"Creator's exact request:\n" + "\n".join(f"> {l}" for l in (creator_message or "").splitlines()) + "\n\n"
        f"AI interpretation ({intent}): {ai_reason}\n\nReason for escalation: {escalation_reason}\n\n"
        f"Recommended action: Manager decision required. Please reply to the creator directly in their "
        f"thread ([{inv['invite_id']}]) once you have decided.\n\n— Glowleaf Creator Outreach System"
    )
    return subject, body


def summary_email(campaign: dict[str, Any], invitations: list[dict[str, Any]], completed_at: str) -> tuple[str, str]:
    counts = {s: sum(1 for i in invitations if i["status"] == s)
              for s in ("CONFIRMED", "DECLINED", "NO_RESPONSE", "ESCALATED")}
    unresolved = [i for i in invitations if i["status"] not in counts]
    total_value = sum(i["agreed_fee"] or 0 for i in invitations if i["status"] == "CONFIRMED")
    standard_value = sum(i["standard_fee"] for i in invitations if i["status"] == "CONFIRMED")
    lines = [f"{i['invite_id']} | {i['status']} | {i['agreed_fee'] if i['status'] == 'CONFIRMED' else '-'}"
             for i in sorted(invitations, key=lambda x: x["invite_id"])]
    body = (
        f"Glowleaf – Creator Outreach Summary\nCampaign: {campaign['campaign_name']}\n\n" + "\n".join(lines) + "\n\n"
        f"Total invitations: {len(invitations)}\nConfirmed: {counts['CONFIRMED']}\nDeclined: {counts['DECLINED']}\n"
        f"No response: {counts['NO_RESPONSE']}\nEscalated: {counts['ESCALATED']}\n"
        f"Total confirmed commercial value: {inr(total_value)} (at standard fees: {inr(standard_value)})\n"
        f"Campaign completion timestamp: {completed_at}\n"
    )
    if unresolved:
        body += ("\nEXCEPTION: The following invitations were still unresolved when the processing window closed "
                 "and are NOT complete:\n" + "\n".join(f"{i['invite_id']} | {i['status']}" for i in unresolved) + "\n")
    if counts["ESCALATED"]:
        body += "\nEscalated invitations are awaiting your decision (see the individual ESCALATION emails).\n"
    return "Creator outreach summary", body


def deadline_exception_email(campaign: dict[str, Any], pending: list[dict[str, Any]], deadline: str) -> tuple[str, str]:
    ids = ", ".join(f"[{p['invite_id']}]" for p in pending)
    subject = f"{ids[:120]} Outreach deadline exception – {campaign['campaign_name']}"
    lines = "\n".join(f"{p['invite_id']} | {p['creator_name']} | still awaiting creator ({p['stage']}) | "
                      f"reminders sent: {p['reminder_count']}" for p in pending)
    body = (f"The two-hour processing window for campaign '{campaign['campaign_name']}' ended at {deadline}.\n\n"
            f"These invitations are not yet resolved:\n{lines}\n\n"
            f"Invitations that have already had their one reminder will be marked NO_RESPONSE; the others have been "
            f"sent their single reminder and will be closed after the reminder interval. The consolidated summary "
            f"will follow once every invitation is accounted for.\n\n— Glowleaf Creator Outreach System")
    return subject, body


def validation_report_email(errors: list[dict[str, Any]], filename: str) -> tuple[str, str]:
    subject = "[VALIDATION] Glowleaf creator roster rejected – no emails sent"
    lines = "\n".join(f"- {e['sheet']} row {e['row'] or '-'} / {e['field'] or '-'}: {e['issue']}" for e in errors)
    body = (f"The uploaded roster '{filename}' failed validation, so the campaign was stopped and NO emails were "
            f"sent to creators.\n\nProblems found:\n{lines}\n\nPlease correct the workbook and upload it again.\n\n"
            f"— Glowleaf Creator Outreach System")
    return subject, body
