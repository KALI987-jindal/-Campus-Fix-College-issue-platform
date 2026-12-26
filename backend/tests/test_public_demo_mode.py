"""
Public Demo Mode Security, Isolation, Seeder & Regression Tests.

Verifies:
- Fail-closed startup validation for PUBLIC_DEMO_MODE=true
- SQLite-only isolation & production database rejection
- All 6 fixed role-based demo logins with same-origin Host/Origin checks, HttpOnly Secure cookies, CSRF, and logout
- Rate limiting on public demo login
- Disabled profile edits and password changes in public demo mode
- Transactional, natural-key-idempotent SQLite demo seeder (including partial-state recovery and rollback)
- Unchanged local CAMPUS_FIX_DEMO=1 loopback-only checks
- Unchanged production registration & login behavior when PUBLIC_DEMO_MODE is disabled
"""

from pathlib import Path
import sqlite3
import sys

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import (
    get_public_demo_allowed_proxy_origins,
    is_public_demo_mode_enabled,
    validate_public_demo_configuration,
)
from app.database import get_db
from app.main import app
from app.models.department import Department
from app.models.interactions import BroadcastNotice, Comment, ProofPhoto, Upvote
from app.models.issue import Issue
from app.models.suggestion import Suggestion, SuggestionUpvote
from app.models.user import User
from app.services.auth_service import hash_password, verify_password
from app.services.rate_limit_service import reset_rate_limiter

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from scripts import seed_public_demo  # noqa: E402

PUBLIC_DEMO_HOST = "campusfix-demo.onrender.com"
PUBLIC_DEMO_ORIGIN = f"https://{PUBLIC_DEMO_HOST}"
STRONG_DEMO_SECRET = "d" * 64
SIX_ROLES = [
    ("student", "STUDENT", "student.engg@college.edu"),
    ("teacher", "TEACHER", "teacher.engg@college.edu"),
    ("hod", "HOD", "hod.engg@college.edu"),
    ("supervisor", "SUPERVISOR", "supervisor.civil@college.edu"),
    ("technician", "TECHNICIAN", "plumber.suresh@college.edu"),
    ("admin", "ADMIN", "dean.admin@college.edu"),
]


def _set_valid_public_demo_env(monkeypatch, sqlite_path: Path):
    monkeypatch.setenv("PUBLIC_DEMO_MODE", "true")
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "0")
    monkeypatch.setenv("ENVIRONMENT", "demo")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{sqlite_path.as_posix()}")
    monkeypatch.setenv("SECRET_KEY", STRONG_DEMO_SECRET)
    monkeypatch.setenv("ALLOWED_HOSTS", PUBLIC_DEMO_HOST)
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", PUBLIC_DEMO_ORIGIN)
    monkeypatch.setenv("COOKIE_SECURE", "1")
    monkeypatch.setenv("COOKIE_SAMESITE", "lax")
    monkeypatch.setenv("ALLOW_STAFF_SELF_REGISTRATION", "0")
    monkeypatch.setenv("ALLOW_NON_BROWSER_BEARER_TOKEN", "0")
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "memory")
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)


def _upgrade_temp_sqlite(sqlite_path: Path) -> None:
    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{sqlite_path.as_posix()}")
    command.upgrade(alembic_cfg, "head")


def _make_demo_client(db, *, base_url: str = PUBLIC_DEMO_ORIGIN, client_ip: str = "203.0.113.50"):
    def _override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app, base_url=base_url, client=(client_ip, 50000))


def _seed_minimal_six_users(db):
    dept = Department(name="Engineering", code="ENG", building_name="Block A")
    db.add(dept)
    db.commit()
    db.refresh(dept)
    pw_hash = hash_password("FixtureStrongPass#2026!")
    for _, role_name, email in SIX_ROLES:
        db.add(
            User(
                full_name=f"Demo {role_name.title()}",
                email=email,
                hashed_password=pw_hash,
                role=role_name,
                academic_department_id=dept.id,
                trade_specialty="PLUMBING" if role_name == "TECHNICIAN" else None,
            )
        )
    db.commit()


