"""Dashboard password login (signed, HttpOnly session cookie) and cron-secret checks.

If DASHBOARD_PASSWORD is empty the dashboard is open — acceptable only on localhost.
On Vercel (public URL) a password is mandatory; without one every protected endpoint refuses.
"""
from __future__ import annotations

import hashlib
import hmac
import time

from fastapi import Request

from .config import settings

COOKIE = "glowleaf_session"
SESSION_SECONDS = 7 * 24 * 3600

# Paths reachable without a session.
PUBLIC_PATHS = {"/api/health", "/api/login", "/api/logout", "/api/session", "/api/auth/google/callback"}
CRON_PATHS = {"/api/cron/tick"}


def auth_required() -> bool:
    return bool(settings.dashboard_password) or settings.serverless


def misconfigured() -> bool:
    """Public deployment without a password: refuse rather than expose Gmail sending."""
    return settings.serverless and not settings.dashboard_password


def _sign(payload: str) -> str:
    return hmac.new(settings.session_secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_token() -> str:
    exp = str(int(time.time()) + SESSION_SECONDS)
    return f"{exp}.{_sign(exp)}"


def valid_token(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    exp, sig = token.split(".", 1)
    if not hmac.compare_digest(sig, _sign(exp)):
        return False
    try:
        return int(exp) > time.time()
    except ValueError:
        return False


def check_password(pw: str) -> bool:
    return bool(settings.dashboard_password) and hmac.compare_digest(
        pw.encode(), settings.dashboard_password.encode())


def is_logged_in(request: Request) -> bool:
    if not auth_required():
        return True
    return valid_token(request.cookies.get(COOKIE))


def cron_authorized(request: Request) -> bool:
    secret = settings.cron_secret
    if not secret:
        return False
    header = request.headers.get("authorization", "")
    key = request.query_params.get("key", "")
    return hmac.compare_digest(header, f"Bearer {secret}") or hmac.compare_digest(key, secret)
