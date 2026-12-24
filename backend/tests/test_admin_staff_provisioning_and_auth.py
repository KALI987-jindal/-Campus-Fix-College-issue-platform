"""
Phase 23 Regression & Security Tests:
1. Admin-only privileged staff provisioning (POST /api/v1/admin/users)
2. Server-side email format validation and normalization
3. Minimum password length validation on registration & provisioning
4. Password hashing upgrade (PBKDF2-SHA256 600,000 iterations) & rehash-on-login
"""

import hashlib
import logging
import secrets
import pytest

from app.models.user import User
from app.services.auth_service import hash_password, verify_password, needs_rehash
from tests.conftest import _auth_header


def _legacy_hash_100k(password: str) -> str:
    salt = secrets.token_hex(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000)
    return f"{salt}${key.hex()}"


# ── 1. Admin-Only Privileged Provisioning ────────────────────────────────────

@pytest.mark.parametrize(
    "role,extra",
    [
        ("TEACHER", {"use_dept": True, "trade_specialty": None}),
        ("HOD", {"use_dept": True, "trade_specialty": None}),
        ("SUPERVISOR", {"use_dept": False, "trade_specialty": None}),
        ("TECHNICIAN", {"use_dept": False, "trade_specialty": "  plumbing  "}),
        ("ADMIN", {"use_dept": False, "trade_specialty": None}),
    ],
)
def test_admin_can_provision_all_privileged_roles_and_account_can_login(
    client, db, caplog, admin_user, department, role, extra
):
    """ADMIN can create TEACHER, HOD, SUPERVISOR, TECHNICIAN, and ADMIN accounts; secrets are never returned/logged."""
    caplog.set_level(logging.DEBUG)
    raw_password = "Provisioned#2026!"
    payload = {
        "full_name": f"  Provisioned {role.title()}  ",
        "email": f"  New.{role}@Campus.EDU  ",
        "password": raw_password,
        "role": role.lower(),
        "designation": f"Senior {role.title()}",
    }
    if extra["use_dept"]:
        payload["academic_department_id"] = department.id
    if extra["trade_specialty"] is not None:
        payload["trade_specialty"] = extra["trade_specialty"]

    resp = client.post("/api/v1/admin/users", json=payload, headers=_auth_header(admin_user))
    assert resp.status_code == 201, f"Expected 201 for {role}, got {resp.status_code}: {resp.text}"

    data = resp.json()
    expected_email = f"new.{role.lower()}@campus.edu"
    assert data["email"] == expected_email
    assert data["role"] == role
    assert data["full_name"] == f"Provisioned {role.title()}"
    assert "hashed_password" not in data
    assert "password" not in data

    if role == "TECHNICIAN":
        assert data["trade_specialty"] == "PLUMBING"
    else:
        assert data["trade_specialty"] is None

    # Plaintext password must never appear in logs
    assert raw_password not in caplog.text

    # Stored hash uses upgraded format & user can log in immediately
    created = db.query(User).filter(User.email == expected_email).first()
    assert created is not None
    assert created.hashed_password != raw_password
    assert created.hashed_password.startswith("pbkdf2_sha256$600000$")

    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": expected_email, "password": raw_password},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["role"] == role
    assert login_resp.json()["user_id"] == created.id


def test_provision_endpoint_requires_admin_authentication(
    client, department, student_a, teacher_same_dept, hod_user, supervisor_user, technician_user
):
    """Unauthenticated and non-ADMIN roles must be rejected from POST /api/v1/admin/users."""
    payload = {
        "full_name": "Unauthorized Target",
        "email": "unauth_staff@campus.edu",
        "password": "StrongPassword123",
        "role": "TEACHER",
        "academic_department_id": department.id,
    }

    unauth = client.post("/api/v1/admin/users", json=payload)
    assert unauth.status_code == 401

    for non_admin in (student_a, teacher_same_dept, hod_user, supervisor_user, technician_user):
        resp = client.post("/api/v1/admin/users", json=payload, headers=_auth_header(non_admin))
        assert resp.status_code == 403, f"Expected 403 for {non_admin.role}, got {resp.status_code}"


@pytest.mark.parametrize("bad_role", ["STUDENT", "student", "SUPERUSER", "", "   "])
def test_admin_provision_rejects_student_and_unknown_roles(client, db, admin_user, department, bad_role):
    """Privileged provisioning endpoint must reject STUDENT and unrecognized roles."""
    resp = client.post(
        "/api/v1/admin/users",
        json={
            "full_name": "Bad Role Target",
            "email": "badrole@campus.edu",
            "password": "StrongPassword123",
            "role": bad_role,
            "academic_department_id": department.id,
        },
        headers=_auth_header(admin_user),
    )
    assert resp.status_code in (400, 422)
    assert db.query(User).filter(User.email == "badrole@campus.edu").first() is None


