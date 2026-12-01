"""REAL Gmail integration test — sends actual email.

Skipped unless you opt in:
    GLOWLEAF_LIVE_TEST_TO=you@yourdomain.com  (comma-separate several authorised recipients)
and Gmail is connected (refresh token in .env or saved via the dashboard's Connect Gmail).

Run:  pytest tests/integration -s
"""
import os
import time
import uuid
from email.utils import make_msgid

import pytest

from app import db, gmail_client
from app.excel_validator import is_placeholder_email, is_valid_email

RECIPIENTS = [r.strip() for r in os.getenv("GLOWLEAF_LIVE_TEST_TO", "").split(",") if r.strip()]

pytestmark = pytest.mark.skipif(not RECIPIENTS, reason="Set GLOWLEAF_LIVE_TEST_TO to run the live Gmail test")


@pytest.fixture(scope="module")
def gmail():
    db.set_db_path(db.settings.db_path)   # use the app DB so a dashboard-saved token is found
    db.init_db()
    if not gmail_client.is_connected():
        pytest.skip("Gmail is not connected (no refresh token)")
    gmail_client.set_gmail(None)
    return gmail_client.get_gmail()


def test_live_send_thread_and_find(gmail):
    me = gmail.get_profile_email()
    assert is_valid_email(me)
    for to in RECIPIENTS:
        assert is_valid_email(to) and not is_placeholder_email(to)
        tag = f"LIVE-{uuid.uuid4().hex[:6].upper()}"
        rfc = make_msgid(domain=me.split("@")[1])
        res = gmail.send(to=to, subject=f"[{tag}] Glowleaf live integration test",
                         body_text="Live Gmail integration test from the Glowleaf outreach system. No action needed.",
                         rfc_message_id=rfc)
        assert res["id"] and res["threadId"]
        # Threaded follow-up in the same Gmail thread
        rfc2 = make_msgid(domain=me.split("@")[1])
        res2 = gmail.send(to=to, subject=f"[{tag}] Re: Glowleaf live integration test",
                          body_text="Threaded follow-up (same thread).", rfc_message_id=rfc2,
                          thread_id=res["threadId"], in_reply_to=rfc, references=rfc)
        assert res2["threadId"] == res["threadId"]
        # The sent message is discoverable by its RFC Message-ID (used for idempotent crash recovery)
        for _ in range(10):
            if gmail.find_by_rfc_message_id(rfc):
                break
            time.sleep(2)
        else:
            pytest.fail("Sent message not found by rfc822msgid")
        assert gmail.get_rfc_message_id(res["id"]).strip("<>") == rfc.strip("<>")
    # Reading the inbox works with the granted scopes
    assert isinstance(gmail.list_inbox_message_ids(newer_than_days=1, max_results=5), list)