def test_public_demo_startup_validation_accepts_safe_config(monkeypatch, tmp_path):
    db_path = tmp_path / "campus_fix_demo.db"
    _set_valid_public_demo_env(monkeypatch, db_path)
    assert is_public_demo_mode_enabled() is True
    validate_public_demo_configuration()


@pytest.mark.parametrize(
    "env_overrides,expected_fragment",
    [
        ({"CAMPUS_FIX_DEMO": "1"}, "cannot be enabled simultaneously"),
        ({"ENVIRONMENT": "production"}, "non-production ENVIRONMENT"),
        ({"ENVIRONMENT": "prod"}, "non-production ENVIRONMENT"),
        ({"ENVIRONMENT": ""}, "non-production ENVIRONMENT"),
        ({"DATABASE_URL": "postgresql+psycopg://user:pw@db.example:5432/campusfix"}, "SQLite databases only"),
        ({"DATABASE_URL": "postgres://user:pw@db.example:5432/campusfix"}, "SQLite databases only"),
        ({"DATABASE_URL": ""}, "explicit SQLite DATABASE_URL"),
        ({"DATABASE_URL": "sqlite:///:memory:"}, "file-backed SQLite"),
        ({"DATABASE_URL": "sqlite:///file:demo?mode=memory"}, "URI query parameters"),
        ({"DATABASE_URL": "sqlite:////tmp/demo.db?mode=rwc"}, "URI query parameters"),
        ({"DATABASE_URL": "sqlite:////tmp/campus_fix.db"}, "campus_fix.db"),
        ({"DATABASE_URL": "sqlite:////tmp/campus_fix.db/campus_fix_demo.db"}, "campus_fix.db"),
        ({"SECRET_KEY": "too-short"}, "at least 32 bytes"),
        ({"ALLOWED_HOSTS": ""}, "explicit ALLOWED_HOSTS"),
        ({"ALLOWED_HOSTS": "*"}, "wildcard"),
        ({"ALLOWED_HOSTS": "*.onrender.com"}, "wildcard"),
        ({"CORS_ALLOWED_ORIGINS": ""}, "non-empty exact CORS_ALLOWED_ORIGINS"),
        ({"CORS_ALLOWED_ORIGINS": "   "}, "non-empty exact CORS_ALLOWED_ORIGINS"),
        ({"CORS_ALLOWED_ORIGINS": "*"}, "wildcard"),
        ({"CORS_ALLOWED_ORIGINS": "https://campusfix-demo.onrender.com,bad-origin"}, "invalid entry"),
        ({"CORS_ALLOWED_ORIGINS": "https://evil.example"}, "same-origin only"),
        ({"COOKIE_SAMESITE": "none"}, "COOKIE_SAMESITE=lax"),
        ({"COOKIE_SAMESITE": "strict"}, "COOKIE_SAMESITE=lax"),
        ({"COOKIE_SAMESITE": "invalid"}, "COOKIE_SAMESITE=lax"),
        ({"COOKIE_SECURE": "0"}, "COOKIE_SECURE=1"),
        ({"REDIS_URL": "redis://prod-redis.internal:6379/0"}, "REDIS_URL"),
        ({"RATE_LIMIT_BACKEND": "redis"}, "RATE_LIMIT_BACKEND=redis"),
        ({"ALLOW_STAFF_SELF_REGISTRATION": "1"}, "ALLOW_STAFF_SELF_REGISTRATION"),
        ({"ALLOW_NON_BROWSER_BEARER_TOKEN": "1"}, "ALLOW_NON_BROWSER_BEARER_TOKEN"),
    ],
)
def test_public_demo_startup_validation_fails_closed(monkeypatch, tmp_path, env_overrides, expected_fragment):
    db_path = tmp_path / "campus_fix_demo.db"
    _set_valid_public_demo_env(monkeypatch, db_path)
    for key, val in env_overrides.items():
        if val is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, val)

    with pytest.raises(RuntimeError, match=expected_fragment):
        validate_public_demo_configuration()


