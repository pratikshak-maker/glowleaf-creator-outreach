"""Runtime configuration loaded from environment variables (.env supported)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent

# .env may live in glowleaf/ or glowleaf/backend/
load_dotenv(PROJECT_DIR / ".env")
load_dotenv(BACKEND_DIR / ".env")


def _int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _str(name: str, default: str = "") -> str:
    return (os.getenv(name) or "").strip() or default


def _db_path(url: str) -> str:
    if url.startswith("sqlite:///"):
        p = url[len("sqlite:///"):]
    else:
        p = url
    path = Path(p)
    if not path.is_absolute():
        path = BACKEND_DIR / path
    return str(path)


@dataclass
class Settings:
    anthropic_api_key: str = field(default_factory=lambda: _str("ANTHROPIC_API_KEY"))
    claude_model: str = field(default_factory=lambda: _str("CLAUDE_MODEL", "claude-opus-5-5"))
    google_client_id: str = field(default_factory=lambda: _str("GOOGLE_CLIENT_ID"))
    google_client_secret: str = field(default_factory=lambda: _str("GOOGLE_CLIENT_SECRET"))
    google_refresh_token: str = field(default_factory=lambda: _str("GOOGLE_REFRESH_TOKEN"))
    google_redirect_uri: str = field(
        default_factory=lambda: _str("GOOGLE_REDIRECT_URI", "http://localhost:8000/api/auth/google/callback")
    )
    sender_email: str = field(default_factory=lambda: _str("SENDER_EMAIL"))
    sender_name: str = field(default_factory=lambda: _str("SENDER_NAME", "Glowleaf Team"))
    app_base_url: str = field(default_factory=lambda: _str("APP_BASE_URL", "http://localhost:3000"))
    session_secret: str = field(default_factory=lambda: _str("SESSION_SECRET", "dev-insecure-secret"))
    database_url: str = field(default_factory=lambda: _str("DATABASE_URL", "sqlite:///./glowleaf.db"))
    db_path: str = field(default_factory=lambda: _db_path(_str("DATABASE_URL", "sqlite:///./glowleaf.db")))
    poll_interval_seconds: int = field(default_factory=lambda: _int("POLL_INTERVAL_SECONDS", 30))
    reminder_interval_minutes: float = field(default_factory=lambda: _float("REMINDER_INTERVAL_MINUTES", 30))
    campaign_deadline_minutes: float = field(default_factory=lambda: _float("CAMPAIGN_DEADLINE_MINUTES", 120))
    classification_min_confidence: float = field(
        default_factory=lambda: _float("CLASSIFICATION_MIN_CONFIDENCE", 0.6)
    )
    send_min_interval_seconds: float = field(default_factory=lambda: _float("SEND_MIN_INTERVAL_SECONDS", 1.0))
    # Vercel sets VERCEL=1. Serverless: no background thread, no local disk.
    serverless: bool = field(default_factory=lambda: bool(_str("VERCEL")))
    scheduler_enabled: bool = field(
        default_factory=lambda: not _str("VERCEL") and
        _str("SCHEDULER_ENABLED", "true").lower() not in ("0", "false", "no")
    )
    dashboard_password: str = field(default_factory=lambda: _str("DASHBOARD_PASSWORD"))
    cron_secret: str = field(default_factory=lambda: _str("CRON_SECRET"))
    max_inbound_per_tick: int = field(default_factory=lambda: _int("MAX_INBOUND_PER_TICK", 8))

    @property
    def gmail_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)


settings = Settings()

GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
]
