"""
Phase 71B Regression Tests:
- Local-only demo login endpoint (POST /api/v1/auth/demo-login)
- Strict fixed 6-role allowlist (no arbitrary email, user_id, role, or extra fields)
- Fail-closed behavior when CAMPUS_FIX_DEMO=0 or ENVIRONMENT=production
- Non-loopback client peer, Host, Origin, Referer, and proxy header rejection
- Normal cookie/CSRF auth, logout, and session verification preserved
- DEPLOYMENT.md Alembic revision accuracy & docker-compose.yml secure defaults
"""

from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest

from app.database import get_db
from app.main import app
from app.models.department import Department
from app.models.user import User
from app.services.auth_service import hash_password

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEMO_FIXTURE_USERS = [
    ("student", "STUDENT", "student.engg@college.edu"),
    ("teacher", "TEACHER", "teacher.engg@college.edu"),
    ("hod", "HOD", "hod.engg@college.edu"),
    ("supervisor", "SUPERVISOR", "supervisor.civil@college.edu"),
    ("technician", "TECHNICIAN", "plumber.suresh@college.edu"),
    ("admin", "ADMIN", "dean.admin@college.edu"),
]


def _make_client(db, *, base_url: str = "http://127.0.0.1:8000", client_ip: str = "127.0.0.1"):
    def _override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app, base_url=base_url, client=(client_ip, 51234))


def _seed_demo_users(db):
    dept = Department(name="Engineering", code="ENG", building_name="Block A")
    db.add(dept)
    db.commit()
    db.refresh(dept)

    pw_hash = hash_password("LocalFixture#2026!")
    created = {}
    for role_key, role_name, email in DEMO_FIXTURE_USERS:
        user = User(
            full_name=f"Demo {role_name.title()}",
            email=email,
            hashed_password=pw_hash,
            role=role_name,
            academic_department_id=dept.id,
            trade_specialty="PLUMBING" if role_name == "TECHNICIAN" else None,
        )
        db.add(user)
        created[role_key] = user
    db.commit()
    for user in created.values():
        db.refresh(user)
    return created