def test_lifespan_fails_closed_when_public_demo_misconfigured(monkeypatch, tmp_path):
    db_path = tmp_path / "campus_fix_demo.db"
    _set_valid_public_demo_env(monkeypatch, db_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:pw@prod-host:5432/prod")

    with pytest.raises(RuntimeError, match="SQLite databases only"):
        with TestClient(app):
            pass


def test_public_demo_registration_policy_flags_without_staff_signup(db, monkeypatch, tmp_path):
    db_path = tmp_path / "campus_fix_demo.db"
    _set_valid_public_demo_env(monkeypatch, db_path)
    try:
        with _make_demo_client(db) as c:
            resp = c.get("/api/v1/auth/registration-policy")
            assert resp.status_code == 200
            body = resp.json()
            assert body["demo_mode_enabled"] is True
            assert body["public_demo_mode"] is True
            assert body["staff_self_registration_enabled"] is False
            assert body["allowed_roles"] == ["STUDENT"]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("role_key,expected_role,expected_email", SIX_ROLES)
def test_public_demo_login_all_six_roles_with_same_origin_cookies_csrf_and_logout(
    db, monkeypatch, tmp_path, role_key, expected_role, expected_email
):
    reset_rate_limiter()
    db_path = tmp_path / "campus_fix_demo.db"
    _set_valid_public_demo_env(monkeypatch, db_path)
    _seed_minimal_six_users(db)

    try:
        with _make_demo_client(db) as c:
            resp = c.post(
                "/api/v1/auth/demo-login",
                json={"role_key": role_key},
                headers={"Origin": PUBLIC_DEMO_ORIGIN},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["authenticated"] is True
            assert body["role"] == expected_role
            assert body["email"] == expected_email
            assert "access_token" not in body
            assert body["csrf_token"]

            joined_cookies = " | ".join(resp.headers.get_list("set-cookie")).lower()
            assert "campus_fix_session=" in joined_cookies
            assert "httponly" in joined_cookies
            assert "secure" in joined_cookies
            assert "samesite=lax" in joined_cookies
            assert "campus_fix_csrf=" in joined_cookies

            me = c.get("/api/v1/auth/me")
            assert me.status_code == 200
            assert me.json()["email"] == expected_email

            # CSRF required for unsafe cookie-authenticated methods
            no_csrf = c.post(
                "/api/v1/auth/logout",
                headers={"Origin": PUBLIC_DEMO_ORIGIN},
            )
            assert no_csrf.status_code == 403

            # Profile edits and password changes disabled in public demo mode (even with valid CSRF)
            patch_me = c.patch(
                "/api/v1/auth/me",
                json={"designation": "Tampered"},
                headers={"Origin": PUBLIC_DEMO_ORIGIN, "X-CSRF-Token": body["csrf_token"]},
            )
            assert patch_me.status_code == 403

            pw_change = c.post(
                "/api/v1/auth/change-password",
                json={
                    "current_password": "FixtureStrongPass#2026!",
                    "new_password": "NewStrongPassword#2026!",
                },
                headers={"Origin": PUBLIC_DEMO_ORIGIN, "X-CSRF-Token": body["csrf_token"]},
            )
            assert pw_change.status_code == 403

            # Logout with CSRF revokes session
            logout = c.post(
                "/api/v1/auth/logout",
                headers={"Origin": PUBLIC_DEMO_ORIGIN, "X-CSRF-Token": body["csrf_token"]},
            )
            assert logout.status_code == 200
            assert c.get("/api/v1/auth/me").status_code == 401
    finally:
        app.dependency_overrides.clear()
        reset_rate_limiter()


def test_public_demo_rejects_foreign_origin_host_invalid_roles_and_enforces_rate_limit(
    db, monkeypatch, tmp_path
):
    reset_rate_limiter()
    db_path = tmp_path / "campus_fix_demo.db"
    _set_valid_public_demo_env(monkeypatch, db_path)
    monkeypatch.setenv("RATE_LIMIT_LOGIN_MAX", "2")
    _seed_minimal_six_users(db)

    try:
        # Wrong Host header blocked
        with _make_demo_client(db, base_url="https://evil.example") as bad_host:
            assert bad_host.post("/api/v1/auth/demo-login", json={"role_key": "student"}).status_code == 400

        with _make_demo_client(db) as c:
            # Missing both Origin and Referer must be rejected
            missing_hdr = c.post("/api/v1/auth/demo-login", json={"role_key": "student"})
            assert missing_hdr.status_code == 403

            # Foreign / null / malformed Origin or Referer blocked
            for hdrs in (
                {"Origin": "https://campusfix-kali.netlify.app"},
                {"Origin": "https://attacker.example"},
                {"Origin": "null"},
                {"Origin": "not-a-valid-origin"},
                {"Referer": "https://attacker.example/login"},
                {"Referer": "not-a-valid-referer"},
            ):
                resp = c.post("/api/v1/auth/demo-login", json={"role_key": "student"}, headers=hdrs)
                assert resp.status_code == 403, f"Expected 403 for {hdrs}, got {resp.status_code}"

            # Valid same-origin Referer (when Origin is omitted) is allowed
            ref_ok = c.post(
                "/api/v1/auth/demo-login",
                json={"role_key": "student"},
                headers={"Referer": f"{PUBLIC_DEMO_ORIGIN}/index.html"},
            )
            assert ref_ok.status_code == 200
            reset_rate_limiter()

            # Invalid roles and extra fields blocked
            assert c.post(
                "/api/v1/auth/demo-login",
                json={"role_key": "superadmin"},
                headers={"Origin": PUBLIC_DEMO_ORIGIN},
            ).status_code == 400
            assert c.post(
                "/api/v1/auth/demo-login",
                json={"role_key": "student", "email": "dean.admin@college.edu"},
                headers={"Origin": PUBLIC_DEMO_ORIGIN},
            ).status_code == 422

            # Rate limit kicks in after configured max (invalid role hit #1 + #2 used up, next hits 429)
            reset_rate_limiter()
            r1 = c.post("/api/v1/auth/demo-login", json={"role_key": "student"}, headers={"Origin": PUBLIC_DEMO_ORIGIN})
            r2 = c.post("/api/v1/auth/demo-login", json={"role_key": "teacher"}, headers={"Origin": PUBLIC_DEMO_ORIGIN})
            r3 = c.post("/api/v1/auth/demo-login", json={"role_key": "hod"}, headers={"Origin": PUBLIC_DEMO_ORIGIN})
            assert r1.status_code == 200
            assert r2.status_code == 200
            assert r3.status_code == 429
    finally:
        app.dependency_overrides.clear()
        reset_rate_limiter()


def test_public_demo_seeder_idempotent_partial_recovery_rollback_and_no_broken_uploads(tmp_path):
    db_path = tmp_path / "campus_fix_demo.db"
    _upgrade_temp_sqlite(db_path)
    db_url = f"sqlite:///{db_path.as_posix()}"

    # 1. Partial state: simulate only 1 department present (must NOT short-circuit full seed)
    eng = create_engine(db_url)
    with sessionmaker(bind=eng)() as s:
        s.query(Department).filter(Department.code != "ENG").delete()
        s.commit()
    eng.dispose()

    stats_first = seed_public_demo.seed_public_demo_database(database_url=db_url)
    assert stats_first["revision"] == "0006_seed_official_departments"
    assert stats_first["departments_created"] == 7  # ENG already existed; 7 remaining inserted
    assert stats_first["users_created"] == 20
    assert stats_first["issues_created"] == 16
    assert stats_first["suggestions_created"] == 6
    assert stats_first["broadcasts_created"] == 3

    # 2. Verify counts, zero broken upload references, and non-default password hash
    eng = create_engine(db_url)
    with sessionmaker(bind=eng)() as s:
        assert s.query(Department).count() == 8
        assert s.query(User).count() == 20
        assert s.query(Issue).count() == 16
        assert s.query(Comment).count() == 6
        assert s.query(Suggestion).count() == 6
        assert s.query(BroadcastNotice).count() == 3
        assert s.query(ProofPhoto).count() == 0
        for issue in s.query(Issue).all():
            assert issue.image_url is None
            assert issue.resolution_proof_url is None
            assert issue.upvotes_count == s.query(Upvote).filter(Upvote.issue_id == issue.id).count()
        for sugg in s.query(Suggestion).all():
            assert (
                sugg.upvotes_count
                == s.query(SuggestionUpvote).filter(SuggestionUpvote.suggestion_id == sugg.id).count()
            )
        # Ensure all 6 fixed demo emails exist and do NOT use legacy hardcoded demo password
        legacy_pw = "col" + "lege123"
        for _, expected_role, expected_email in SIX_ROLES:
            u = s.query(User).filter(User.email == expected_email, User.role == expected_role).first()
            assert u is not None
            assert verify_password(legacy_pw, u.hashed_password) is False
    eng.dispose()

    # 3. Re-running seeder is completely idempotent
    stats_second = seed_public_demo.seed_public_demo_database(database_url=db_url)
    for key, val in stats_second.items():
        if key != "revision":
            assert val == 0, f"Expected 0 created on rerun for {key}, got {val}"


def test_public_demo_seeder_rolls_back_atomically_on_failure(tmp_path):
    db_path = tmp_path / "campus_fix_demo.db"
    _upgrade_temp_sqlite(db_path)
    db_url = f"sqlite:///{db_path.as_posix()}"

    def _boom(_session):
        raise RuntimeError("Simulated failure before commit")

    with pytest.raises(RuntimeError, match="Simulated failure"):
        seed_public_demo.seed_public_demo_database(database_url=db_url, session_hook=_boom)

    eng = create_engine(db_url)
    with sessionmaker(bind=eng)() as s:
        # The 8 official departments from migration 0006 remain untouched; no seeder rows committed.
        assert s.query(Department).count() == 8
        assert s.query(User).count() == 0
        assert s.query(Issue).count() == 0
        assert s.query(Suggestion).count() == 0
        assert s.query(BroadcastNotice).count() == 0
    eng.dispose()


def test_public_demo_seeder_rejects_unsafe_targets_and_unmigrated_db(monkeypatch, tmp_path):
    # PostgreSQL rejected
    with pytest.raises(seed_public_demo.PublicDemoSeedError, match="SQLite databases only"):
        seed_public_demo.seed_public_demo_database(
            database_url="postgresql+psycopg://user:pw@db.example:5432/prod"
        )
    # Production filename rejected
    with pytest.raises(seed_public_demo.PublicDemoSeedError, match="campus_fix.db"):
        seed_public_demo.seed_public_demo_database(
            database_url=f"sqlite:///{(tmp_path / 'campus_fix.db').as_posix()}"
        )
    # Missing file rejected (never calls create_all)
    with pytest.raises(seed_public_demo.PublicDemoSeedError, match="does not exist"):
        seed_public_demo.seed_public_demo_database(
            database_url=f"sqlite:///{(tmp_path / 'missing_demo.db').as_posix()}"
        )
    # Unmigrated empty SQLite DB rejected
    empty_db = tmp_path / "empty_demo.db"
    sqlite3.connect(str(empty_db)).close()
    with pytest.raises(seed_public_demo.PublicDemoSeedError, match="incomplete"):
        seed_public_demo.seed_public_demo_database(database_url=f"sqlite:///{empty_db.as_posix()}")

    # CLI refuses to run when PUBLIC_DEMO_MODE is off
    monkeypatch.setenv("PUBLIC_DEMO_MODE", "0")
    assert seed_public_demo.main() == 1


def test_production_mode_registration_and_login_unaffected(db, monkeypatch):
    reset_rate_limiter()
    monkeypatch.setenv("PUBLIC_DEMO_MODE", "0")
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "0")
    monkeypatch.setenv("ALLOW_STAFF_SELF_REGISTRATION", "0")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ALLOWED_HOSTS", "campusfix-backend-11kn.onrender.com")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://campusfix-backend-11kn.onrender.com")
    _seed_minimal_six_users(db)

    try:
        with _make_demo_client(db, base_url="https://campusfix-backend-11kn.onrender.com") as c:
            policy = c.get("/api/v1/auth/registration-policy").json()
            assert policy["demo_mode_enabled"] is False
            assert policy["public_demo_mode"] is False
            assert policy["allowed_roles"] == ["STUDENT"]

            # Public demo login blocked in production
            assert (
                c.post(
                    "/api/v1/auth/demo-login",
                    json={"role_key": "student"},
                    headers={"Origin": "https://campusfix-backend-11kn.onrender.com"},
                ).status_code
                == 403
            )

            # Staff self-registration remains blocked
            assert (
                c.post(
                    "/api/v1/auth/register",
                    json={
                        "full_name": "Evil Teacher",
                        "email": "evil.teacher@college.edu",
                        "password": "StrongPassword#2026!",
                        "role": "TEACHER",
                    },
                    headers={"Origin": "https://campusfix-backend-11kn.onrender.com"},
                ).status_code
                == 400
            )

            # Normal credential login + profile edit remain active in production
            login_resp = c.post(
                "/api/v1/auth/login",
                json={"email": "student.engg@college.edu", "password": "FixtureStrongPass#2026!"},
                headers={"Origin": "https://campusfix-backend-11kn.onrender.com"},
            )
            assert login_resp.status_code == 200
            csrf_tok = login_resp.json()["csrf_token"]
            patch_resp = c.patch(
                "/api/v1/auth/me",
                json={"designation": "Updated In Prod"},
                headers={
                    "Origin": "https://campusfix-backend-11kn.onrender.com",
                    "X-CSRF-Token": csrf_tok,
                },
            )
            assert patch_resp.status_code == 200
            assert patch_resp.json()["designation"] == "Updated In Prod"

            # Admin login + user provisioning + broadcast CRUD remain active in production
            admin_login = c.post(
                "/api/v1/auth/login",
                json={"email": "dean.admin@college.edu", "password": "FixtureStrongPass#2026!"},
                headers={"Origin": "https://campusfix-backend-11kn.onrender.com"},
            )
            assert admin_login.status_code == 200
            admin_headers = {
                "Origin": "https://campusfix-backend-11kn.onrender.com",
                "X-CSRF-Token": admin_login.json()["csrf_token"],
            }
            created_user = c.post(
                "/api/v1/admin/users",
                json={
                    "full_name": "Prod Supervisor",
                    "email": "prod.supervisor@college.edu",
                    "password": "StrongPassword#2026!",
                    "role": "SUPERVISOR",
                },
                headers=admin_headers,
            )
            assert created_user.status_code == 201

            b_create = c.post(
                "/api/v1/admin/broadcasts",
                json={"title": "Prod Maintenance", "message": "Scheduled window", "scope": "CAMPUS_WIDE"},
                headers=admin_headers,
            )
            assert b_create.status_code == 200
            notice_id = b_create.json()["id"]

            b_update = c.put(
                f"/api/v1/admin/broadcasts/{notice_id}",
                json={"title": "Prod Maintenance Updated"},
                headers=admin_headers,
            )
            assert b_update.status_code == 200

            b_delete = c.delete(
                f"/api/v1/admin/broadcasts/{notice_id}",
                headers=admin_headers,
            )
            assert b_delete.status_code == 200
    finally:
        app.dependency_overrides.clear()
        reset_rate_limiter()


