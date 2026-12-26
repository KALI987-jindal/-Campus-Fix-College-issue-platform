"""
Isolated Integration & Safety Tests for CampusFix Demo Environment Behavior.

Guarantees:
- Never opens permanent backend/campus_fix.db or backend/campus_fix_demo.db.
- Uses freshly migrated temporary SQLite databases under pytest tmp_path.
- Generates ephemeral random passwords per fixture run (no hardcoded demo passwords).
- Tests demo-mode safety guard in an isolated subprocess (no global importlib.reload).
- Exercises the current HttpOnly cookie-session and CSRF contract across all 6 roles.
- Restores environment variables, dependency overrides, rate limiter, and revocation state.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import _build_engine_kwargs, get_db
from app.main import app
from app.models.department import Department
from app.models.interactions import BroadcastNotice, Comment, ProofPhoto
from app.models.issue import Issue
from app.models.suggestion import Suggestion
from app.models.user import User
from app.services.auth_service import hash_password, reset_revoked_tokens
from app.services.rate_limit_service import reset_rate_limiter

BACKEND_DIR = Path(__file__).resolve().parent.parent
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
ALEMBIC_DIR = BACKEND_DIR / "alembic"
PERMANENT_DB_PATH = BACKEND_DIR / "campus_fix.db"
REAL_DEMO_DB_PATH = BACKEND_DIR / "campus_fix_demo.db"

DEMO_ROLES = [
    ("student", "student.engg@college.edu", "STUDENT"),
    ("teacher", "teacher.engg@college.edu", "TEACHER"),
    ("hod", "hod.engg@college.edu", "HOD"),
    ("supervisor", "supervisor.civil@college.edu", "SUPERVISOR"),
    ("technician", "plumber.suresh@college.edu", "TECHNICIAN"),
    ("admin", "dean.admin@college.edu", "ADMIN"),
]


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _create_isolated_demo_env(tmp_path: Path) -> dict:
    db_path = (tmp_path / "campus_fix_demo_test.db").resolve()
    assert db_path != PERMANENT_DB_PATH.resolve()
    assert db_path != REAL_DEMO_DB_PATH.resolve()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    command.upgrade(cfg, "head")

    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        **_build_engine_kwargs("sqlite"),
    )
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    ephemeral_password = secrets.token_urlsafe(16)
    pw_hash = hash_password(ephemeral_password)
    now = _utc_now_naive()

    with session_factory() as db:
        dept_eng = db.query(Department).filter(Department.code == "ENG").one()
        dept_civ = Department(name="Civil Engineering", code="CIV", building_name="Block B")
        db.add(dept_civ)
        db.commit()
        db.refresh(dept_civ)

        users: dict[str, User] = {}
        for role_key, email, role_name in DEMO_ROLES:
            user = User(
                full_name=f"Synthetic Demo {role_name.title()}",
                email=email,
                hashed_password=pw_hash,
                role=role_name,
                academic_department_id=dept_civ.id if role_name == "SUPERVISOR" else dept_eng.id,
                trade_specialty="PLUMBING" if role_name == "TECHNICIAN" else None,
            )
            db.add(user)
            users[role_key] = user
        db.commit()
        for user in users.values():
            db.refresh(user)

        plumbing_submitted = Issue(
            title="Leaking sink valve",
            description="Synthetic plumbing ticket in engineering wing.",
            scope="DEPARTMENT_ONLY",
            academic_department_id=dept_eng.id,
            service_trade="PLUMBING",
            priority="MEDIUM",
            status="SUBMITTED",
            reported_by_user_id=users["student"].id,
            location_room_or_block="ENG-101",
            sla_deadline=now + timedelta(hours=12),
        )
        plumbing_assigned = Issue(
            title="Pipe joint seepage",
            description="Synthetic assigned plumbing ticket.",
            scope="DEPARTMENT_ONLY",
            academic_department_id=dept_eng.id,
            service_trade="PLUMBING",
            priority="HIGH",
            status="ASSIGNED",
            reported_by_user_id=users["student"].id,
            assigned_technician_id=users["technician"].id,
            location_room_or_block="ENG-102",
            sla_deadline=now + timedelta(hours=6),
        )
        electrical_submitted = Issue(
            title="Flickering hallway tube light",
            description="Synthetic electrical ticket outside plumbing trade.",
            scope="CAMPUS_WIDE",
            academic_department_id=dept_civ.id,
            service_trade="ELECTRICAL",
            priority="LOW",
            status="SUBMITTED",
            reported_by_user_id=users["student"].id,
            location_room_or_block="CIV-Corridor",
            sla_deadline=now + timedelta(hours=24),
        )
        faculty_private = Issue(
            title="Faculty lounge AC unit issue",
            description="Synthetic confidential faculty-room ticket.",
            scope="FACULTY_ROOM",
            academic_department_id=dept_eng.id,
            service_trade="GENERAL",
            priority="HIGH",
            status="SUBMITTED",
            reported_by_user_id=users["teacher"].id,
            is_faculty_private=True,
            location_room_or_block="ENG-Faculty-Room",
            sla_deadline=now + timedelta(hours=4),
        )
        db.add_all([plumbing_submitted, plumbing_assigned, electrical_submitted, faculty_private])
        db.commit()
        for iss in (plumbing_submitted, plumbing_assigned, electrical_submitted, faculty_private):
            db.refresh(iss)

        db.add(
            ProofPhoto(
                issue_id=plumbing_assigned.id,
                photo_url="/uploads/synthetic_before.png",
                photo_type="BEFORE_WORK",
                uploaded_by_user_id=users["technician"].id,
            )
        )
        db.add(
            Comment(
                issue_id=plumbing_submitted.id,
                user_id=users["student"].id,
                message="Synthetic follow-up comment.",
                is_staff_only_note=False,
            )
        )
        db.add(
            Suggestion(
                title="Add drinking water stations",
                description="Synthetic campus improvement suggestion.",
                category="INFRASTRUCTURE",
                submitted_by_user_id=users["student"].id,
            )
        )
        db.add(
            BroadcastNotice(
                title="Synthetic Maintenance Notice",
                message="Water shutoff rehearsal in Block A.",
                scope="CAMPUS_WIDE",
                is_active=True,
                created_by_user_id=users["admin"].id,
            )
        )
        db.commit()

    return {
        "db_path": db_path,
        "engine": engine,
        "session_factory": session_factory,
        "password": ephemeral_password,
        "users": users,
        "expected_counts": {
            "departments": 9,
            "users": 6,
            "issues": 4,
            "suggestions": 1,
            "proof_photos": 1,
            "comments": 1,
            "broadcast_notices": 1,
        },
    }


@pytest.fixture()
def demo_env(tmp_path, monkeypatch):
    """Isolated tmp_path demo DB with full env, override, rate-limit, and engine cleanup."""
    env_data = _create_isolated_demo_env(tmp_path)
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{env_data['db_path'].as_posix()}")

    previous_overrides = dict(app.dependency_overrides)

    def _override_demo_db():
        with env_data["session_factory"]() as db:
            yield db

    app.dependency_overrides[get_db] = _override_demo_db
    reset_rate_limiter()
    reset_revoked_tokens()
    try:
        yield env_data
    finally:
        reset_rate_limiter()
        reset_revoked_tokens()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        env_data["engine"].dispose()


def _make_client() -> TestClient:
    return TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 51234))


def _assert_cookie_session_response(resp, *, expected_role: str, expected_email: str) -> str:
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["authenticated"] is True
    assert body["role"] == expected_role
    assert body["email"] == expected_email
    assert "access_token" not in body
    assert "token_type" not in body
    csrf_token = body.get("csrf_token")
    assert isinstance(csrf_token, str) and len(csrf_token) > 10

    joined_cookies = " | ".join(resp.headers.get_list("set-cookie")).lower()
    assert "campus_fix_session=" in joined_cookies
    assert "httponly" in joined_cookies
    assert "campus_fix_csrf=" in joined_cookies
    return csrf_token


def test_demo_safety_assertion_prevents_permanent_db_use():
    """Subprocess import must fail closed when CAMPUS_FIX_DEMO=1 targets campus_fix.db."""
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("CAMPUS_FIX_DEMO", "DATABASE_URL", "SECRET_KEY")
    }
    env["CAMPUS_FIX_DEMO"] = "1"
    env["DATABASE_URL"] = f"sqlite:///{PERMANENT_DB_PATH.as_posix()}"
    env["SECRET_KEY"] = secrets.token_hex(32)

    proc = subprocess.run(
        [sys.executable, "-c", "import app.config"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "CRITICAL SAFETY ERROR" in proc.stderr


def test_demo_environment_fixture_isolated_from_permanent_paths(demo_env, tmp_path):
    """Fixture DB must live inside tmp_path at head 0006_seed_official_departments with synthetic counts."""
    db_path: Path = demo_env["db_path"]
    assert db_path.exists()
    assert db_path.resolve().is_relative_to(tmp_path.resolve())
    assert db_path.resolve() != PERMANENT_DB_PATH.resolve()
    assert db_path.resolve() != REAL_DEMO_DB_PATH.resolve()

    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro&uri=true", uri=True)
    try:
        revs = [r[0] for r in conn.execute("SELECT version_num FROM alembic_version").fetchall()]
        assert revs == ["0006_seed_official_departments"]
        for table_name, expected in demo_env["expected_counts"].items():
            actual = conn.execute(f'SELECT COUNT(*) FROM "{table_name}"').fetchone()[0]
            assert actual == expected, f"{table_name}: expected {expected}, got {actual}"
    finally:
        conn.close()


@pytest.mark.parametrize("role_key,email,expected_role", DEMO_ROLES)
def test_all_six_demo_roles_login_with_httponly_cookies(demo_env, role_key, email, expected_role):
    """All 6 synthetic demo accounts authenticate via HttpOnly cookie sessions without raw JWT JSON."""
    with _make_client() as client:
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": demo_env["password"]},
        )
        _assert_cookie_session_response(resp, expected_role=expected_role, expected_email=email)
        me_resp = client.get("/api/v1/auth/me")
        assert me_resp.status_code == 200
        assert me_resp.json()["role"] == expected_role


@pytest.mark.parametrize("role_key,email,expected_role", DEMO_ROLES)
def test_all_six_demo_roles_demo_login_csrf_and_logout(demo_env, role_key, email, expected_role):
    """Demo login issues HttpOnly cookies, enforces CSRF on mutations, and revokes session on logout."""
    with _make_client() as client:
        login_resp = client.post(
            "/api/v1/auth/demo-login",
            json={"role_key": role_key},
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        csrf_token = _assert_cookie_session_response(
            login_resp,
            expected_role=expected_role,
            expected_email=email,
        )

        # Missing CSRF token must be rejected
        no_csrf = client.patch("/api/v1/auth/me", json={"designation": "Blocked"})
        assert no_csrf.status_code == 403

        # Valid CSRF token succeeds
        with_csrf = client.patch(
            "/api/v1/auth/me",
            json={"designation": "Isolated Demo Verified"},
            headers={"X-CSRF-Token": csrf_token},
        )
        assert with_csrf.status_code == 200
        assert with_csrf.json()["designation"] == "Isolated Demo Verified"

        # Logout revokes session persistently
        logout_resp = client.post(
            "/api/v1/auth/logout",
            headers={"X-CSRF-Token": csrf_token},
        )
        assert logout_resp.status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401


def test_demo_admin_dashboard_role_permissions(demo_env):
    """Only ADMIN, HOD, and SUPERVISOR may access the executive dashboard via cookie auth."""
    with _make_client() as student_client:
        login = student_client.post(
            "/api/v1/auth/login",
            json={"email": "student.engg@college.edu", "password": demo_env["password"]},
        )
        _assert_cookie_session_response(login, expected_role="STUDENT", expected_email="student.engg@college.edu")
        assert student_client.get("/api/v1/admin/dashboard").status_code == 403

    with _make_client() as teacher_client:
        login = teacher_client.post(
            "/api/v1/auth/login",
            json={"email": "teacher.engg@college.edu", "password": demo_env["password"]},
        )
        _assert_cookie_session_response(login, expected_role="TEACHER", expected_email="teacher.engg@college.edu")
        assert teacher_client.get("/api/v1/admin/dashboard").status_code == 403

    with _make_client() as admin_client:
        login = admin_client.post(
            "/api/v1/auth/login",
            json={"email": "dean.admin@college.edu", "password": demo_env["password"]},
        )
        _assert_cookie_session_response(login, expected_role="ADMIN", expected_email="dean.admin@college.edu")
        resp = admin_client.get("/api/v1/admin/dashboard")
        assert resp.status_code == 200
        dashboard = resp.json()
        assert dashboard["kpis"]["total_issues"] == 4
        # 8 canonical departments from migration 0006 + synthetic CIV department
        assert len(dashboard["department_league"]) == 9


def test_demo_technician_workboard_permissions(demo_env):
    """TECHNICIAN sees only assigned tasks or matching trade queue; STUDENT is denied."""
    with _make_client() as student_client:
        student_client.post(
            "/api/v1/auth/login",
            json={"email": "student.engg@college.edu", "password": demo_env["password"]},
        )
        assert student_client.get("/api/v1/staff/my-tasks").status_code == 403

    with _make_client() as tech_client:
        login = tech_client.post(
            "/api/v1/auth/login",
            json={"email": "plumber.suresh@college.edu", "password": demo_env["password"]},
        )
        _assert_cookie_session_response(login, expected_role="TECHNICIAN", expected_email="plumber.suresh@college.edu")
        resp = tech_client.get("/api/v1/staff/my-tasks")
        assert resp.status_code == 200
        tasks = resp.json()
        assert len(tasks) == 2
        trades = {t["service_trade"] for t in tasks}
        assert trades == {"PLUMBING"}


def test_demo_faculty_room_privacy_scoping(demo_env):
    """Students cannot see FACULTY_ROOM issues; teachers in the department can."""
    with _make_client() as student_client:
        student_client.post(
            "/api/v1/auth/login",
            json={"email": "student.engg@college.edu", "password": demo_env["password"]},
        )
        s_resp = student_client.get("/api/v1/issues?scope_view=ALL")
        assert s_resp.status_code == 200
        s_issues = s_resp.json()
        assert len(s_issues) >= 1
        for iss in s_issues:
            assert iss["scope"] != "FACULTY_ROOM"
            assert iss["is_faculty_private"] is False

    with _make_client() as teacher_client:
        teacher_client.post(
            "/api/v1/auth/login",
            json={"email": "teacher.engg@college.edu", "password": demo_env["password"]},
        )
        t_resp = teacher_client.get("/api/v1/issues?scope_view=ALL")
        assert t_resp.status_code == 200
        t_issues = t_resp.json()
        fac_issues = [iss for iss in t_issues if iss["scope"] == "FACULTY_ROOM"]
        assert len(fac_issues) == 1
        assert fac_issues[0]["is_faculty_private"] is True


def test_env_and_overrides_restored_after_demo_fixture(tmp_path):
    """Demo fixture must cleanly restore env vars and FastAPI dependency overrides on teardown."""
    original_demo = os.environ.get("CAMPUS_FIX_DEMO")
    original_db = os.environ.get("DATABASE_URL")
    original_overrides = dict(app.dependency_overrides)

    with pytest.MonkeyPatch.context() as mp:
        gen = demo_env.__wrapped__(tmp_path, mp)
        env_data = next(gen)
        assert os.environ.get("CAMPUS_FIX_DEMO") == "1"
        assert env_data["db_path"].exists()
        assert get_db in app.dependency_overrides
        with pytest.raises(StopIteration):
            next(gen)

    assert os.environ.get("CAMPUS_FIX_DEMO") == original_demo
    assert os.environ.get("DATABASE_URL") == original_db
    assert dict(app.dependency_overrides) == original_overrides
