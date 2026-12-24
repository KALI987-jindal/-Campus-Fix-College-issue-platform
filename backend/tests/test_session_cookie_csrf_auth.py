"""
Phase 24 Regression Tests:
Secure HttpOnly Cookie Session Architecture, CSRF Protection, and Server-Side Session Invalidation.

Covers:
1. Successful login and registration issue HttpOnly session cookies + session-bound CSRF token
2. Cookie attributes (HttpOnly, SameSite, Max-Age/Expires, Path, Secure=True in production vs Secure=False in local HTTP demo)
3. CSRF enforcement on POST/PUT/PATCH/DELETE for cookie-authenticated requests (missing/invalid token & untrusted Origin rejected with 403)
4. Valid CSRF header + trusted Origin succeeds across endpoints
5. Server-side logout revokes session jti and clears cookies
6. Replaying a revoked/logged-out cookie is rejected with 401
7. Expired session cookies are rejected with 401
8. Unauthorized API access and role-based authorization continue to fail safely (401/403)
9. Demo quick-login flow works cleanly over local HTTP demo mode (Secure=False)
"""

from datetime import timedelta
import pytest

from app.main import app
from app.services.auth_service import create_access_token, decode_access_token


def test_login_sets_httponly_cookie_and_production_secure_attributes(client, monkeypatch, student_a):
    """In production mode (non-demo), login sets HttpOnly, Secure, SameSite=lax cookies."""
    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    monkeypatch.delenv("COOKIE_SECURE", raising=False)

    resp = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "password123"},
    )
    assert resp.status_code == 200

    set_cookies = resp.headers.get_list("set-cookie")
    session_cookie_headers = [h for h in set_cookies if h.startswith("campus_fix_session=")]
    csrf_cookie_headers = [h for h in set_cookies if h.startswith("campus_fix_csrf=")]

    assert len(session_cookie_headers) == 1
    assert len(csrf_cookie_headers) == 1

    sess_attr = session_cookie_headers[0].lower()
    assert "httponly" in sess_attr
    assert "secure" in sess_attr
    assert "samesite=lax" in sess_attr
    assert "path=/" in sess_attr
    assert "max-age=" in sess_attr

    csrf_attr = csrf_cookie_headers[0].lower()
    assert "httponly" not in csrf_attr
    assert "secure" in csrf_attr
    assert "samesite=lax" in csrf_attr


def test_demo_mode_sets_httponly_cookie_without_secure_flag_for_local_http(client, monkeypatch, student_a):
    """In local HTTP demo mode, Secure flag is disabled unless explicitly forced so HTTP demo works."""
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    monkeypatch.delenv("COOKIE_SECURE", raising=False)

    resp = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "password123"},
    )
    assert resp.status_code == 200

    session_header = next(
        h for h in resp.headers.get_list("set-cookie") if h.startswith("campus_fix_session=")
    ).lower()
    assert "httponly" in session_header
    assert "; secure" not in session_header

    # Cookie works over local HTTP requests for read endpoints
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == student_a.email


