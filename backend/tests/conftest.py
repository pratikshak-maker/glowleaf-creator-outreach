"""Test fixtures: temp SQLite DB, fake Gmail, fake classifier, controllable clock.

External APIs are mocked here. The real-Gmail test lives in tests/integration/.
"""
from __future__ import annotations

import io
import itertools
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from openpyxl import Workbook

os.environ["SCHEDULER_ENABLED"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, outreach, gmail_client, classifier as clf  # noqa: E402
from app.classifier import Classification  # noqa: E402
from app.config import settings  # noqa: E402
from app.gmail_client import GmailPermanentError, GmailTemporaryError  # noqa: E402

CREATOR_EMAIL = "riya.creator@glowtest.in"
CREATOR2_EMAIL = "arjun.creator@glowtest.in"
MANAGER_EMAIL = "brand.manager@glowtest.in"


class FakeGmail:
    def __init__(self):
        self.sent: list[dict] = []
        self.inbox: dict[str, dict] = {}
        self.fail_queue: list[Exception] = []
        self._ids = itertools.count(1)
        self.marked_read: list[str] = []

    def send(self, *, to, subject, body_text, body_html=None, rfc_message_id, thread_id=None,
             in_reply_to=None, references=None):
        if self.fail_queue:
            raise self.fail_queue.pop(0)
        n = next(self._ids)
        mid = f"out{n}"
        tid = thread_id or f"thr{n}"
        self.sent.append({"id": mid, "threadId": tid, "to": to, "subject": subject, "body": body_text,
                          "rfc": rfc_message_id, "in_reply_to": in_reply_to})
        return {"id": mid, "threadId": tid}

    def find_by_rfc_message_id(self, rfc):
        for s in self.sent:
            if s["rfc"] == rfc:
                return {"id": s["id"], "threadId": s["threadId"]}
        return None

    def list_inbox_message_ids(self, newer_than_days=3, max_results=100):
        return [{"id": k} for k in self.inbox]

    def get_message(self, mid):
        return dict(self.inbox[mid])

    def mark_read(self, mid):
        self.marked_read.append(mid)

    def get_profile_email(self):
        return "glowleaf.sender@glowtest.in"

    def reset(self):
        pass

    # helpers
    def reply(self, invite_id: str, body: str, sender: str | None = None, mid: str | None = None,
              subject: str | None = None, thread: str | None = None) -> str:
        inv = db.query_one("SELECT * FROM invitations WHERE invite_id=?", (invite_id,))
        mid = mid or f"in{next(self._ids)}"
        self.inbox[mid] = {
            "id": mid, "threadId": thread if thread is not None else inv["thread_id"], "from": sender or inv["creator_email"],
            "to": "glowleaf.sender@glowtest.in", "subject": subject or f"Re: [{invite_id}] Glowleaf Creator Collaboration",
            "rfc_message_id": f"<{mid}@mail.test>", "body_text": body, "auto_submitted": "", "labelIds": ["INBOX"],
        }
        return mid

    def sent_to(self, addr: str) -> list[dict]:
        return [s for s in self.sent if addr in s["to"]]


class FakeClassifier:
    def __init__(self):
        self.answers: dict[str, Classification] = {}
        self.calls = 0

    def classify(self, *, body, **kw):
        self.calls += 1
        return self.answers.get(body.strip(), clf.unclear("not registered"))


def C(intent, fee=None, accept=False, excl=False, ads=False, other=None, opt_out=False, conf=0.95, reason="test"):
    return Classification(intent=intent, requested_fee=fee, accepts_current_offer=accept, exclusivity_requested=excl,
                          ad_usage_rights_requested=ads, other_special_request=other, opt_out=opt_out,
                          confidence=conf, reason=reason)


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, minutes: float):
        self.now += timedelta(minutes=minutes)


PG_URL = os.getenv("TEST_DATABASE_URL", "")
PG_TABLES = ["creators", "suppressions", "campaigns", "invitations", "email_messages", "negotiation_history",
             "processed_inbound", "audit_log", "kv"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    if PG_URL:   # run the same tests against a real Postgres (e.g. a Neon test branch)
        db.set_db_path(None)
        monkeypatch.setattr(settings, "database_url", PG_URL)
        db.init_db()
        with db.tx() as conn:
            conn.execute("TRUNCATE " + ", ".join(PG_TABLES) + " RESTART IDENTITY CASCADE")
    else:
        db.set_db_path(str(tmp_path / "test.db"))
        db.init_db()
    gm = FakeGmail()
    fc = FakeClassifier()
    clock = Clock()
    gmail_client.set_gmail(gm)
    clf.set_classifier(fc)
    monkeypatch.setattr(outreach, "clock", clock)
    monkeypatch.setattr(outreach, "is_connected", lambda: True)
    monkeypatch.setattr(settings, "reminder_interval_minutes", 30)
    monkeypatch.setattr(settings, "campaign_deadline_minutes", 120)
    monkeypatch.setattr(settings, "sender_email", "glowleaf.sender@glowtest.in")
    yield type("Env", (), {"gmail": gm, "clf": fc, "clock": clock})
    gmail_client.set_gmail(None)
    clf.set_classifier(None)


def make_workbook(creators=None, invitations=None, *, drop_sheet: str | None = None,
                  creator_headers=None, invitation_headers=None) -> bytes:
    creators = creators if creators is not None else [
        ["C001", "Riya Kapoor", CREATOR_EMAIL, "Skincare", 10000, 14000]]
    invitations = invitations if invitations is not None else [
        ["INV-001", "C001", "Glow Serum Launch", "1 Reel and 2 Stories", "2026-12-15", MANAGER_EMAIL]]
    wb = Workbook()
    wb.remove(wb.active)
    if drop_sheet != "Creators":
        ws = wb.create_sheet("Creators")
        ws.append(creator_headers or ["creator_id", "name", "email", "niche", "standard_fee", "max_fee"])
        for r in creators:
            ws.append(r)
    if drop_sheet != "Invitations":
        ws = wb.create_sheet("Invitations")
        ws.append(invitation_headers or ["invite_id", "creator_id", "campaign", "deliverables", "post_deadline",
                                         "manager_email"])
        for r in invitations:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def launch(content: bytes | None = None) -> str:
    res = outreach.create_campaign(content or make_workbook(), "roster.xlsx")
    assert res["ok"], res
    outreach.launch_campaign(res["campaign_id"])
    return res["campaign_id"]


def inv(invite_id="INV-001") -> dict:
    return db.query_one("SELECT * FROM invitations WHERE invite_id=?", (invite_id,))