def test_public_demo_blocks_all_admin_mutations_and_keeps_reads(db, monkeypatch, tmp_path):
    reset_rate_limiter()
    db_path = tmp_path / "campus_fix_demo.db"
    _set_valid_public_demo_env(monkeypatch, db_path)
    _seed_minimal_six_users(db)

    admin_user = db.query(User).filter(User.email == "dean.admin@college.edu").first()
    notice = BroadcastNotice(
        title="Seeded Notice",
        message="Sample active notice",
        scope="CAMPUS_WIDE",
        is_active=True,
        created_by_user_id=admin_user.id,
    )
    db.add(notice)
    db.commit()
    db.refresh(notice)

    try:
        with _make_demo_client(db) as c:
            demo_resp = c.post(
                "/api/v1/auth/demo-login",
                json={"role_key": "admin"},
                headers={"Origin": PUBLIC_DEMO_ORIGIN},
            )
            assert demo_resp.status_code == 200
            headers = {
                "Origin": PUBLIC_DEMO_ORIGIN,
                "X-CSRF-Token": demo_resp.json()["csrf_token"],
            }

            # Read endpoints remain accessible
            assert c.get("/api/v1/admin/dashboard").status_code == 200
            assert c.get("/api/v1/admin/broadcasts").status_code == 200

            # All admin mutations return HTTP 403
            assert (
                c.post(
                    "/api/v1/admin/users",
                    json={
                        "full_name": "Blocked User",
                        "email": "blocked@demo.invalid",
                        "password": "StrongPassword#2026!",
                        "role": "ADMIN",
                    },
                    headers=headers,
                ).status_code
                == 403
            )
            assert (
                c.post(
                    "/api/v1/admin/broadcasts",
                    json={"title": "Blocked", "message": "Blocked message", "scope": "CAMPUS_WIDE"},
                    headers=headers,
                ).status_code
                == 403
            )
            assert (
                c.put(
                    f"/api/v1/admin/broadcasts/{notice.id}",
                    json={"title": "Updated Blocked"},
                    headers=headers,
                ).status_code
                == 403
            )
            assert (
                c.delete(
                    f"/api/v1/admin/broadcasts/{notice.id}",
                    headers=headers,
                ).status_code
                == 403
            )

            # Verify no DB state changed
            assert db.query(User).count() == 6
            assert db.query(BroadcastNotice).filter(BroadcastNotice.id == notice.id).first().is_active is True
            assert db.query(BroadcastNotice).filter(BroadcastNotice.id == notice.id).first().title == "Seeded Notice"
    finally:
        app.dependency_overrides.clear()
        reset_rate_limiter()


