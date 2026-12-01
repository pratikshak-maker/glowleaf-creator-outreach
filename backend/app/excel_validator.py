"""Parse and strictly validate the Glowleaf roster workbook.

Validation is all-or-nothing: if any error is found, nothing is launched.
This module is pure (no DB / network) so it is easy to unit test.
"""
from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from typing import Any, Iterable

from openpyxl import load_workbook

CREATOR_SHEET = "Creators"
INVITATION_SHEET = "Invitations"
CREATOR_COLUMNS = ["creator_id", "name", "email", "niche", "standard_fee", "max_fee"]
INVITATION_COLUMNS = ["invite_id", "creator_id", "campaign", "deliverables", "post_deadline", "manager_email"]

EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.[A-Za-z]{2,}$")
INVITE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
PLACEHOLDER_DOMAINS = {"example.com", "example.org", "example.net", "email.com", "domain.com", "test.com"}
PLACEHOLDER_TLDS = {"example", "test", "invalid", "localhost", "local"}


@dataclass
class Issue:
    sheet: str
    row: int | None
    field: str | None
    issue: str
    severity: str = "error"   # error | warning


@dataclass
class ValidationResult:
    ok: bool
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)
    creators: list[dict[str, Any]] = field(default_factory=list)
    invitations: list[dict[str, Any]] = field(default_factory=list)
    preview: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    workbook_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": [asdict(e) for e in self.errors],
            "warnings": [asdict(w) for w in self.warnings],
            "creators": self.creators,
            "invitations": self.invitations,
            "preview": self.preview,
            "workbook_hash": self.workbook_hash,
        }


def is_valid_email(value: str) -> bool:
    return bool(value) and len(value) <= 254 and bool(EMAIL_RE.match(value))


def is_placeholder_email(value: str) -> bool:
    domain = value.rsplit("@", 1)[-1].lower()
    if domain in PLACEHOLDER_DOMAINS:
        return True
    return domain.rsplit(".", 1)[-1] in PLACEHOLDER_TLDS


