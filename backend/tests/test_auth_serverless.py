"""Dashboard login, cron secret, tick lease and the Postgres SQL translation."""
from fastapi.testclient import TestClient

from app import auth, db, outreach
from app.config import settings
from app.db import _pg_sql
from app.main import app


def client():
    return TestClient(app, base_url="https://testserver")


def test_open_locally_without_password(env, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_password", "")
    monkeypatch.setattr(settings, "serverless", False)
    assert client().get("/api/dashboard").status_code == 200


def test_password_required_when_set(env, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_password", "s3cret-pass")
    c = client()
    assert c.get("/api/dashboard").status_code == 401
    assert c.get("/api/health").status_code == 200
    assert c.post("/api/login", json={"password": "wrong"}).status_code == 401
    r = c.post("/api/login", json={"password": "s3cret-pass"})
    assert r.status_code == 200 and auth.COOKIE in r.cookies
    assert c.get("/api/dashboard").status_code == 200
    c.post("/api/logout")
    c.cookies.clear()
    assert c.get("/api/dashboard").status_code == 401


def test_serverless_without_password_refuses(env, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_password", "")
    monkeypatch.setattr(settings, "serverless", True)
    r = client().get("/api/dashboard")
    assert r.status_code == 503 and "DASHBOARD_PASSWORD" in r.json()["detail"]


def test_forged_cookie_rejected(env, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_password", "s3cret-pass")
    c = client()
    c.cookies.set(auth.COOKIE, "9999999999.deadbeef")
    assert c.get("/api/dashboard").status_code == 401


def test_cron_requires_secret(env, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_password", "s3cret-pass")
    monkeypatch.setattr(settings, "cron_secret", "cron-123")
    c = client()
    assert c.get("/api/cron/tick").status_code == 401
    assert c.get("/api/cron/tick", headers={"Authorization": "Bearer cron-123"}).status_code == 200
    assert c.get("/api/cron/tick?key=cron-123").status_code == 200


def test_tick_lease_prevents_overlap(env):
    assert outreach.acquire_lease("tick", 120) is True
    assert outreach.tick().get("skipped")                 # second cycle refused while lease held
    outreach.release_lease("tick")
    assert not outreach.tick().get("skipped")


def test_pg_sql_translation():
    assert _pg_sql("SELECT * FROM t WHERE a = ? AND b LIKE '%x'") == "SELECT * FROM t WHERE a = %s AND b LIKE '%%x'"
    assert _pg_sql("INSERT OR IGNORE INTO s(a) VALUES (?)") == "INSERT INTO s(a) VALUES (%s) ON CONFLICT DO NOTHING"
    assert _pg_sql("INSERT OR IGNORE INTO s(a) VALUES (?) RETURNING id") == \
        "INSERT INTO s(a) VALUES (%s) ON CONFLICT DO NOTHING RETURNING id"
