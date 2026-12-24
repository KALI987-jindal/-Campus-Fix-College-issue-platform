"""
Phase 15 Security Hardening Regression Tests:
Secure Public Registration & Environment-Based Role Policy (/api/v1/auth).

Verifies:
- Production default permits STUDENT self-registration only
- TEACHER and TECHNICIAN self-registration is rejected in production mode
- ADMIN, SUPERVISOR, and HOD self-registration is always rejected (production & demo)
- Explicit demo/local opt-in retains TEACHER and TECHNICIAN self-registration
- Invalid, blank, or null roles are rejected safely; omitted role defaults to STUDENT
- Existing privileged/staff accounts retain full login and /me profile functionality
- Registration policy endpoint reflects production default vs explicit demo configuration
"""

import pytest

from tests.conftest import _auth_header, _make_user


def _register_payload(*, email, role="STUDENT", dept_id=None, trade=None):
    payload = {
        "full_name": "Registration Test User",
        "email": email,
        "password": "StrongPassword123!",
        "academic_department_id": dept_id,
    }
    if role is not ...:
        payload["role"] = role
    if trade is not None:
        payload["trade_specialty"] = trade
    return payload


def test_production_default_allows_only_student_registration(client, monkeypatch, department):
    """Production default (no demo/staff flags) allows STUDENT and blocks TEACHER/TECHNICIAN."""
    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    monkeypatch.delenv("ALLOW_STAFF_SELF_REGISTRATION", raising=False)

    ok = client.post(
        "/api/v1/auth/register",
        json=_register_payload(email="prod.student@campus.edu", role="STUDENT", dept_id=department.id),
    )
    assert ok.status_code == 200
    assert ok.json()["role"] == "STUDENT"
    assert "access_token" not in ok.json()
    assert "campus_fix_session" in ok.cookies

    for blocked_role in ("TEACHER", "teacher", "TECHNICIAN", "technician"):
        resp = client.post(
            "/api/v1/auth/register",
            json=_register_payload(
                email=f"blocked.{blocked_role.lower()}@campus.edu",
                role=blocked_role,
                dept_id=department.id,
                trade="IT" if blocked_role.lower() == "technician" else None,
            ),
        )
        assert resp.status_code == 400
        assert "cannot be self-registered" in resp.json()["detail"]


@pytest.mark.parametrize("privileged_role", ["ADMIN", "SUPERVISOR", "HOD", "admin", "supervisor", "hod"])
def test_admin_supervisor_hod_always_rejected_even_in_demo_mode(
    client, monkeypatch, department, privileged_role
):
    """ADMIN, SUPERVISOR, and HOD self-registration must be blocked in both production and demo modes."""
    for env_key in (None, "ALLOW_STAFF_SELF_REGISTRATION", "CAMPUS_FIX_DEMO"):
        monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
        monkeypatch.delenv("ALLOW_STAFF_SELF_REGISTRATION", raising=False)
        if env_key:
            monkeypatch.setenv(env_key, "1")

        resp = client.post(
            "/api/v1/auth/register",
            json=_register_payload(
                email=f"priv_{privileged_role.lower()}_{env_key}@campus.edu",
                role=privileged_role,
                dept_id=department.id,
            ),
        )
        assert resp.status_code == 400
        assert "cannot be self-registered" in resp.json()["detail"]


@pytest.mark.parametrize("env_key", ["ALLOW_STAFF_SELF_REGISTRATION", "CAMPUS_FIX_DEMO"])
@pytest.mark.parametrize("role", ["TEACHER", "TECHNICIAN"])
def test_explicit_demo_mode_retains_teacher_and_technician_registration(
    client, monkeypatch, department, env_key, role
):
    """Explicit demo/local configuration allows TEACHER and TECHNICIAN self-registration."""
    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    monkeypatch.delenv("ALLOW_STAFF_SELF_REGISTRATION", raising=False)
    monkeypatch.setenv(env_key, "1")

    resp = client.post(
        "/api/v1/auth/register",
        json=_register_payload(
            email=f"demo_{env_key.lower()}_{role.lower()}@campus.edu",
            role=role,
            dept_id=department.id,
            trade="PLUMBING" if role == "TECHNICIAN" else None,
        ),
    )
    assert resp.status_code == 200
    assert resp.json()["role"] == role
    assert "access_token" not in resp.json()
    assert "campus_fix_session" in resp.cookies


def test_invalid_blank_null_and_omitted_roles_handled_safely(client, monkeypatch, department):
    """Invalid, empty, and null roles are rejected; omitted role safely defaults to STUDENT."""
    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    monkeypatch.delenv("ALLOW_STAFF_SELF_REGISTRATION", raising=False)

    for bad_role in ("SUPERUSER", "DEAN", "", "   "):
        resp = client.post(
            "/api/v1/auth/register",
            json=_register_payload(email=f"bad_{abs(hash(bad_role))}@campus.edu", role=bad_role, dept_id=department.id),
        )
        assert resp.status_code == 400

    null_resp = client.post(
        "/api/v1/auth/register",
        json=_register_payload(email="nullrole@campus.edu", role=None, dept_id=department.id),
    )
    assert null_resp.status_code == 422

    omitted_resp = client.post(
        "/api/v1/auth/register",
        json=_register_payload(email="default.student@campus.edu", role=..., dept_id=department.id),
    )
    assert omitted_resp.status_code == 200
    assert omitted_resp.json()["role"] == "STUDENT"


def test_existing_staff_accounts_retain_login_and_profile_in_production(
    client, db, monkeypatch, department, teacher_same_dept, technician_user, admin_user
):
    """Restricting public registration must not affect login or /me for existing provisioned accounts."""
    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    monkeypatch.delenv("ALLOW_STAFF_SELF_REGISTRATION", raising=False)

    for account in (teacher_same_dept, technician_user, admin_user):
        login_resp = client.post(
            "/api/v1/auth/login",
            json={"email": account.email, "password": "password123"},
        )
        assert login_resp.status_code == 200
        assert login_resp.json()["role"] == account.role

        me_resp = client.get("/api/v1/auth/me", headers=_auth_header(account))
        assert me_resp.status_code == 200
        assert me_resp.json()["role"] == account.role


def test_registration_policy_endpoint_reflects_environment_safely(client, monkeypatch):
    """Policy endpoint exposes STUDENT-only by default and enables staff roles only in demo mode."""
    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    monkeypatch.delenv("ALLOW_STAFF_SELF_REGISTRATION", raising=False)

    prod_policy = client.get("/api/v1/auth/registration-policy")
    assert prod_policy.status_code == 200
    assert prod_policy.json()["allowed_roles"] == ["STUDENT"]
    assert prod_policy.json()["staff_self_registration_enabled"] is False

    monkeypatch.setenv("ALLOW_STAFF_SELF_REGISTRATION", "true")
    demo_policy = client.get("/api/v1/auth/registration-policy")
    assert demo_policy.status_code == 200
    assert sorted(demo_policy.json()["allowed_roles"]) == ["STUDENT", "TEACHER", "TECHNICIAN"]
    assert demo_policy.json()["staff_self_registration_enabled"] is True