def _cell_str(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _parse_money(v: Any) -> int | None:
    """Return a positive-or-zero integer rupee amount, or None if not numeric."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        if v != v:  # NaN
            return None
        return int(round(v))
    s = str(v).strip().replace(",", "").replace("₹", "").replace("INR", "").replace("Rs.", "").replace("Rs", "").strip()
    if not s:
        return None
    try:
        f = float(s)
    except ValueError:
        return None
    return int(round(f))


def _parse_date(v: Any) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = _cell_str(v)
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _find_sheet(wb, name: str):
    for ws in wb.worksheets:
        if ws.title.strip().lower() == name.lower():
            return ws
    return None


def _read_sheet(ws, required: list[str], sheet_name: str, errors: list[Issue]) -> tuple[list[tuple[int, dict]], list[dict]]:
    """Return ([(excel_row_number, record)], preview_rows). Records keyed by normalised header."""
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        errors.append(Issue(sheet_name, None, None, "Sheet is empty (no header row)."))
        return [], []
    headers = [_cell_str(h).lower().replace(" ", "_") for h in rows[0]]
    missing = [c for c in required if c not in headers]
    for c in missing:
        errors.append(Issue(sheet_name, 1, c, f"Required column '{c}' is missing from the header row."))
    dupes = {h for h in headers if h and headers.count(h) > 1}
    for d in dupes:
        errors.append(Issue(sheet_name, 1, d, f"Column '{d}' appears more than once."))
    records: list[tuple[int, dict]] = []
    preview: list[dict] = []
    for idx, raw in enumerate(rows[1:], start=2):
        if raw is None or all(_cell_str(c) == "" for c in raw):
            continue
        rec = {}
        for col_i, h in enumerate(headers):
            if h:
                rec[h] = raw[col_i] if col_i < len(raw) else None
        records.append((idx, rec))
        preview.append({"_row": idx, **{k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in rec.items()}})
    if not records and not missing:
        errors.append(Issue(sheet_name, None, None, "Sheet has a header row but no data rows."))
    return records, preview


def validate_workbook(content: bytes, existing_invite_ids: Iterable[str] = (),
                      suppressed_emails: Iterable[str] = ()) -> ValidationResult:
    result = ValidationResult(ok=False, workbook_hash=hashlib.sha256(content).hexdigest())
    errors, warnings = result.errors, result.warnings
    existing = {i.strip().upper() for i in existing_invite_ids}
    suppressed = {e.strip().lower() for e in suppressed_emails}

    try:
        wb = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    except Exception as exc:  # corrupt / not an xlsx
        errors.append(Issue("Workbook", None, None, f"File could not be opened as an Excel workbook (.xlsx): {exc}"))
        return result

    ws_c = _find_sheet(wb, CREATOR_SHEET)
    ws_i = _find_sheet(wb, INVITATION_SHEET)
    if ws_c is None:
        errors.append(Issue("Workbook", None, None, f"Required sheet '{CREATOR_SHEET}' is missing."))
    if ws_i is None:
        errors.append(Issue("Workbook", None, None, f"Required sheet '{INVITATION_SHEET}' is missing."))

    creator_rows, c_preview = _read_sheet(ws_c, CREATOR_COLUMNS, CREATOR_SHEET, errors) if ws_c else ([], [])
    invite_rows, i_preview = _read_sheet(ws_i, INVITATION_COLUMNS, INVITATION_SHEET, errors) if ws_i else ([], [])
    result.preview = {"creators": c_preview, "invitations": i_preview}

    # ---- Creators ----
    creators: dict[str, dict] = {}
    seen_emails: dict[str, int] = {}
    for row, rec in creator_rows:
        def err(fld: str, msg: str) -> None:
            errors.append(Issue(CREATOR_SHEET, row, fld, msg))

        cid = _cell_str(rec.get("creator_id"))
        name = _cell_str(rec.get("name"))
        email = _cell_str(rec.get("email")).lower()
        niche = _cell_str(rec.get("niche"))
        std = _parse_money(rec.get("standard_fee"))
        mx = _parse_money(rec.get("max_fee"))

        if not cid:
            err("creator_id", "creator_id is empty.")
        elif cid.upper() in {k.upper() for k in creators}:
            err("creator_id", f"Duplicate creator_id '{cid}'.")
        if not name:
            err("name", "Creator name is empty.")
        if not email:
            err("email", "Creator email is empty.")
        elif not is_valid_email(email):
            err("email", f"'{email}' is not a valid email address.")
        elif is_placeholder_email(email):
            err("email", f"'{email}' is a placeholder address; use a real, authorised email.")
        elif email in seen_emails:
            err("email", f"Email '{email}' is also used by the creator on row {seen_emails[email]}.")
        if email:
            seen_emails.setdefault(email, row)
        if std is None:
            err("standard_fee", f"standard_fee '{_cell_str(rec.get('standard_fee'))}' is not numeric.")
        elif std <= 0:
            err("standard_fee", "standard_fee must be greater than zero.")
        if mx is None:
            err("max_fee", f"max_fee '{_cell_str(rec.get('max_fee'))}' is not numeric.")
        elif std is not None and mx < std:
            err("max_fee", f"max_fee ({mx}) is lower than standard_fee ({std}).")
        if cid and cid not in creators:
            creators[cid] = {"creator_id": cid, "name": name, "email": email, "niche": niche,
                             "standard_fee": std, "max_fee": mx, "_row": row}

    # ---- Invitations ----
    invitations: list[dict] = []
    seen_inv: dict[str, int] = {}
    creator_lookup = {k.upper(): v for k, v in creators.items()}
    for row, rec in invite_rows:
        def err(fld: str, msg: str) -> None:
            errors.append(Issue(INVITATION_SHEET, row, fld, msg))

        iid = _cell_str(rec.get("invite_id"))
        cid = _cell_str(rec.get("creator_id"))
        campaign = _cell_str(rec.get("campaign"))
        deliverables = _cell_str(rec.get("deliverables"))
        deadline_raw = rec.get("post_deadline")
        deadline = _parse_date(deadline_raw)
        manager = _cell_str(rec.get("manager_email")).lower()

        if not iid:
            err("invite_id", "invite_id is empty.")
        elif not INVITE_ID_RE.match(iid):
            err("invite_id", f"invite_id '{iid}' may only contain letters, digits, '-' and '_' (max 40 chars).")
        elif iid.upper() in seen_inv:
            err("invite_id", f"Duplicate invite_id '{iid}' (also on row {seen_inv[iid.upper()]}).")
        elif iid.upper() in existing:
            err("invite_id", f"invite_id '{iid}' has already been processed in an earlier campaign; "
                             "duplicate invitation processing is not allowed.")
        if iid:
            seen_inv.setdefault(iid.upper(), row)

        creator = creator_lookup.get(cid.upper()) if cid else None
        if not cid:
            err("creator_id", "creator_id is empty.")
        elif creator is None:
            err("creator_id", f"Invitation references unknown creator '{cid}' (not on the Creators sheet).")
        if not campaign:
            err("campaign", "Campaign name is empty.")
        if not deliverables:
            err("deliverables", "Deliverables are empty.")
        if _cell_str(deadline_raw) == "" and not isinstance(deadline_raw, (date, datetime)):
            err("post_deadline", "post_deadline is empty.")
        elif deadline is None:
            err("post_deadline", f"post_deadline '{_cell_str(deadline_raw)}' is not a recognisable date (use YYYY-MM-DD).")
        elif deadline < date.today():
            warnings.append(Issue(INVITATION_SHEET, row, "post_deadline",
                                  f"post_deadline {deadline.isoformat()} is in the past.", "warning"))
        if not manager:
            err("manager_email", "manager_email is empty.")
        elif not is_valid_email(manager):
            err("manager_email", f"'{manager}' is not a valid email address.")
        elif is_placeholder_email(manager):
            err("manager_email", f"'{manager}' is a placeholder address; use a real, authorised email.")

        if creator and creator["email"] in suppressed:
            warnings.append(Issue(INVITATION_SHEET, row, "creator_id",
                                  f"Creator {creator['name']} ({creator['email']}) previously opted out. "
                                  "No email will be sent; the invitation will be recorded as DECLINED.", "warning"))

        invitations.append({
            "invite_id": iid, "creator_id": creator["creator_id"] if creator else cid,
            "campaign": campaign, "deliverables": deliverables,
            "post_deadline": deadline.isoformat() if deadline else _cell_str(deadline_raw),
            "manager_email": manager, "_row": row,
        })

    result.creators = list(creators.values())
    result.invitations = invitations
    result.ok = not errors
    return result
