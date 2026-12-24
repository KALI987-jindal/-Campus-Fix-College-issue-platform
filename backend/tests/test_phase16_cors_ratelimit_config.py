"""
Phase 16 Security Hardening Regression Tests:
CORS Allowlist, Preflight Handling, Per-IP Rate Limiting, Trusted Proxy IP Parsing,
and Demo Flag Configuration.
"""

from datetime import datetime, timedelta
import pytest

from app import config
from app import main as app_main
from app.models.issue import Issue
from tests.conftest import _auth_header


# ── CORS Configuration & Middleware Tests ────────────────────────────────────

def test_cors_origins_fail_closed_in_production_and_reject_wildcards(monkeypatch):
    """Missing/invalid/wildcard CORS origins fail safely; valid origins normalize cleanly."""
    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    monkeypatch.delenv("CORS_ALLOWED_ORIGINS", raising=False)
    assert config.get_cors_allowed_origins() == []

    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "*, https://*.bad.com, ftp://bad.edu, not-a-url")
    assert config.get_cors_allowed_origins() == []

    monkeypatch.setenv(
        "CORS_ALLOWED_ORIGINS",
        "https://campusfix.college.edu/, http://localhost:5500, *, https://portal.college.edu",
    )
    assert config.get_cors_allowed_origins() == [
        "https://campusfix.college.edu",
        "http://localhost:5500",
        "https://portal.college.edu",
    ]


def test_cors_demo_mode_allows_explicit_local_dev_origins(monkeypatch):
    """Demo mode without CORS_ALLOWED_ORIGINS permits explicit local dev origins without '*'."""
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    monkeypatch.delenv("CORS_ALLOWED_ORIGINS", raising=False)

    origins = config.get_cors_allowed_origins()
    assert "*" not in origins
    assert "http://127.0.0.1:5500" in origins
    assert "http://localhost:5500" in origins


def test_cors_middleware_enforces_allowlist_and_preflight(client, monkeypatch):
    """Allowed origins receive explicit ACAO headers; rejected/empty configs block cross-origin."""
    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    monkeypatch.delenv("CORS_ALLOWED_ORIGINS", raising=False)

    # Production with no configured CORS_ALLOWED_ORIGINS must fail closed
    blocked_simple = client.get("/api/v1/health", headers={"Origin": "https://evil.example.com"})
    assert blocked_simple.status_code == 200
    assert "access-control-allow-origin" not in blocked_simple.headers

    blocked_preflight = client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )
    assert blocked_preflight.status_code == 400
    assert "access-control-allow-origin" not in blocked_preflight.headers

    # Configure explicit allowlist
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://campusfix.college.edu")

    ok_simple = client.get("/api/v1/health", headers={"Origin": "https://campusfix.college.edu"})
    assert ok_simple.status_code == 200
    assert ok_simple.headers.get("access-control-allow-origin") == "https://campusfix.college.edu"
    assert ok_simple.headers.get("access-control-allow-credentials") == "true"

    ok_preflight = client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": "https://campusfix.college.edu",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization, Content-Type",
        },
    )
    assert ok_preflight.status_code == 200
    assert ok_preflight.headers.get("access-control-allow-origin") == "https://campusfix.college.edu"
    assert ok_preflight.headers.get("access-control-allow-credentials") == "true"

    rejected_preflight = client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert rejected_preflight.status_code == 400
    assert "access-control-allow-origin" not in rejected_preflight.headers


# ── Rate Limiting & Trusted Proxy IP Tests ───────────────────────────────────

def test_login_rate_limiting_and_uniform_429_behavior(client, monkeypatch, student_a):
    """Login returns HTTP 429 after limit regardless of whether email exists (no enumeration)."""
    monkeypatch.setenv("RATE_LIMIT_LOGIN_MAX", "3")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    # Mix existing and non-existent emails within the same IP bucket
    for idx in range(3):
        email = student_a.email if idx == 0 else f"missing{idx}@campus.edu"
        resp = client.post("/api/v1/auth/login", json={"email": email, "password": "wrong"})
        assert resp.status_code == 401

    limited_existing = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "password123"},
    )
    assert limited_existing.status_code == 429
    assert "Retry-After" in limited_existing.headers

    limited_missing = client.post(
        "/api/v1/auth/login",
        json={"email": "never_existed@campus.edu", "password": "wrong"},
    )
    assert limited_missing.status_code == 429
    assert limited_missing.json() == limited_existing.json()


