"""
Shared fixtures for CampusFix Phase-1 tests.

Uses an isolated in-memory SQLite database so the real campus_fix.db
is never touched.
"""

import os, sys

# ── Set isolated test environment before anything imports app.config / app.database ──
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-ci-only-do-not-use-in-prod")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.user import User
from app.models.department import Department
from app.services.auth_service import hash_password, create_access_token, reset_revoked_tokens
from app.services.rate_limit_service import reset_rate_limiter

# ── In-memory SQLite engine ──────────────────────────────────────────────
TEST_ENGINE = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestSession = sessionmaker(autocommit=False, autoflush=False, bind=TEST_ENGINE)


@pytest.fixture(autouse=True)
def _setup_db():
    """Create all tables before each test, drop afterwards, and clear rate limits / revocations."""
    reset_rate_limiter()
    reset_revoked_tokens()
    Base.metadata.create_all(bind=TEST_ENGINE)
    yield
    reset_rate_limiter()
    reset_revoked_tokens()
    Base.metadata.drop_all(bind=TEST_ENGINE)


@pytest.fixture(autouse=True)
def _isolate_upload_dir(tmp_path, monkeypatch):
    """Ensure every automated test writes uploads to an isolated temp directory, never backend/uploads."""
    from app import config as app_config
    from app import main as app_main

    isolated_dir = tmp_path / "uploads"
    isolated_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(app_config, "UPLOAD_DIR", isolated_dir)
    monkeypatch.setattr(app_main, "UPLOAD_DIR", isolated_dir)
    return isolated_dir


@pytest.fixture()
def db():
    """Yield a fresh DB session for direct model manipulation in tests."""
    session = TestSession()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db):
    """FastAPI TestClient wired to the in-memory database."""
    from fastapi.testclient import TestClient

    def _override_get_db():
        try:
            yield db
        finally:
            pass  # session is closed by the `db` fixture

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# ── Helper: seed a department ────────────────────────────────────────────
@pytest.fixture()
def department(db):
    dept = Department(name="Computer Science & Engineering", code="CSE", building_name="Block A")
    db.add(dept)
    db.commit()
    db.refresh(dept)
    return dept


@pytest.fixture()
def department_b(db):
    """A second department for cross-department tests."""
    dept = Department(name="Mechanical Engineering", code="ME", building_name="Block B")
    db.add(dept)
    db.commit()
    db.refresh(dept)
    return dept


# ── Helper: seed users & get auth headers ────────────────────────────────
# Compute the standard test password hash once at suite startup using the real
# 600,000-iteration hasher so fixture setup stays fast without lowering security.
DEFAULT_TEST_PASSWORD_HASH = hash_password("password123")


def _make_user(db, *, full_name, email, role, dept_id=None, trade=None):
    user = User(
        full_name=full_name,
        email=email,
        hashed_password=DEFAULT_TEST_PASSWORD_HASH,
        role=role,
        academic_department_id=dept_id,
        trade_specialty=trade,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _auth_header(user):
    token = create_access_token({"sub": str(user.id), "role": user.role})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def student_a(db, department):
    return _make_user(db, full_name="Student A", email="stud_a@campus.edu",
                      role="STUDENT", dept_id=department.id)


@pytest.fixture()
def student_b(db, department):
    return _make_user(db, full_name="Student B", email="stud_b@campus.edu",
                      role="STUDENT", dept_id=department.id)


@pytest.fixture()
def teacher_same_dept(db, department):
    return _make_user(db, full_name="Teacher CSE", email="teach_cse@campus.edu",
                      role="TEACHER", dept_id=department.id)


@pytest.fixture()
def teacher_other_dept(db, department_b):
    return _make_user(db, full_name="Teacher ME", email="teach_me@campus.edu",
                      role="TEACHER", dept_id=department_b.id)


@pytest.fixture()
def admin_user(db, department):
    return _make_user(db, full_name="Admin", email="admin@campus.edu",
                      role="ADMIN", dept_id=department.id)


@pytest.fixture()
def supervisor_user(db, department):
    return _make_user(db, full_name="Super", email="super@campus.edu",
                      role="SUPERVISOR", dept_id=department.id)


@pytest.fixture()
def technician_user(db, department):
    return _make_user(db, full_name="Tech Plumber", email="tech@campus.edu",
                      role="TECHNICIAN", dept_id=department.id, trade="PLUMBING")


@pytest.fixture()
def hod_user(db, department):
    return _make_user(db, full_name="HOD CSE", email="hod_cse@campus.edu",
                      role="HOD", dept_id=department.id)
