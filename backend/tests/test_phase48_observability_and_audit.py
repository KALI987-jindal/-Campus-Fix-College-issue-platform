"""
Phase 48 Regression & Security Tests:
Request Correlation IDs (ContextVar), Structured Security Audit Logging,
Sensitive Data Redaction, Sanitized 500 Handling, and Alembic Logger Preservation.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import io
import json
import logging
from pathlib import Path
from alembic import command
from alembic.config import Config
from fastapi import APIRouter
from fastapi.testclient import TestClient
import httpx
import pytest

from app import config as app_config
from app.main import app
from app.models.issue import Issue
from app.services import observability_service, sla_service
from app.services.sla_service import evaluate_overdue_sla_breaches
from tests.conftest import TestSession, _auth_header

VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    + b"\x00" * 32
)


def _extract_security_events(caplog) -> list[dict]:
    events = []
    for record in caplog.records:
        if record.name == observability_service.security_logger.name:
            events.append(json.loads(record.getMessage()))
    return events


# ── 1, 2, 3, 4. Request ID Generation, Validation & Propagation ───────────────

def test_request_id_generated_accepted_and_rejected_when_malformed_or_oversized(client, caplog, student_a):
    """Verify valid X-Request-ID propagation, UUID fallback on invalid/oversized IDs, and log correlation."""
    caplog.set_level(logging.INFO)

    # 1. Missing X-Request-ID generates a 32-hex UUID4 and echoes it
    r1 = client.get("/api/v1/health")
    assert r1.status_code == 200
    gen_id = r1.headers.get("X-Request-ID")
    assert gen_id is not None and len(gen_id) == 32
    assert observability_service.VALID_REQUEST_ID_RE.match(gen_id)

    # 2. Valid incoming X-Request-ID is echoed and placed into security logs
    custom_id = "trace-edge-01_ABC.9"
    r2 = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "password123"},
        headers={"X-Request-ID": custom_id},
    )
    assert r2.status_code == 200
    assert r2.headers.get("X-Request-ID") == custom_id
    events = _extract_security_events(caplog)
    assert any(e["event"] == "auth.login" and e["request_id"] == custom_id for e in events)

    # 3. Malformed, log-injection, empty, or >64-char X-Request-IDs are replaced cleanly
    for bad_id in ["", "   ", "bad id with spaces", "inj\r\nforged", "<script>alert(1)</script>", "x" * 65]:
        r_bad = client.get("/api/v1/health", headers={"X-Request-ID": bad_id})
        assert r_bad.status_code == 200
        returned = r_bad.headers.get("X-Request-ID")
        assert returned != bad_id
        assert returned is not None and len(returned) == 32


def test_request_id_propagates_across_http_errors_and_isolated_concurrently():
    """Concurrent overlapping requests preserve independent ContextVar request IDs without cross-talk."""
    router = APIRouter()

    @router.get("/__test_phase48_concurrent")
    async def _concurrent_probe(delay: float = 0.0):
        initial = observability_service.get_request_id()
        await asyncio.sleep(delay)
        after = observability_service.get_request_id()
        return {"initial": initial, "after": after}

    app.include_router(router)
    try:
        async def _run():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
                r1, r2 = await asyncio.gather(
                    ac.get("/__test_phase48_concurrent?delay=0.05", headers={"X-Request-ID": "req-alpha-1"}),
                    ac.get("/__test_phase48_concurrent?delay=0.01", headers={"X-Request-ID": "req-beta-2"}),
                )
            assert r1.json() == {"initial": "req-alpha-1", "after": "req-alpha-1"}
            assert r1.headers.get("X-Request-ID") == "req-alpha-1"
            assert r2.json() == {"initial": "req-beta-2", "after": "req-beta-2"}
            assert r2.headers.get("X-Request-ID") == "req-beta-2"

        asyncio.run(_run())
        # ContextVar must be clean outside request execution
        assert observability_service.get_request_id() is None
    finally:
        app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", "") != "/__test_phase48_concurrent"]


# ── 5. Sanitized 500 Responses & Preserved HTTPException Behavior ────────────

def test_unhandled_exception_returns_sanitized_500_while_logging_traceback_server_side(caplog):
    """Unhandled exceptions return generic 500 JSON with request_id without leaking SQL/paths/secrets."""
    router = APIRouter()

    @router.get("/__test_phase48_boom")
    def _boom():
        raise RuntimeError(
            "SELECT * FROM users WHERE secret='LEAK_ME' path=C:/secret/campus_fix.db"
        )

    app.include_router(router)
    caplog.set_level(logging.ERROR)
    try:
        safe_client = TestClient(app, raise_server_exceptions=False)
        resp = safe_client.get("/__test_phase48_boom", headers={"X-Request-ID": "boom-trace-500"})
        assert resp.status_code == 500
        assert resp.headers.get("X-Request-ID") == "boom-trace-500"
        assert resp.json() == {"detail": "Internal server error", "request_id": "boom-trace-500"}
        assert "LEAK_ME" not in resp.text
        assert "SELECT * FROM users" not in resp.text
        assert "campus_fix.db" not in resp.text
        assert "Traceback" not in resp.text

        # Server logs must record full traceback and matching request_id
        assert "boom-trace-500" in caplog.text
        assert "RuntimeError" in caplog.text
        events = _extract_security_events(caplog)
        assert any(
            e["event"] == "http.unhandled_exception"
            and e["request_id"] == "boom-trace-500"
            and e["error_type"] == "RuntimeError"
            for e in events
        )
    finally:
        app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", "") != "/__test_phase48_boom"]


def test_http_exception_behavior_preserved_with_request_id(client, caplog, student_a):
    """HTTPException status codes, WWW-Authenticate headers, and details stay unchanged alongside X-Request-ID."""
    caplog.set_level(logging.INFO)
    unauth = client.get("/api/v1/auth/me", headers={"X-Request-ID": "unauth-401"})
    assert unauth.status_code == 401
    assert unauth.headers.get("X-Request-ID") == "unauth-401"
    assert "Bearer" in unauth.headers.get("WWW-Authenticate", "")

    forbid = client.get("/api/v1/admin/dashboard", headers={**_auth_header(student_a), "X-Request-ID": "forbid-403"})
    assert forbid.status_code == 403
    assert forbid.headers.get("X-Request-ID") == "forbid-403"

    missing = client.get("/api/v1/issues/999999", headers={**_auth_header(student_a), "X-Request-ID": "miss-404"})
    assert missing.status_code == 404
    assert missing.headers.get("X-Request-ID") == "miss-404"

    events = _extract_security_events(caplog)
    assert any(e["event"] == "http.access_denied" and e["status_code"] == 401 and e["request_id"] == "unauth-401" for e in events)
    assert any(e["event"] == "http.access_denied" and e["status_code"] == 403 and e["request_id"] == "forbid-403" for e in events)


# ── 6. Structured Security Events & Strict Secret/PII Redaction ──────────────

def test_structured_security_events_and_zero_secret_or_pii_leakage(
    client, db, caplog, monkeypatch, department, student_a, supervisor_user, technician_user, admin_user
):
    """All core security events emit structured JSON logs with zero secrets, tokens, cookies, or raw emails."""
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_MAX", "2")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    bad_pw = "WrongSecretPassword!99"
    # 1. Login failure + rate-limit 429
    for _ in range(2):
        assert client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": bad_pw},
            headers={"X-Request-ID": "login-fail-req"},
        ).status_code == 401
    assert client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": bad_pw},
        headers={"X-Request-ID": "rate-limit-req"},
    ).status_code == 429

    # Reset rate limits & perform valid cookie login + CSRF logout
    from app.services.rate_limit_service import reset_rate_limiter
    reset_rate_limiter()

    login_ok = client.post(
        "/api/v1/auth/login",
        json={"email": admin_user.email, "password": "password123"},
        headers={"X-Request-ID": "login-ok-req"},
    )
    assert login_ok.status_code == 200
    csrf_tok = login_ok.json()["csrf_token"]
    session_cookie_val = client.cookies.get(app_config.SESSION_COOKIE_NAME)

    # Admin provisions a teacher
    prov_pw = "ProvisionSecret#2026"
    prov_email = "audit.teacher.secret@campus.edu"
    prov_resp = client.post(
        "/api/v1/admin/users",
        json={
            "full_name": "Audit Secret Teacher",
            "email": prov_email,
            "password": prov_pw,
            "role": "TEACHER",
            "academic_department_id": department.id,
        },
        headers={"X-CSRF-Token": csrf_tok, "X-Request-ID": "prov-req"},
    )
    assert prov_resp.status_code == 201

    # Logout & revocation
    logout_resp = client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": csrf_tok, "X-Request-ID": "logout-req"},
    )
    assert logout_resp.status_code == 200

    # Issue workflow: create -> assign -> IN_PROGRESS -> upload -> proof -> verify -> SLA breach
    issue = Issue(
        title="Audit Trail Leak",
        description="Testing security audit logs",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="PLUMBING",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="Room 201",
        sla_deadline=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=4),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)

    client.put(
        f"/api/v1/staff/issues/{issue.id}/assign",
        json={"assigned_technician_id": technician_user.id},
        headers={**_auth_header(supervisor_user), "X-Request-ID": "assign-req"},
    )
    client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={"status": "IN_PROGRESS"},
        headers={**_auth_header(technician_user), "X-Request-ID": "status-req"},
    )
    up_resp = client.post(
        "/api/v1/uploads",
        files={"file": ("proof.png", io.BytesIO(VALID_PNG_BYTES), "image/png")},
        headers={**_auth_header(technician_user), "X-Request-ID": "upload-req"},
    )
    assert up_resp.status_code == 200
    client.post(
        f"/api/v1/staff/issues/{issue.id}/proof",
        data={"photo_url": up_resp.json()["url"], "photo_type": "AFTER_FIX", "resolution_note": "Fixed"},
        headers={**_auth_header(technician_user), "X-Request-ID": "proof-req"},
    )
    client.post(
        f"/api/v1/issues/{issue.id}/verify",
        json={"action": "ACCEPT", "star_rating": 5},
        headers={**_auth_header(student_a), "X-Request-ID": "verify-req"},
    )

    overdue = Issue(
        title="Audit Overdue SLA",
        description="Trigger SLA evaluator log",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="IT",
        priority="CRITICAL",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="Room 101",
        sla_deadline=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10),
    )
    db.add(overdue)
    db.commit()
    evaluate_overdue_sla_breaches(TestSession)

    events = _extract_security_events(caplog)
    event_names = {e["event"] for e in events}
    expected_events = {
        "auth.login",
        "rate_limit.rejected",
        "admin.user_provisioned",
        "auth.token_revoked",
        "auth.logout",
        "issue.assigned",
        "issue.status_changed",
        "upload.created",
        "issue.proof_uploaded",
        "issue.verified",
        "sla.breaches_evaluated",
    }
    assert expected_events.issubset(event_names)

    # Strict redaction check across ALL emitted log text
    log_dump = caplog.text
    for forbidden_secret in (
        bad_pw,
        "password123",
        prov_pw,
        prov_email,
        student_a.email,
        admin_user.email,
        csrf_tok,
        session_cookie_val or "UNUSED_SESSION",
        app_config.SECRET_KEY,
        "eyJ",
    ):
        assert forbidden_secret not in log_dump


# ── 7. Alembic Logger Preservation ───────────────────────────────────────────

def test_alembic_programmatic_run_does_not_disable_existing_app_loggers(tmp_path):
    """Running Alembic via backend/alembic/env.py must keep pre-existing app loggers enabled."""
    sla_service.logger.disabled = False
    observability_service.security_logger.disabled = False

    alembic_ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    scratch_db = tmp_path / "phase48_logger_alembic.db"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{scratch_db.as_posix()}")

    command.upgrade(cfg, "head")

    assert sla_service.logger.disabled is False
    assert observability_service.security_logger.disabled is False
    assert observability_service.app_logger.disabled is False