def test_cookie_authenticated_session_requires_csrf_and_trusted_origin_on_mutations(
    db, monkeypatch, student_a, department
):
    """Cookie-authenticated POST/PUT/PATCH/DELETE require valid X-CSRF-Token and trusted Origin."""
    from fastapi.testclient import TestClient
    from app.database import get_db

    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://portal.campus.edu")

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    try:
        # Use HTTPS base_url so TestClient persists & resends Secure=True cookies
        with TestClient(app, base_url="https://portal.campus.edu") as https_client:
            login = https_client.post(
                "/api/v1/auth/login",
                json={"email": student_a.email, "password": "password123"},
                headers={"Origin": "https://portal.campus.edu"},
            )
            assert login.status_code == 200
            csrf_token = login.cookies.get("campus_fix_csrf")
            assert csrf_token

            # GET /me and /issues work via HttpOnly cookie alone
            me = https_client.get("/api/v1/auth/me")
            assert me.status_code == 200
            assert me.json()["id"] == student_a.id

            issue_payload = {
                "title": "Cookie CSRF test issue",
                "description": "Testing CSRF protection",
                "scope": "DEPARTMENT_ONLY",
                "academic_department_id": department.id,
                "service_trade": "IT",
                "priority": "MEDIUM",
                "location_room_or_block": "Lab 1",
            }

            # Missing X-CSRF-Token -> 403
            no_csrf = https_client.post(
                "/api/v1/issues",
                json=issue_payload,
                headers={"Origin": "https://portal.campus.edu"},
            )
            assert no_csrf.status_code == 403

            # Wrong X-CSRF-Token -> 403
            bad_csrf = https_client.post(
                "/api/v1/issues",
                json=issue_payload,
                headers={"Origin": "https://portal.campus.edu", "X-CSRF-Token": "forged-token"},
            )
            assert bad_csrf.status_code == 403

            # Untrusted Origin (even with valid CSRF header) -> 403
            bad_origin = https_client.post(
                "/api/v1/issues",
                json=issue_payload,
                headers={"Origin": "https://evil.example.com", "X-CSRF-Token": csrf_token},
            )
            assert bad_origin.status_code == 403

            # Null Origin (sandboxed iframe) -> 403
            null_origin = https_client.post(
                "/api/v1/issues",
                json=issue_payload,
                headers={"Origin": "null", "X-CSRF-Token": csrf_token},
            )
            assert null_origin.status_code == 403

            # Valid Origin + Valid CSRF token -> 200
            valid_create = https_client.post(
                "/api/v1/issues",
                json=issue_payload,
                headers={"Origin": "https://portal.campus.edu", "X-CSRF-Token": csrf_token},
            )
            assert valid_create.status_code == 200
            created_id = valid_create.json()["id"]

            # Subsequent POST upvote without CSRF -> 403; with CSRF -> 200
            assert (
                https_client.post(
                    f"/api/v1/issues/{created_id}/upvote",
                    headers={"Origin": "https://portal.campus.edu"},
                ).status_code
                == 403
            )
            assert (
                https_client.post(
                    f"/api/v1/issues/{created_id}/upvote",
                    headers={"Origin": "https://portal.campus.edu", "X-CSRF-Token": csrf_token},
                ).status_code
                == 200
            )
    finally:
        app.dependency_overrides.clear()