def test_admin_provision_validates_departments_and_technician_trades(client, admin_user, department):
    """TEACHER/HOD require valid department IDs; TECHNICIAN requires a recognized service trade."""
    # TEACHER without department -> rejected
    no_dept = client.post(
        "/api/v1/admin/users",
        json={
            "full_name": "Missing Dept Teacher",
            "email": "nodept.teacher@campus.edu",
            "password": "StrongPassword123",
            "role": "TEACHER",
        },
        headers=_auth_header(admin_user),
    )
    assert no_dept.status_code in (400, 422)

    # HOD with nonexistent department ID -> rejected
    bad_dept = client.post(
        "/api/v1/admin/users",
        json={
            "full_name": "Bad Dept HOD",
            "email": "baddept.hod@campus.edu",
            "password": "StrongPassword123",
            "role": "HOD",
            "academic_department_id": 999999,
        },
        headers=_auth_header(admin_user),
    )
    assert bad_dept.status_code == 400

    # TECHNICIAN without trade -> rejected
    no_trade = client.post(
        "/api/v1/admin/users",
        json={
            "full_name": "No Trade Tech",
            "email": "notrade.tech@campus.edu",
            "password": "StrongPassword123",
            "role": "TECHNICIAN",
            "academic_department_id": department.id,
        },
        headers=_auth_header(admin_user),
    )
    assert no_trade.status_code in (400, 422)

    # TECHNICIAN with invalid trade -> rejected
    bad_trade = client.post(
        "/api/v1/admin/users",
        json={
            "full_name": "Bad Trade Tech",
            "email": "badtrade.tech@campus.edu",
            "password": "StrongPassword123",
            "role": "TECHNICIAN",
            "trade_specialty": "WIZARD",
        },
        headers=_auth_header(admin_user),
    )
    assert bad_trade.status_code in (400, 422)

    # Non-TECHNICIAN supplying trade_specialty -> rejected
    teacher_trade = client.post(
        "/api/v1/admin/users",
        json={
            "full_name": "Teacher With Trade",
            "email": "tradeteacher@campus.edu",
            "password": "StrongPassword123",
            "role": "TEACHER",
            "academic_department_id": department.id,
            "trade_specialty": "PLUMBING",
        },
        headers=_auth_header(admin_user),
    )
    assert teacher_trade.status_code in (400, 422)


def test_admin_provision_rejects_duplicate_email_after_normalization(client, admin_user, department, teacher_same_dept):
    """Duplicate email (differing in case/whitespace) must fail with HTTP 400."""
    resp = client.post(
        "/api/v1/admin/users",
        json={
            "full_name": "Dup Teacher",
            "email": f"  {teacher_same_dept.email.upper()}  ",
            "password": "StrongPassword123",
            "role": "TEACHER",
            "academic_department_id": department.id,
        },
        headers=_auth_header(admin_user),
    )
    assert resp.status_code == 400
    assert "already registered" in resp.json()["detail"]


def test_public_registration_remains_restricted_to_student_in_production(client, monkeypatch, department):
    """Adding admin provisioning must keep public registration locked to STUDENT by default."""
    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    monkeypatch.delenv("ALLOW_STAFF_SELF_REGISTRATION", raising=False)

    for role in ("TEACHER", "HOD", "SUPERVISOR", "TECHNICIAN", "ADMIN"):
        resp = client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Attempt",
                "email": f"public_{role.lower()}@campus.edu",
                "password": "StrongPassword123",
                "role": role,
                "academic_department_id": department.id,
                "trade_specialty": "IT" if role == "TECHNICIAN" else None,
            },
        )
        assert resp.status_code == 400


# ── 2. Email Validation & Normalization ──────────────────────────────────────

@pytest.mark.parametrize(
    "raw_email,expected_email",
    [
        ("alice.student@campus.edu", "alice.student@campus.edu"),
        ("  Bob.Student+CSE@College.EDU  ", "bob.student+cse@college.edu"),
    ],
)
def test_register_accepts_valid_and_normalizes_email(client, department, raw_email, expected_email):
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Email Valid Student",
            "email": raw_email,
            "password": "ValidPassword123",
            "role": "STUDENT",
            "academic_department_id": department.id,
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["email"] == expected_email


@pytest.mark.parametrize(
    "invalid_email",
    [
        "",
        "   ",
        "not-an-email",
        "@campus.edu",
        "user@",
        "user@localhost",
        "user@campus",
        "has space@campus.edu",
        "a..b@campus.edu",
        ".leadingdot@campus.edu",
        "user@@campus.edu",
        "user@.campus.edu",
    ],
)
def test_register_and_provision_reject_invalid_emails(client, admin_user, department, invalid_email):
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Bad Email",
            "email": invalid_email,
            "password": "ValidPassword123",
            "role": "STUDENT",
            "academic_department_id": department.id,
        },
    )
    assert reg.status_code == 422

    prov = client.post(
        "/api/v1/admin/users",
        json={
            "full_name": "Bad Email",
            "email": invalid_email,
            "password": "ValidPassword123",
            "role": "TEACHER",
            "academic_department_id": department.id,
        },
        headers=_auth_header(admin_user),
    )
    assert prov.status_code == 422


