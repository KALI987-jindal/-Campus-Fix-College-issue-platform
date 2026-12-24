"""
Unit & Integration Tests for CampusFix Authentication Routes.

Covers:
- POST /api/v1/auth/login (valid credentials, email normalization, 401 responses)
- GET /api/v1/auth/me (authenticated profile fields, missing/malformed/expired/deleted-user tokens)
"""

from datetime import timedelta
import pytest

from app.services.auth_service import create_access_token
from tests.conftest import _auth_header


def test_login_success_sets_session_cookie_and_returns_metadata_without_jwt(client, student_a, department):
    """Browser login returns HTTP 200 with session cookie + department metadata without raw JWT exposure."""
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "stud_a@campus.edu", "password": "password123"},
    )
    assert resp.status_code == 200

    data = resp.json()
    assert "access_token" not in data
    assert "token_type" not in data
    assert data["authenticated"] is True
    assert isinstance(data["csrf_token"], str) and len(data["csrf_token"]) > 0
    assert "campus_fix_session" in resp.cookies
    assert data["user_id"] == student_a.id
    assert data["full_name"] == "Student A"
    assert data["email"] == "stud_a@campus.edu"
    assert data["role"] == "STUDENT"
    assert data["academic_department_id"] == department.id
    assert data["academic_department_name"] == department.name
    assert data["trade_specialty"] is None


def test_login_email_normalization_case_and_whitespace(client, technician_user):
    """Login trims leading/trailing whitespace and lowercases email before lookup."""
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "  TECH@CAMPUS.EDU ", "password": "password123"},
    )
    assert resp.status_code == 200

    data = resp.json()
    assert data["user_id"] == technician_user.id
    assert data["email"] == "tech@campus.edu"
    assert data["role"] == "TECHNICIAN"
    assert data["trade_specialty"] == "PLUMBING"


def test_login_wrong_password_returns_401(client, student_a):
    """Incorrect password returns HTTP 401 with Bearer challenge header."""
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "stud_a@campus.edu", "password": "wrongpassword"},
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Incorrect email or password"
    assert resp.headers.get("www-authenticate") == "Bearer"


def test_login_nonexistent_email_returns_401(client):
    """Non-existent email returns the same HTTP 401 response as wrong password."""
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@campus.edu", "password": "password123"},
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Incorrect email or password"
    assert resp.headers.get("www-authenticate") == "Bearer"


def test_me_authenticated_returns_profile_without_hashed_password(client, student_a, department):
    """Authenticated GET /me returns UserOut profile without exposing hashed_password."""
    resp = client.get("/api/v1/auth/me", headers=_auth_header(student_a))
    assert resp.status_code == 200

    data = resp.json()
    assert data["id"] == student_a.id
    assert data["email"] == "stud_a@campus.edu"
    assert data["full_name"] == "Student A"
    assert data["role"] == "STUDENT"
    assert data["academic_department_id"] == department.id
    assert data["created_at"]
    assert "hashed_password" not in data


@pytest.mark.parametrize("token_case", ["missing", "malformed", "expired", "deleted_user"])
def test_me_invalid_or_missing_tokens_return_401(client, db, student_a, token_case):
    """Missing, malformed, expired, and deleted-user tokens must return HTTP 401."""
    if token_case == "missing":
        headers = {}
    elif token_case == "malformed":
        headers = {"Authorization": "Bearer not.a.jwt"}
    elif token_case == "expired":
        expired_token = create_access_token(
            {"sub": str(student_a.id), "role": student_a.role},
            expires_delta=timedelta(minutes=-5),
        )
        headers = {"Authorization": f"Bearer {expired_token}"}
    else:
        headers = _auth_header(student_a)
        db.delete(student_a)
        db.commit()

    resp = client.get("/api/v1/auth/me", headers=headers)
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Could not validate credentials or session expired"
    assert resp.headers.get("www-authenticate") == "Bearer"
