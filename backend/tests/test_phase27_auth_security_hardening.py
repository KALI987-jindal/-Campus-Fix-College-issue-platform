"""
Phase 27 Regression & Security Hardening Tests:
1. ALLOW_NON_BROWSER_BEARER_TOKEN explicit gating for POST /api/v1/auth/token
2. Fail-closed HTTP 503 handling on revocation DB errors (is_token_revoked & revoke_token/logout)
3. Strict department ID validation (None vs 0 / negative / bool / nonexistent)
4. ALLOWED_HOSTS and trusted-proxy X-Forwarded-Host / Origin protection
5. Deterministic logout handling for cookie + Bearer combinations
6. Production SECRET_KEY >= 32 bytes, dummy login hash timing mitigation, schema max_length bounds
"""

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import validate_secret_key
from app.database import Base, get_db
from app.main import app
from app.models.department import Department
from app.models.interactions import RevokedToken
from app.models.user import User
from app.services import auth_service
from app.services.auth_service import create_access_token, decode_access_token, hash_password
from tests.conftest import _auth_header


# ── Task 1: Non-Browser Bearer Token Configuration ─────────────────────────────

def test_token_endpoint_disabled_by_default_and_on_malformed_config(client, monkeypatch, student_a):
    """POST /api/v1/auth/token defaults to 403 disabled unless explicitly enabled."""
    monkeypatch.delenv("ALLOW_NON_BROWSER_BEARER_TOKEN", raising=False)
    resp = client.post(
        "/api/v1/auth/token",
        json={"email": student_a.email, "password": "password123"},
    )
    assert resp.status_code == 403
    assert "disabled" in resp.json()["detail"].lower()

    for bad_val in ("0", "false", "no", "invalid", "   ", "2"):
        monkeypatch.setenv("ALLOW_NON_BROWSER_BEARER_TOKEN", bad_val)
        blocked = client.post(
            "/api/v1/auth/token",
            json={"email": student_a.email, "password": "password123"},
        )
        assert blocked.status_code == 403

    # Browser login cookie flow must still work normally while /token is disabled
    login = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "password123"},
    )
    assert login.status_code == 200
    assert "campus_fix_session" in login.cookies


@pytest.mark.parametrize("enabled_val", ["1", "true", "YES"])
def test_token_endpoint_works_when_explicitly_enabled_without_browser_headers(
    client, monkeypatch, student_a, enabled_val
):
    monkeypatch.setenv("ALLOW_NON_BROWSER_BEARER_TOKEN", enabled_val)
    resp = client.post(
        "/api/v1/auth/token",
        json={"email": student_a.email, "password": "password123"},
    )
    assert resp.status_code == 200
    assert isinstance(resp.json().get("access_token"), str)

    # Browser metadata headers must still be blocked even when enabled
    blocked = client.post(
        "/api/v1/auth/token",
        json={"email": student_a.email, "password": "password123"},
        headers={"Origin": "https://portal.campus.edu"},
    )
    assert blocked.status_code == 403


# ── Task 2: Fail-Closed Database Revocation Errors ───────────────────────────