@pytest.mark.parametrize("role_key,expected_role,expected_email", DEMO_FIXTURE_USERS)
def test_demo_login_allows_all_six_fixed_roles_with_cookies_csrf_and_logout(
    db, monkeypatch, role_key, expected_role, expected_email
):
    """Each of the 6 fixed roles succeeds in local demo mode using HttpOnly cookies + CSRF + logout."""
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    _seed_demo_users(db)

    try:
        with _make_client(db) as c:
            resp = c.post(
                "/api/v1/auth/demo-login",
                json={"role_key": role_key},
                headers={"Origin": "http://127.0.0.1:8000"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["authenticated"] is True
            assert body["role"] == expected_role
            assert body["email"] == expected_email
            assert "access_token" not in body
            assert body.get("csrf_token")

            set_cookies = resp.headers.get_list("set-cookie")
            joined = " | ".join(set_cookies).lower()
            assert "campus_fix_session=" in joined
            assert "httponly" in joined
            assert "campus_fix_csrf=" in joined

            # Session verification (/auth/me) works via cookie
            me = c.get("/api/v1/auth/me")
            assert me.status_code == 200
            assert me.json()["email"] == expected_email

            # CSRF enforcement stays active for cookie-authenticated mutations
            blocked = c.patch("/api/v1/auth/me", json={"designation": "No CSRF"})
            assert blocked.status_code == 403

            allowed = c.patch(
                "/api/v1/auth/me",
                json={"designation": "Demo Verified"},
                headers={"X-CSRF-Token": body["csrf_token"]},
            )
            assert allowed.status_code == 200
            assert allowed.json()["designation"] == "Demo Verified"

            # Logout revokes session persistently
            logout_resp = c.post(
                "/api/v1/auth/logout",
                headers={"X-CSRF-Token": body["csrf_token"]},
            )
            assert logout_resp.status_code == 200
            assert c.get("/api/v1/auth/me").status_code == 401
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "payload,expected_status",
    [
        ({"role_key": "superadmin"}, 400),
        ({"role_key": "root"}, 400),
        ({"role_key": "student.engg@college.edu"}, 400),
        ({"role_key": ""}, 422),
        ({"email": "dean.admin@college.edu"}, 422),
        ({"role_key": "student", "email": "dean.admin@college.edu"}, 422),
        ({"role_key": "student", "user_id": 6}, 422),
        ({"role_key": "student", "role": "ADMIN"}, 422),
    ],
)
def test_demo_login_rejects_invalid_and_arbitrary_fields(db, monkeypatch, payload, expected_status):
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    monkeypatch.setenv("ENVIRONMENT", "development")
    _seed_demo_users(db)

    try:
        with _make_client(db) as c:
            resp = c.post("/api/v1/auth/demo-login", json=payload)
            assert resp.status_code == expected_status, resp.text
    finally:
        app.dependency_overrides.clear()


def test_demo_login_disabled_when_demo_flag_off_or_production_env(db, monkeypatch):
    _seed_demo_users(db)

    try:
        with _make_client(db) as c:
            monkeypatch.setenv("CAMPUS_FIX_DEMO", "0")
            monkeypatch.setenv("ENVIRONMENT", "development")
            assert c.post("/api/v1/auth/demo-login", json={"role_key": "student"}).status_code == 403

            monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
            assert c.post("/api/v1/auth/demo-login", json={"role_key": "student"}).status_code == 403

            # Even if CAMPUS_FIX_DEMO=1 is accidentally set with ENVIRONMENT=production, fail closed
            monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
            monkeypatch.setenv("ENVIRONMENT", "production")
            assert c.post("/api/v1/auth/demo-login", json={"role_key": "admin"}).status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_demo_login_rejects_non_loopback_peers_hosts_origins_and_proxy_headers(db, monkeypatch):
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    _seed_demo_users(db)

    try:
        # Non-loopback direct peer IP
        with _make_client(db, client_ip="203.0.113.10") as c_remote:
            assert c_remote.post("/api/v1/auth/demo-login", json={"role_key": "student"}).status_code == 403

        # Non-loopback Host header
        with _make_client(db, base_url="http://portal.campus.edu") as c_host:
            assert c_host.post("/api/v1/auth/demo-login", json={"role_key": "student"}).status_code == 403

        # Non-loopback Origin / proxy headers from loopback peer
        with _make_client(db) as c_local:
            assert (
                c_local.post(
                    "/api/v1/auth/demo-login",
                    json={"role_key": "student"},
                    headers={"Origin": "https://attacker.example"},
                ).status_code
                == 403
            )
            assert (
                c_local.post(
                    "/api/v1/auth/demo-login",
                    json={"role_key": "student"},
                    headers={"X-Forwarded-For": "203.0.113.42"},
                ).status_code
                == 403
            )
            assert (
                c_local.post(
                    "/api/v1/auth/demo-login",
                    json={"role_key": "student"},
                    headers={"Forwarded": "for=203.0.113.42"},
                ).status_code
                == 403
            )
            assert (
                c_local.post(
                    "/api/v1/auth/demo-login",
                    json={"role_key": "student"},
                    headers={"X-Forwarded-Host": "portal.campus.edu"},
                ).status_code
                == 403
            )
    finally:
        app.dependency_overrides.clear()


def test_demo_login_does_not_create_missing_demo_users_and_preserves_normal_login(db, monkeypatch):
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    monkeypatch.setenv("ENVIRONMENT", "development")

    try:
        with _make_client(db) as c:
            # Empty DB: demo-login returns 404 and does not seed/create accounts
            resp = c.post("/api/v1/auth/demo-login", json={"role_key": "student"})
            assert resp.status_code == 404
            assert db.query(User).count() == 0

            # Normal credential login still works unchanged
            _seed_demo_users(db)
            bad = c.post(
                "/api/v1/auth/login",
                json={"email": "student.engg@college.edu", "password": "WrongPassword123!"},
            )
            assert bad.status_code == 401
            ok = c.post(
                "/api/v1/auth/login",
                json={"email": "student.engg@college.edu", "password": "LocalFixture#2026!"},
            )
            assert ok.status_code == 200
            assert ok.json()["role"] == "STUDENT"
            assert "access_token" not in ok.json()
    finally:
        app.dependency_overrides.clear()


def test_deployment_md_uses_valid_alembic_revisions_and_documents_postgres_unverified():
    deploy_doc = (REPO_ROOT / "DEPLOYMENT.md").read_text(encoding="utf-8")
    versions_dir = REPO_ROOT / "backend" / "alembic" / "versions"
    actual_revisions = set()
    for py_file in versions_dir.glob("*.py"):
        match = re.search(r'^revision(?:\s*:\s*str)?\s*=\s*"([^"]+)"', py_file.read_text(encoding="utf-8"), re.M)
        if match:
            actual_revisions.add(match.group(1))

    assert "0005_notifications" in actual_revisions
    cited_revisions = set(re.findall(r"\b000\d_[a-z0-9_]+\b", deploy_doc))
    assert cited_revisions, "Expected DEPLOYMENT.md to cite Alembic revisions"
    assert cited_revisions.issubset(actual_revisions), f"Invalid revisions in DEPLOYMENT.md: {cited_revisions - actual_revisions}"
    assert "campus_fix_pre_0004.backup.db" not in deploy_doc
    assert "campus_fix_pre_0005.backup.db" in deploy_doc
    assert "PostgreSQL 16" in deploy_doc
    assert "pending verification" in deploy_doc.lower()


def test_docker_compose_uses_secure_cookie_default_and_documents_local_http_override():
    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "COOKIE_SECURE: ${COOKIE_SECURE:-1}" in compose
    assert "COOKIE_SECURE=0" in compose
    assert "ENVIRONMENT: production" in compose
    assert "CAMPUS_FIX_DEMO: \"0\"" in compose
    assert "AUTO_CREATE_DB_SCHEMA: \"false\"" in compose
    assert "SLA_MONITOR_ENABLED: \"false\"" in compose
    assert "SLA_WORKER_ENABLED: \"true\"" in compose
    assert "127.0.0.1:8000" in compose