def test_register_rejects_duplicate_email_case_and_whitespace_insensitive(client, department):
    first = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "First Student",
            "email": "Dup.Check@Campus.EDU",
            "password": "ValidPassword123",
            "role": "STUDENT",
            "academic_department_id": department.id,
        },
    )
    assert first.status_code == 200
    assert first.json()["email"] == "dup.check@campus.edu"

    second = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Second Student",
            "email": "  dup.check@campus.edu ",
            "password": "ValidPassword123",
            "role": "STUDENT",
            "academic_department_id": department.id,
        },
    )
    assert second.status_code == 400
    assert "already registered" in second.json()["detail"]


# ── 3. Password Validation ───────────────────────────────────────────────────

@pytest.mark.parametrize("weak_password", ["", "   ", "        ", "short", "1234567"])
def test_register_and_provision_enforce_minimum_password_length(client, admin_user, department, weak_password):
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Weak Pass Student",
            "email": "weakpass.student@campus.edu",
            "password": weak_password,
            "role": "STUDENT",
            "academic_department_id": department.id,
        },
    )
    assert reg.status_code == 422

    prov = client.post(
        "/api/v1/admin/users",
        json={
            "full_name": "Weak Pass Teacher",
            "email": "weakpass.teacher@campus.edu",
            "password": weak_password,
            "role": "TEACHER",
            "academic_department_id": department.id,
        },
        headers=_auth_header(admin_user),
    )
    assert prov.status_code == 422


# ── 4. Password Hashing Upgrade & Rehash-on-Login ────────────────────────────

def test_hash_password_uses_600k_versioned_format_and_verifies_both_old_and_new():
    raw = "CampusFix#2026"
    new_hash = hash_password(raw)
    assert new_hash.startswith("pbkdf2_sha256$600000$")
    assert verify_password(raw, new_hash) is True
    assert verify_password("wrong", new_hash) is False
    assert needs_rehash(new_hash) is False

    old_hash = _legacy_hash_100k(raw)
    assert not old_hash.startswith("pbkdf2_sha256$")
    assert verify_password(raw, old_hash) is True
    assert verify_password("wrong", old_hash) is False
    assert needs_rehash(old_hash) is True

    lower_iter_versioned = new_hash.replace("pbkdf2_sha256$600000$", "pbkdf2_sha256$100000$")
    assert needs_rehash(lower_iter_versioned) is True
    assert verify_password("wrong", "malformed-hash") is False


def test_rehash_on_login_upgrades_legacy_100k_hash_without_breaking_existing_account(client, db, department):
    """Existing 100k-iteration accounts log in seamlessly and silently upgrade their stored hash to 600k."""
    raw = "legacySecret99"
    legacy_hash = _legacy_hash_100k(raw)
    legacy_user = User(
        full_name="Legacy User",
        email="legacy.user@campus.edu",
        hashed_password=legacy_hash,
        role="STUDENT",
        academic_department_id=department.id,
    )
    db.add(legacy_user)
    db.commit()
    db.refresh(legacy_user)

    # Wrong password must NOT upgrade or alter the stored hash
    bad_login = client.post(
        "/api/v1/auth/login",
        json={"email": "legacy.user@campus.edu", "password": "wrongPassword1"},
    )
    assert bad_login.status_code == 401
    db.refresh(legacy_user)
    assert legacy_user.hashed_password == legacy_hash

    # Valid password logs in and upgrades stored hash to pbkdf2_sha256$600000$...
    good_login = client.post(
        "/api/v1/auth/login",
        json={"email": "legacy.user@campus.edu", "password": raw},
    )
    assert good_login.status_code == 200
    assert "access_token" not in good_login.json()
    assert "campus_fix_session" in good_login.cookies

    db.refresh(legacy_user)
    upgraded_hash = legacy_user.hashed_password
    assert upgraded_hash != legacy_hash
    assert upgraded_hash != raw
    assert upgraded_hash.startswith("pbkdf2_sha256$600000$")
    assert verify_password(raw, upgraded_hash) is True
    assert needs_rehash(upgraded_hash) is False

    # Subsequent login succeeds and keeps the same 600k hash
    second_login = client.post(
        "/api/v1/auth/login",
        json={"email": "legacy.user@campus.edu", "password": raw},
    )
    assert second_login.status_code == 200
    db.refresh(legacy_user)
    assert legacy_user.hashed_password == upgraded_hash