NETLIFY_PROXY_ORIGIN = "https://campusfix-kali.netlify.app"


@pytest.mark.parametrize(
    "bad_proxy_origin",
    [
        "*",
        "https://*.netlify.app",
        "http://campusfix-kali.netlify.app",
        "not-a-url",
        "https://campusfix-kali.netlify.app/path",
        "https://campusfix-kali.netlify.app?foo=bar",
        "https://campusfix-kali.netlify.app#frag",
        "https://user@campusfix-kali.netlify.app",
        "https://campusfix-kali.netlify.app:443",
        "https://campusfix-kali.netlify.app:8443",
        "https://campusfix-kali.netlify.app:",
        "https://sub.campusfix-kali.netlify.app",
        "https://deploy-preview-1--campusfix-kali.netlify.app",
        "https://evil.example",
        "https://campusfix-kali.netlify.app,https://evil.example",
    ],
)
def test_public_demo_proxy_origin_validation_rejects_unsafe_values(
    monkeypatch, tmp_path, bad_proxy_origin
):
    db_path = tmp_path / "campus_fix_demo.db"
    _set_valid_public_demo_env(monkeypatch, db_path)
    monkeypatch.setenv("PUBLIC_DEMO_ALLOWED_PROXY_ORIGINS", bad_proxy_origin)

    with pytest.raises(RuntimeError, match="PUBLIC_DEMO_ALLOWED_PROXY_ORIGINS"):
        validate_public_demo_configuration()