def test_revocation_check_db_error_fails_closed_with_503_and_recovers(monkeypatch):
    """Missing revoked_tokens table or SQLAlchemy error must return HTTP 503 (never 200 or 500)."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    eng = sa.create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Sess = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    Base.metadata.create_all(bind=eng)

    with Sess() as s:
        dept = Department(name="Eng", code="ENG", building_name="B1")
        s.add(dept)
        s.flush()
        user = User(
            full_name="FailClosed",
            email="fc@campus.edu",
            hashed_password=hash_password("StrongPassword123"),
            role="STUDENT",
            academic_department_id=dept.id,
        )
        s.add(user)
        s.commit()

    def _override():
        db = Sess()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override
    try:
        with TestClient(app, base_url="http://127.0.0.1:8000", raise_server_exceptions=False) as c:
            login = c.post("/api/v1/auth/login", json={"email": "fc@campus.edu", "password": "StrongPassword123"})
            assert login.status_code == 200
            csrf = c.cookies.get("campus_fix_csrf")

            # Drop revoked_tokens -> auth check and logout must fail closed with HTTP 503
            with eng.begin() as conn:
                conn.execute(sa.text("DROP TABLE revoked_tokens"))

            me_err = c.get("/api/v1/auth/me")
            assert me_err.status_code == 503

            logout_err = c.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
            assert logout_err.status_code == 503

            # Recreate table -> system recovers cleanly
            Base.metadata.create_all(bind=eng)
            assert c.get("/api/v1/auth/me").status_code == 200
            assert c.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
            assert c.get("/api/v1/auth/me").status_code == 401
    finally:
        app.dependency_overrides.clear()
        eng.dispose()


def test_revocation_operational_error_during_commit_rolls_back_and_returns_503(client, db, monkeypatch, student_a):
    """Failed DB commit inside revoke_token rolls back and returns 503 instead of claiming logout succeeded."""
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    login = client.post("/api/v1/auth/login", json={"email": student_a.email, "password": "password123"})
    assert login.status_code == 200
    csrf = client.cookies.get("campus_fix_csrf")

    def _boom():
        raise OperationalError("COMMIT", {}, Exception("simulated disk I/O error"))

    monkeypatch.setattr(db, "commit", _boom)
    resp = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert resp.status_code == 503


# ── Task 3: Department ID Validation ─────────────────────────────────────────

@pytest.mark.parametrize("bad_dept_id", [0, -1, -99, False, True, "abc"])
def test_register_and_provision_reject_zero_negative_bool_and_invalid_dept_ids(
    client, admin_user, bad_dept_id
):
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Bad Dept Student",
            "email": "baddept.student@campus.edu",
            "password": "StrongPassword123",
            "role": "STUDENT",
            "academic_department_id": bad_dept_id,
        },
    )
    assert reg.status_code in (400, 422)

    prov = client.post(
        "/api/v1/admin/users",
        json={
            "full_name": "Bad Dept Supervisor",
            "email": "baddept.sup@campus.edu",
            "password": "StrongPassword123",
            "role": "SUPERVISOR",
            "academic_department_id": bad_dept_id,
        },
        headers=_auth_header(admin_user),
    )
    assert prov.status_code in (400, 422)


def test_register_rejects_nonexistent_positive_dept_but_allows_departmentless_student(client):
    missing = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Missing Dept",
            "email": "missingdept@campus.edu",
            "password": "StrongPassword123",
            "role": "STUDENT",
            "academic_department_id": 999999,
        },
    )
    assert missing.status_code == 400

    ok_none = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Campus Student",
            "email": "nodept.student@campus.edu",
            "password": "StrongPassword123",
            "role": "STUDENT",
            "academic_department_id": None,
        },
    )
    assert ok_none.status_code == 200
    assert ok_none.json()["academic_department_id"] is None


# ── Task 4: Trusted Host and Forwarded Header Validation ─────────────────────

def test_spoofed_host_and_forwarded_headers_rejected_unless_trusted(db, monkeypatch, student_a, department):
    """Untrusted Host or spoofed X-Forwarded-Host cannot whitelist attacker Origin."""
    from fastapi.testclient import TestClient

    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("CORS_ALLOWED_ORIGINS", raising=False)
    monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
    monkeypatch.setenv("COOKIE_SECURE", "0")

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    try:
        with TestClient(app, base_url="http://127.0.0.1:8000") as c:
            c.post("/api/v1/auth/login", json={"email": student_a.email, "password": "password123"})
            csrf = c.cookies.get("campus_fix_csrf")
            issue_payload = {
                "title": "Host test",
                "description": "Body",
                "scope": "DEPARTMENT_ONLY",
                "academic_department_id": department.id,
                "service_trade": "IT",
                "priority": "LOW",
                "location_room_or_block": "R1",
            }

            # Arbitrary Host + matching Origin must fail closed in production
            spoof_host = c.post(
                "/api/v1/issues",
                json=issue_payload,
                headers={"Host": "evil.attacker", "Origin": "http://evil.attacker", "X-CSRF-Token": csrf},
            )
            assert spoof_host.status_code == 403

            # Explicit ALLOWED_HOSTS permits configured host/origin & rejects unlisted host
            monkeypatch.setenv("ALLOWED_HOSTS", "portal.campus.edu")
            bad_host = c.post(
                "/api/v1/issues",
                json=issue_payload,
                headers={"Host": "evil.attacker", "Origin": "https://portal.campus.edu", "X-CSRF-Token": csrf},
            )
            assert bad_host.status_code in (400, 403)

            # Spoofed X-Forwarded-Host without trusted proxy must NOT allow attacker origin
            spoof_xfh = c.post(
                "/api/v1/issues",
                json=issue_payload,
                headers={
                    "Host": "portal.campus.edu",
                    "X-Forwarded-Host": "evil.attacker",
                    "X-Forwarded-Proto": "https",
                    "Origin": "https://evil.attacker",
                    "X-CSRF-Token": csrf,
                },
            )
            assert spoof_xfh.status_code == 403

            # With trusted proxy matching TestClient peer ("testclient"), legitimate X-Forwarded-* + ALLOWED_HOSTS works
            monkeypatch.setenv("TRUSTED_PROXY_IPS", "testclient")
            monkeypatch.setenv("ALLOWED_HOSTS", "portal.campus.edu")
            ok_proxy = c.post(
                "/api/v1/issues",
                json=issue_payload,
                headers={
                    "Host": "internal-upstream:8000",
                    "X-Forwarded-Host": "portal.campus.edu",
                    "X-Forwarded-Proto": "https",
                    "Origin": "https://portal.campus.edu",
                    "X-CSRF-Token": csrf,
                },
            )
            assert ok_proxy.status_code == 200
    finally:
        app.dependency_overrides.clear()


# ── Task 5: Logout Dual-Credential Edge Cases ────────────────────────────────

def test_logout_handles_cookie_plus_invalid_or_valid_bearer_safely(client, db, monkeypatch, student_a):
    """Invalid Bearer must not silently discard valid cookie; two valid tokens must both revoke."""
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    monkeypatch.setenv("ALLOW_NON_BROWSER_BEARER_TOKEN", "1")

    login = client.post("/api/v1/auth/login", json={"email": student_a.email, "password": "password123"})
    assert login.status_code == 200
    cookie_jwt = client.cookies.get("campus_fix_session")
    csrf = client.cookies.get("campus_fix_csrf")
    cookie_jti = decode_access_token(cookie_jwt)["jti"]

    # 1. Valid cookie + invalid Bearer -> rejected, cookie NOT falsely discarded without revoking
    bad_combo = client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": "Bearer bogus.token.value", "X-CSRF-Token": csrf},
    )
    assert bad_combo.status_code in (401, 403)
    assert db.query(RevokedToken).filter(RevokedToken.jti == cookie_jti).first() is None
    assert client.get("/api/v1/auth/me").status_code == 200

    # 2. Both valid cookie AND distinct valid Bearer -> BOTH revoked persistently
    other_bearer = create_access_token({"sub": str(student_a.id), "role": student_a.role})
    other_jti = decode_access_token(other_bearer)["jti"]
    assert other_jti != cookie_jti

    both_ok = client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {other_bearer}", "X-CSRF-Token": csrf},
    )
    assert both_ok.status_code == 200
    assert db.query(RevokedToken).filter(RevokedToken.jti == cookie_jti).first() is not None
    assert db.query(RevokedToken).filter(RevokedToken.jti == other_jti).first() is not None

    # Replay of both revoked credentials fails with 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {other_bearer}"}).status_code == 401
    client.cookies.set("campus_fix_session", cookie_jwt)
    assert client.get("/api/v1/auth/me").status_code == 401


# ── Task 6: SECRET_KEY Length, Login Timing Mitigation & Schema Bounds ───────

def test_secret_key_length_validation_enforced_in_production_not_demo():
    short_secret = "too-short-secret"
    with pytest.raises(RuntimeError) as exc_info:
        validate_secret_key(short_secret, demo_mode=False)
    assert "32" in str(exc_info.value)
    assert short_secret not in str(exc_info.value)

    assert validate_secret_key(short_secret, demo_mode=True) == short_secret
    strong_secret = "a" * 32
    assert validate_secret_key(strong_secret, demo_mode=False) == strong_secret


def test_login_performs_dummy_password_verify_for_nonexistent_email(client, monkeypatch):
    """Nonexistent emails still trigger dummy hash verification to reduce timing differences."""
    calls = []
    original_verify = auth_service.verify_password

    def _spy_verify(plain, hashed):
        calls.append((plain, hashed))
        return original_verify(plain, hashed)

    import app.routers.auth as auth_router
    monkeypatch.setattr(auth_router, "verify_password", _spy_verify)

    resp = client.post("/api/v1/auth/login", json={"email": "missing.timing@campus.edu", "password": "anyPassword1"})
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Incorrect email or password"
    assert len(calls) == 1


def test_schema_max_lengths_enforced_on_register_and_provision(client, admin_user, department):
    for field, limit in (("full_name", 100), ("phone_number", 20), ("designation", 100)):
        payload = {
            "full_name": "Valid Name",
            "email": f"maxlen_{field}@campus.edu",
            "password": "StrongPassword123",
            "role": "STUDENT",
            "academic_department_id": department.id,
        }
        payload[field] = "x" * (limit + 1)
        assert client.post("/api/v1/auth/register", json=payload).status_code == 422

        admin_payload = {
            **payload,
            "email": f"admin_maxlen_{field}@campus.edu",
            "role": "SUPERVISOR",
        }
        assert (
            client.post("/api/v1/admin/users", json=admin_payload, headers=_auth_header(admin_user)).status_code
            == 422
        )
