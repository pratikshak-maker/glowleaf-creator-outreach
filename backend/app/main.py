"""FastAPI application: REST API for the dashboard, Gmail OAuth, background poller."""
from __future__ import annotations

import json
import logging
import os
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import auth, db, outreach
from .config import GMAIL_SCOPES, PROJECT_DIR, settings
from .excel_validator import is_valid_email, is_placeholder_email
from .gmail_client import GmailError, get_gmail, get_refresh_token, is_connected

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("glowleaf.api")

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
_stop = threading.Event()


def _poller() -> None:
    log.info("Inbox poller started (every %ss)", settings.poll_interval_seconds)
    while not _stop.wait(settings.poll_interval_seconds):
        try:
            outreach.tick()
        except Exception:
            log.exception("Poller tick failed")


_db_ready = False


def ensure_db() -> None:
    """Create tables once per process. Serverless runtimes may skip lifespan events."""
    global _db_ready
    if not _db_ready:
        db.init_db()
        _db_ready = True


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_db()
    thread = None
    if settings.scheduler_enabled:
        thread = threading.Thread(target=_poller, name="glowleaf-poller", daemon=True)
        thread.start()
    yield
    _stop.set()


app = FastAPI(title="Glowleaf Creator Outreach", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[settings.app_base_url, "http://localhost:3000",
                                                   "http://127.0.0.1:3000"],
                   allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/"):
        try:
            ensure_db()
        except Exception as exc:
            log.exception("Database unavailable")
            return JSONResponse(status_code=503, content={"detail": f"Database unavailable: {exc}"})
        if path in auth.CRON_PATHS:
            if not auth.cron_authorized(request):
                return JSONResponse(status_code=401, content={"detail": "Invalid cron secret"})
        elif path not in auth.PUBLIC_PATHS:
            if auth.misconfigured():
                return JSONResponse(status_code=503, content={
                    "detail": "DASHBOARD_PASSWORD is not set on this deployment; refusing to expose Gmail sending."})
            if not auth.is_logged_in(request):
                return JSONResponse(status_code=401, content={"detail": "Login required"})
    return await call_next(request)


# ---------------------------------------------------------------------------- auth

class Login(BaseModel):
    password: str


@app.get("/api/session")
def session(request: Request) -> dict:
    return {"auth_required": auth.auth_required(), "logged_in": auth.is_logged_in(request),
            "misconfigured": auth.misconfigured()}


@app.post("/api/login")
def login(payload: Login, request: Request):
    if not auth.check_password(payload.password):
        db.audit_now("LOGIN_FAILED", actor="dashboard")
        raise HTTPException(401, "Wrong password")
    resp = JSONResponse({"ok": True})
    resp.set_cookie(auth.COOKIE, auth.make_token(), max_age=auth.SESSION_SECONDS, httponly=True,
                    secure=request.url.scheme == "https" or settings.serverless, samesite="lax", path="/")
    db.audit_now("LOGIN", actor="manager")
    return resp


@app.post("/api/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


@app.api_route("/api/cron/tick", methods=["GET", "POST"])
def cron_tick():
    """For Vercel Cron or an external pinger (needs CRON_SECRET)."""
    return outreach.tick()


# ---------------------------------------------------------------------------- status

@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/status")
def status() -> dict:
    last_tick = db.kv_get("last_tick")
    return {
        "gmail_configured": settings.gmail_configured,
        "gmail_connected": is_connected(),
        "gmail_email": db.kv_get("gmail_email") or settings.sender_email or None,
        "anthropic_configured": bool(settings.anthropic_api_key),
        "claude_model": settings.claude_model,
        "poll_interval_seconds": settings.poll_interval_seconds,
        "reminder_interval_minutes": settings.reminder_interval_minutes,
        "campaign_deadline_minutes": settings.campaign_deadline_minutes,
        "scheduler_enabled": settings.scheduler_enabled,
        "serverless": settings.serverless,
        "last_tick": json.loads(last_tick) if last_tick else None,
        "last_classifier_error": db.kv_get("last_classifier_error"),
    }


# ---------------------------------------------------------------------------- Gmail OAuth

def _flow(state: str | None = None, code_verifier: str | None = None):
    from google_auth_oauthlib.flow import Flow

    if settings.google_redirect_uri.startswith("http://localhost") or \
            settings.google_redirect_uri.startswith("http://127.0.0.1"):
        os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
    cfg = {"web": {"client_id": settings.google_client_id, "client_secret": settings.google_client_secret,
                   "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                   "token_uri": "https://oauth2.googleapis.com/token",
                   "redirect_uris": [settings.google_redirect_uri]}}
    return Flow.from_client_config(cfg, scopes=GMAIL_SCOPES, redirect_uri=settings.google_redirect_uri,
                                   state=state, code_verifier=code_verifier)


@app.get("/api/auth/google/start")
def google_start():
    if not settings.gmail_configured:
        raise HTTPException(400, "Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env first.")
    verifier = secrets.token_urlsafe(64)
    flow = _flow(code_verifier=verifier)
    url, state = flow.authorization_url(access_type="offline", prompt="consent", include_granted_scopes="true")
    db.kv_set(f"oauth_state:{state}", verifier)
    return RedirectResponse(url)


@app.get("/api/auth/google/callback")
def google_callback(state: str = "", code: str = "", error: str = ""):
    if error:
        return RedirectResponse(f"{settings.app_base_url}/?gmail_error={error}")
    verifier = db.kv_get(f"oauth_state:{state}")
    if not verifier:
        raise HTTPException(400, "Unknown or expired OAuth state. Start the connection again.")
    db.kv_set(f"oauth_state:{state}", None)
    flow = _flow(state=state, code_verifier=verifier)
    flow.fetch_token(code=code)
    creds = flow.credentials
    if not creds.refresh_token:
        return RedirectResponse(f"{settings.app_base_url}/?gmail_error=no_refresh_token")
    db.kv_set("google_refresh_token", creds.refresh_token)
    get_gmail().reset()
    try:
        email = get_gmail().get_profile_email()
        db.kv_set("gmail_email", email)
    except GmailError as exc:
        log.error("Connected but could not read profile: %s", exc)
    db.audit_now("GMAIL_CONNECTED", actor="manager", details={"email": db.kv_get("gmail_email")})
    return RedirectResponse(f"{settings.app_base_url}/?gmail=connected")


@app.post("/api/auth/google/disconnect")
def google_disconnect():
    db.kv_set("google_refresh_token", None)
    db.kv_set("gmail_email", None)
    get_gmail().reset()
    db.audit_now("GMAIL_DISCONNECTED", actor="manager")
    return {"ok": True, "note": "Local token removed. A token set in .env (GOOGLE_REFRESH_TOKEN) still applies."
            if settings.google_refresh_token else "Disconnected."}


class TestEmail(BaseModel):
    to: str


@app.post("/api/gmail/test")
def gmail_test(payload: TestEmail):
    if not is_valid_email(payload.to) or is_placeholder_email(payload.to):
        raise HTTPException(400, "Enter a real email address.")
    try:
        row = outreach.send_tracked(
            idem_key=f"TEST:{secrets.token_hex(6)}", kind="TEST", to=payload.to,
            subject="[TEST] Glowleaf outreach – Gmail connection test",
            body="This is a test email from the Glowleaf Creator Outreach system. If you received it, "
                 "Gmail sending works.\n\n— Glowleaf Team")
    except GmailError as exc:
        raise HTTPException(502, f"Gmail send failed: {exc}")
    return {"ok": True, "message_id": row["message_id"], "thread_id": row["thread_id"],
            "delivery_status": row["delivery_status"]}


# ---------------------------------------------------------------------------- campaigns

async def _read_upload(file: UploadFile) -> bytes:
    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(400, "Please upload an .xlsx workbook.")
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Workbook too large (max 5 MB).")
    return content


@app.post("/api/campaigns/validate")
async def validate(file: UploadFile = File(...)):
    content = await _read_upload(file)
    result = outreach.validate_upload(content)
    return result.to_dict()


@app.post("/api/campaigns/launch")
async def launch(file: UploadFile = File(...), confirm: str = Form("")):
    if confirm != "LAUNCH":
        raise HTTPException(400, "Launch must be explicitly confirmed.")
    content = await _read_upload(file)
    try:
        res = outreach.create_campaign(content, file.filename or "roster.xlsx")
    except outreach.GmailNotConnectedError as exc:
        raise HTTPException(409, str(exc))
    except outreach.DuplicateLaunchError as exc:
        raise HTTPException(409, str(exc))
    if not res["ok"]:
        return JSONResponse(status_code=422, content=res)
    if settings.serverless:
        # No background threads on serverless: send the invitations within this request.
        # Anything not finished is resumed by the next monitoring cycle (campaign stays LAUNCHING).
        outreach.launch_campaign(res["campaign_id"])
    else:
        threading.Thread(target=outreach.launch_campaign, args=(res["campaign_id"],), daemon=True).start()
    return res


class ValidationReport(BaseModel):
    filename: str
    errors: list[dict[str, Any]]
    recipients: list[str]


@app.post("/api/campaigns/validation-report")
def email_validation_report(payload: ValidationReport):
    recips = [r.strip().lower() for r in payload.recipients
              if is_valid_email(r.strip()) and not is_placeholder_email(r.strip())]
    if not recips:
        raise HTTPException(400, "No valid manager email address to send the report to.")
    try:
        row = outreach.send_validation_report(payload.errors, payload.filename, recips)
    except GmailError as exc:
        raise HTTPException(502, f"Gmail send failed: {exc}")
    return {"ok": True, "sent_to": recips, "delivery_status": row["delivery_status"]}


def _counts(campaign_id: str | None) -> dict[str, Any]:
    where, params = ("WHERE campaign_id = ?", (campaign_id,)) if campaign_id else ("", ())
    invs = db.query(f"SELECT * FROM invitations {where}", params)
    c = {s: 0 for s in ("CONFIRMED", "DECLINED", "NO_RESPONSE", "ESCALATED", "PENDING", "QUEUED", "SEND_FAILED")}
    for i in invs:
        c[i["status"]] = c.get(i["status"], 0) + 1
    confirmed = [i for i in invs if i["status"] == "CONFIRMED"]
    negotiated = sum(i["agreed_fee"] or 0 for i in confirmed)
    at_max = sum(i["max_fee"] for i in confirmed)
    return {
        "total_invitations": len(invs),
        "total_creators": len({i["creator_id"] for i in invs}),
        "confirmed": c["CONFIRMED"], "declined": c["DECLINED"], "no_response": c["NO_RESPONSE"],
        "escalated": c["ESCALATED"], "pending": c["PENDING"] + c["QUEUED"] + c["SEND_FAILED"],
        "send_failed": c["SEND_FAILED"],
        "total_negotiated_fees": negotiated,
        "standard_value_confirmed": sum(i["standard_fee"] for i in confirmed),
        "budget_saved_vs_max": at_max - negotiated,
        "premium_over_standard": negotiated - sum(i["standard_fee"] for i in confirmed),
    }


@app.get("/api/campaigns")
def list_campaigns():
    camps = db.query("SELECT * FROM campaigns ORDER BY created_at DESC")
    for c in camps:
        c["counts"] = _counts(c["campaign_id"])
    return camps


@app.get("/api/campaigns/{campaign_id}")
def get_campaign(campaign_id: str):
    camp = db.query_one("SELECT * FROM campaigns WHERE campaign_id=?", (campaign_id,))
    if not camp:
        raise HTTPException(404, "Campaign not found")
    camp["counts"] = _counts(campaign_id)
    camp["invitations"] = db.query("SELECT * FROM invitations WHERE campaign_id=? ORDER BY invite_id", (campaign_id,))
    return camp


@app.get("/api/dashboard")
def dashboard(campaign_id: str | None = None):
    return _counts(campaign_id)


@app.get("/api/invitations")
def invitations(campaign_id: str | None = None):
    if campaign_id:
        return db.query("SELECT * FROM invitations WHERE campaign_id=? ORDER BY invite_id", (campaign_id,))
    return db.query("SELECT * FROM invitations ORDER BY created_at DESC, invite_id")


@app.get("/api/invitations/{invite_id}")
def invitation_detail(invite_id: str):
    inv = db.query_one("SELECT * FROM invitations WHERE invite_id=?", (invite_id,))
    if not inv:
        raise HTTPException(404, "Invitation not found")
    inv["history"] = db.query("SELECT * FROM negotiation_history WHERE invite_id=? ORDER BY history_id", (invite_id,))
    for h in inv["history"]:
        h["ai"] = json.loads(h["ai_json"]) if h.get("ai_json") else None
    inv["emails"] = db.query("SELECT * FROM email_messages WHERE invite_id=? ORDER BY timestamp, id", (invite_id,))
    return inv


@app.get("/api/emails")
def emails(campaign_id: str | None = None, limit: int = 300):
    if campaign_id:
        rows = db.query("SELECT * FROM email_messages WHERE campaign_id=? ORDER BY id DESC LIMIT ?", (campaign_id, limit))
    else:
        rows = db.query("SELECT * FROM email_messages ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["gmail_link"] = f"https://mail.google.com/mail/u/0/#all/{r['thread_id']}" if r.get("thread_id") else None
    return rows


@app.get("/api/audit")
def audit_log(limit: int = 200):
    return db.query("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))


@app.post("/api/tick")
def run_tick():
    """Run one monitoring cycle now (inbox, retries, reminders, deadline, summary)."""
    return outreach.tick()


# ---------------------------------------------------------------------------- frontend

DIST = PROJECT_DIR / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        target = DIST / path
        if path and target.is_file():
            return FileResponse(target)
        return FileResponse(DIST / "index.html")