def test_register_rate_limiting_enforced(client, monkeypatch, department):
    """Registration enforces per-IP limits with HTTP 429."""
    monkeypatch.setenv("RATE_LIMIT_REGISTER_MAX", "2")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    for i in range(2):
        resp = client.post(
            "/api/v1/auth/register",
            json={
                "full_name": f"Stud {i}",
                "email": f"rl_stud_{i}@campus.edu",
                "password": "Password123!",
                "role": "STUDENT",
                "academic_department_id": department.id,
            },
        )
        assert resp.status_code == 200

    blocked = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Stud 2",
            "email": "rl_stud_2@campus.edu",
            "password": "Password123!",
            "role": "STUDENT",
            "academic_department_id": department.id,
        },
    )
    assert blocked.status_code == 429


def test_upload_and_proof_endpoints_rate_limited(client, db, monkeypatch, tmp_path, department, student_a, technician_user):
    """Both /api/v1/uploads and /api/v1/staff/issues/{id}/proof enforce per-IP HTTP 429 limits."""
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(app_main, "UPLOAD_DIR", tmp_path)
    monkeypatch.setenv("RATE_LIMIT_UPLOAD_MAX", "2")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    valid_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
    for _ in range(2):
        up = client.post(
            "/api/v1/uploads",
            files={"file": ("proof.png", valid_png, "image/png")},
            headers=_auth_header(student_a),
        )
        assert up.status_code == 200

    blocked_upload = client.post(
        "/api/v1/uploads",
        files={"file": ("proof.png", valid_png, "image/png")},
        headers=_auth_header(student_a),
    )
    assert blocked_upload.status_code == 429

    # Proof submission shares the upload limit bucket (or stays blocked when limit reached)
    issue = Issue(
        title="Proof RL Test",
        description="Desc",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="PLUMBING",
        priority="HIGH",
        status="IN_PROGRESS",
        reported_by_user_id=student_a.id,
        assigned_technician_id=technician_user.id,
        location_room_or_block="Room 101",
        sla_deadline=datetime.utcnow() + timedelta(hours=12),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)

    blocked_proof = client.post(
        f"/api/v1/staff/issues/{issue.id}/proof",
        data={"photo_url": "/uploads/303ecc9ed44f42c4980e90d33b613bd9.png", "resolution_note": "Done"},
        headers=_auth_header(technician_user),
    )
    assert blocked_proof.status_code == 429


def test_spoofed_proxy_headers_ignored_unless_trusted_proxy_configured(client, monkeypatch, student_a):
    """Rotating X-Forwarded-For headers must NOT bypass rate limits without TRUSTED_PROXY_IPS."""
    monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
    monkeypatch.setenv("RATE_LIMIT_LOGIN_MAX", "2")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Forwarded-For": "198.51.100.1"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Forwarded-For": "198.51.100.2"},
        ).status_code
        == 401
    )
    # 3rd attempt with another spoofed IP still hits same client bucket -> 429
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Forwarded-For": "198.51.100.3"},
        ).status_code
        == 429
    )

    # When direct client host IS configured as a trusted proxy, distinct forwarded IPs get distinct buckets
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "testclient")
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Forwarded-For": "203.0.113.11"},
        ).status_code
        == 401
    )


def test_registration_policy_exposes_demo_mode_flag(client, monkeypatch):
    """demo_mode_enabled is False in production default and True only when CAMPUS_FIX_DEMO is set."""
    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    prod = client.get("/api/v1/auth/registration-policy")
    assert prod.status_code == 200
    assert prod.json()["demo_mode_enabled"] is False

    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    demo = client.get("/api/v1/auth/registration-policy")
    assert demo.status_code == 200
    assert demo.json()["demo_mode_enabled"] is True