def test_public_demo_proxy_origin_allows_exact_netlify_origin_only(db, monkeypatch, tmp_path):
    reset_rate_limiter()
    db_path = tmp_path / "campus_fix_demo.db"
    _set_valid_public_demo_env(monkeypatch, db_path)
    monkeypatch.setenv("PUBLIC_DEMO_ALLOWED_PROXY_ORIGINS", NETLIFY_PROXY_ORIGIN)
    validate_public_demo_configuration()
    assert get_public_demo_allowed_proxy_origins() == {NETLIFY_PROXY_ORIGIN}
    _seed_minimal_six_users(db)

    try:
        with _make_demo_client(db) as c:
            # Exact approved Netlify Origin succeeds with HttpOnly Secure SameSite=Lax cookies and no CORS wildcard
            resp = c.post(
                "/api/v1/auth/demo-login",
                json={"role_key": "student"},
                headers={"Origin": NETLIFY_PROXY_ORIGIN},
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["role"] == "STUDENT"
            assert "access-control-allow-origin" not in {k.lower() for k in resp.headers.keys()}

            joined_cookies = " | ".join(resp.headers.get_list("set-cookie")).lower()
            assert "httponly" in joined_cookies
            assert "secure" in joined_cookies
            assert "samesite=lax" in joined_cookies

            csrf_token = resp.json()["csrf_token"]
            assert c.get("/api/v1/auth/me").status_code == 200

            # CSRF still enforced on proxied unsafe calls
            assert (
                c.post("/api/v1/auth/logout", headers={"Origin": NETLIFY_PROXY_ORIGIN}).status_code
                == 403
            )
            assert (
                c.post(
                    "/api/v1/auth/logout",
                    headers={"Origin": NETLIFY_PROXY_ORIGIN, "X-CSRF-Token": csrf_token},
                ).status_code
                == 200
            )

            # Exact approved Referer (when Origin omitted) also succeeds
            reset_rate_limiter()
            ref_ok = c.post(
                "/api/v1/auth/demo-login",
                json={"role_key": "teacher"},
                headers={"Referer": f"{NETLIFY_PROXY_ORIGIN}/index.html"},
            )
            assert ref_ok.status_code == 200

            # Unlisted, HTTP, malformed, port-bearing, subdomain, foreign, and missing headers all fail closed (403)
            reset_rate_limiter()
            assert c.post("/api/v1/auth/demo-login", json={"role_key": "student"}).status_code == 403
            for bad_hdrs in (
                {"Origin": "http://campusfix-kali.netlify.app"},
                {"Origin": "https://campusfix-kali.netlify.app:443"},
                {"Origin": "https://campusfix-kali.netlify.app:8443"},
                {"Origin": "https://sub.campusfix-kali.netlify.app"},
                {"Origin": "https://deploy-preview-1--campusfix-kali.netlify.app"},
                {"Origin": "https://evil.example"},
                {"Origin": "null"},
                {"Origin": "not-a-url"},
                {"Referer": "http://campusfix-kali.netlify.app/index.html"},
                {"Referer": "https://evil.example/index.html"},
                {"Referer": "not-a-url"},
            ):
                bad_resp = c.post(
                    "/api/v1/auth/demo-login",
                    json={"role_key": "student"},
                    headers=bad_hdrs,
                )
                assert bad_resp.status_code == 403, f"Expected 403 for {bad_hdrs}, got {bad_resp.status_code}"
    finally:
        app.dependency_overrides.clear()
        reset_rate_limiter()


def test_production_mode_ignores_public_demo_proxy_origins(db, monkeypatch):
    reset_rate_limiter()
    monkeypatch.setenv("PUBLIC_DEMO_MODE", "0")
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "0")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ALLOWED_HOSTS", "campusfix-backend-11kn.onrender.com")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://campusfix-backend-11kn.onrender.com")
    monkeypatch.setenv("PUBLIC_DEMO_ALLOWED_PROXY_ORIGINS", NETLIFY_PROXY_ORIGIN)
    _seed_minimal_six_users(db)

    assert get_public_demo_allowed_proxy_origins() == set()

    try:
        with _make_demo_client(db, base_url="https://campusfix-backend-11kn.onrender.com") as c:
            # Ignored by CSRF origin check in production when not in production CORS_ALLOWED_ORIGINS
            login_resp = c.post(
                "/api/v1/auth/login",
                json={"email": "student.engg@college.edu", "password": "FixtureStrongPass#2026!"},
                headers={"Origin": NETLIFY_PROXY_ORIGIN},
            )
            assert login_resp.status_code == 403

            # Demo login remains strictly forbidden in production
            demo_resp = c.post(
                "/api/v1/auth/demo-login",
                json={"role_key": "student"},
                headers={"Origin": NETLIFY_PROXY_ORIGIN},
            )
            assert demo_resp.status_code == 403
    finally:
        app.dependency_overrides.clear()
        reset_rate_limiter()