def test_put_and_delete_also_protected_by_csrf(db, monkeypatch, admin_user, technician_user, department):
    """PUT and DELETE endpoints reject missing CSRF token on cookie-authenticated sessions."""
    from fastapi.testclient import TestClient
    from app.database import get_db

    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    monkeypatch.delenv("COOKIE_SECURE", raising=False)

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    try:
        with TestClient(app, base_url="http://127.0.0.1:8000") as demo_client:
            login = demo_client.post(
                "/api/v1/auth/login",
                json={"email": admin_user.email, "password": "password123"},
                headers={"Origin": "http://127.0.0.1:5500"},
            )
            assert login.status_code == 200
            csrf = login.cookies.get("campus_fix_csrf")

            # Create broadcast with valid CSRF
            bc = demo_client.post(
                "/api/v1/admin/broadcasts",
                json={"title": "Maintenance", "message": "Water shutoff", "scope": "CAMPUS_WIDE"},
                headers={"Origin": "http://127.0.0.1:5500", "X-CSRF-Token": csrf},
            )
            assert bc.status_code == 200
            bc_id = bc.json()["id"]

            # DELETE without CSRF -> 403
            del_no_csrf = demo_client.delete(
                f"/api/v1/admin/broadcasts/{bc_id}",
                headers={"Origin": "http://127.0.0.1:5500"},
            )
            assert del_no_csrf.status_code == 403

            # DELETE with CSRF -> 200
            del_ok = demo_client.delete(
                f"/api/v1/admin/broadcasts/{bc_id}",
                headers={"Origin": "http://127.0.0.1:5500", "X-CSRF-Token": csrf},
            )
            assert del_ok.status_code == 200

            # PUT suggestion status without CSRF -> 403
            sug = demo_client.post(
                "/api/v1/suggestions",
                json={"title": "Solar lights", "description": "Add solar lamps", "category": "INFRASTRUCTURE"},
                headers={"Origin": "http://127.0.0.1:5500", "X-CSRF-Token": csrf},
            )
            assert sug.status_code == 200
            sug_id = sug.json()["id"]

            put_no_csrf = demo_client.put(
                f"/api/v1/suggestions/{sug_id}/status",
                json={"status": "ACCEPTED", "admin_response": "Approved"},
                headers={"Origin": "http://127.0.0.1:5500"},
            )
            assert put_no_csrf.status_code == 403

            put_ok = demo_client.put(
                f"/api/v1/suggestions/{sug_id}/status",
                json={"status": "ACCEPTED", "admin_response": "Approved"},
                headers={"Origin": "http://127.0.0.1:5500", "X-CSRF-Token": csrf},
            )
            assert put_ok.status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_logout_invalidates_session_jti_and_blocks_cookie_replay(db, monkeypatch, student_a):
    """Logout invalidates the session server-side so replaying the stolen cookie fails with 401."""
    from fastapi.testclient import TestClient
    from app.database import get_db

    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    try:
        with TestClient(app, base_url="http://127.0.0.1:8000") as c:
            login = c.post(
                "/api/v1/auth/login",
                json={"email": student_a.email, "password": "password123"},
                headers={"Origin": "http://127.0.0.1:5500"},
            )
            assert login.status_code == 200
            raw_session_cookie = login.cookies.get("campus_fix_session")
            csrf = login.cookies.get("campus_fix_csrf")
            assert raw_session_cookie
            payload = decode_access_token(raw_session_cookie)
            assert payload and payload.get("jti")

            # Logout without CSRF on cookie session -> 403
            bad_logout = c.post(
                "/api/v1/auth/logout",
                headers={"Origin": "http://127.0.0.1:5500"},
            )
            assert bad_logout.status_code == 403

            # Logout with valid CSRF -> 200 and clears cookies
            ok_logout = c.post(
                "/api/v1/auth/logout",
                headers={"Origin": "http://127.0.0.1:5500", "X-CSRF-Token": csrf},
            )
            assert ok_logout.status_code == 200
            assert c.get("/api/v1/auth/me").status_code == 401

        # Separate client replaying the captured pre-logout session cookie must get 401
        with TestClient(app, base_url="http://127.0.0.1:8000") as replay_client:
            replay_client.cookies.set("campus_fix_session", raw_session_cookie)
            replay_me = replay_client.get("/api/v1/auth/me")
            assert replay_me.status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_expired_session_cookie_and_role_guards_enforced(client, monkeypatch, student_a):
    """Expired session cookies return 401 and student cookies still fail privileged routes (403)."""
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")

    expired = create_access_token(
        {"sub": str(student_a.id), "role": student_a.role},
        expires_delta=timedelta(minutes=-5),
    )
    client.cookies.set("campus_fix_session", expired)
    assert client.get("/api/v1/auth/me").status_code == 401
    client.cookies.clear()

    # Valid demo cookie login as student
    login = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "password123"},
    )
    assert login.status_code == 200
    assert client.get("/api/v1/admin/dashboard").status_code == 403
    assert client.get("/api/v1/staff/my-tasks").status_code == 403


def test_cors_preflight_permits_csrf_header_for_allowed_origin(client, monkeypatch):
    """Browser CORS preflight must allow X-CSRF-Token and credentials for allowed origins."""
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://portal.campus.edu")
    preflight = client.options(
        "/api/v1/issues",
        headers={
            "Origin": "https://portal.campus.edu",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type, X-CSRF-Token",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "https://portal.campus.edu"
    assert preflight.headers.get("access-control-allow-credentials") == "true"
    assert "x-csrf-token" in (preflight.headers.get("access-control-allow-headers") or "").lower()
