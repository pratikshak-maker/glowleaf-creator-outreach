"""SQLite persistence layer (stdlib sqlite3, explicit transactions)."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from .config import settings

_lock = threading.RLock()
_db_path_override: str | None = None


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def set_db_path(path: str) -> None:
    """Used by tests to point at a temporary database."""
    global _db_path_override
    _db_path_override = path


def db_path() -> str:
    return _db_path_override or settings.db_path


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(), timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    """A serialised write transaction. Rolls back on any exception."""
    with _lock:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


def query(sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
    with _lock:
        conn = _connect()
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()


def query_one(sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
    rows = query(sql, params)
    return rows[0] if rows else None


SCHEMA = """
CREATE TABLE IF NOT EXISTS creators (
    creator_id      TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    email           TEXT NOT NULL,
    niche           TEXT,
    standard_fee    INTEGER NOT NULL,
    max_fee         INTEGER NOT NULL,
    do_not_contact  INTEGER NOT NULL DEFAULT 0,
    updated_at      TEXT NOT NULL
);

-- Address-level suppression list: opt-outs survive roster re-uploads.
CREATE TABLE IF NOT EXISTS suppressions (
    email       TEXT PRIMARY KEY,
    reason      TEXT,
    invite_id   TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS campaigns (
    campaign_id                 TEXT PRIMARY KEY,
    campaign_name               TEXT NOT NULL,
    workbook_name               TEXT,
    workbook_hash               TEXT NOT NULL UNIQUE,
    created_at                  TEXT NOT NULL,
    launched_at                 TEXT,
    deadline_at                 TEXT,
    status                      TEXT NOT NULL,   -- LAUNCHING | ACTIVE | COMPLETED
    deadline_exception_sent_at  TEXT,
    summary_sent_at             TEXT,
    completed_at                TEXT
);

CREATE TABLE IF NOT EXISTS invitations (
    invite_id            TEXT PRIMARY KEY,
    campaign_id          TEXT NOT NULL REFERENCES campaigns(campaign_id),
    creator_id           TEXT NOT NULL REFERENCES creators(creator_id),
    creator_name         TEXT NOT NULL,
    creator_email        TEXT NOT NULL,
    campaign_name        TEXT NOT NULL,
    deliverables         TEXT NOT NULL,
    post_deadline        TEXT NOT NULL,
    manager_email        TEXT NOT NULL,
    standard_fee         INTEGER NOT NULL,
    max_fee              INTEGER NOT NULL,
    current_offer        INTEGER,
    agreed_fee           INTEGER,
    status               TEXT NOT NULL,   -- QUEUED | SEND_FAILED | PENDING | CONFIRMED | DECLINED | NO_RESPONSE | ESCALATED
    stage                TEXT NOT NULL,   -- NOT_SENT | INVITED | OFFER_PENDING | MAX_COUNTERED | CLARIFICATION_REQUESTED | CLOSED
    reminder_count       INTEGER NOT NULL DEFAULT 0,
    clarification_count  INTEGER NOT NULL DEFAULT 0,
    max_counter_sent     INTEGER NOT NULL DEFAULT 0,
    escalation_sent      INTEGER NOT NULL DEFAULT 0,
    escalation_reason    TEXT,
    decline_reason       TEXT,
    thread_id            TEXT,
    last_response        TEXT,
    last_outbound_at     TEXT,
    last_inbound_at      TEXT,
    last_activity        TEXT,
    created_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inv_campaign ON invitations(campaign_id);
CREATE INDEX IF NOT EXISTS idx_inv_thread ON invitations(thread_id);

CREATE TABLE IF NOT EXISTS email_messages (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id       TEXT UNIQUE,        -- Gmail message id
    rfc_message_id   TEXT,               -- RFC 822 Message-ID header
    thread_id        TEXT,
    invite_id        TEXT,
    campaign_id      TEXT,
    sender           TEXT,
    recipient        TEXT,
    subject          TEXT,
    body             TEXT,
    in_reply_to      TEXT,
    references_hdr   TEXT,
    direction        TEXT NOT NULL,      -- OUTBOUND | INBOUND
    kind             TEXT NOT NULL,
    idempotency_key  TEXT UNIQUE,
    delivery_status  TEXT NOT NULL,
    error            TEXT,
    attempts         INTEGER NOT NULL DEFAULT 0,
    timestamp        TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_em_invite ON email_messages(invite_id);
CREATE INDEX IF NOT EXISTS idx_em_thread ON email_messages(thread_id);

CREATE TABLE IF NOT EXISTS negotiation_history (
    history_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    invite_id           TEXT NOT NULL,
    inbound_message_id  TEXT,
    creator_message     TEXT,
    classified_intent   TEXT,
    requested_fee       INTEGER,
    ai_json             TEXT,
    offer_made          INTEGER,
    decision            TEXT NOT NULL,
    status_after        TEXT,
    timestamp           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS processed_inbound (
    gmail_message_id  TEXT PRIMARY KEY,
    invite_id         TEXT,
    outcome           TEXT NOT NULL,
    processed_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL,
    actor        TEXT NOT NULL,
    action       TEXT NOT NULL,
    campaign_id  TEXT,
    invite_id    TEXT,
    details      TEXT
);

CREATE TABLE IF NOT EXISTS kv (
    key    TEXT PRIMARY KEY,
    value  TEXT
);
"""


def init_db() -> None:
    with _lock:
        conn = _connect()
        try:
            conn.executescript(SCHEMA)
            # Privacy: never keep the content of inbox mail unrelated to a campaign.
            conn.execute("UPDATE email_messages SET body = NULL WHERE direction = 'INBOUND' "
                         "AND delivery_status = 'UNMATCHED' AND body IS NOT NULL AND body != ''")
        finally:
            conn.close()


def audit(conn: sqlite3.Connection, action: str, *, actor: str = "system", campaign_id: str | None = None,
          invite_id: str | None = None, details: Any = None) -> None:
    conn.execute(
        "INSERT INTO audit_log(ts, actor, action, campaign_id, invite_id, details) VALUES (?,?,?,?,?,?)",
        (utcnow(), actor, action, campaign_id, invite_id,
         json.dumps(details, default=str) if details is not None and not isinstance(details, str) else details),
    )


def audit_now(action: str, **kw: Any) -> None:
    with tx() as conn:
        audit(conn, action, **kw)


def kv_get(key: str) -> str | None:
    row = query_one("SELECT value FROM kv WHERE key = ?", (key,))
    return row["value"] if row else None


def kv_set(key: str, value: str | None) -> None:
    with tx() as conn:
        if value is None:
            conn.execute("DELETE FROM kv WHERE key = ?", (key,))
        else:
            conn.execute("INSERT INTO kv(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (key, value))


def is_suppressed(email: str) -> bool:
    email = (email or "").strip().lower()
    row = query_one(
        "SELECT 1 AS x FROM suppressions WHERE email = ? "
        "UNION SELECT 1 FROM creators WHERE lower(email) = ? AND do_not_contact = 1",
        (email, email),
    )
    return row is not None
