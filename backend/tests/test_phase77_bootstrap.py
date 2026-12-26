"""
Isolated tests for the Phase 79 manual bootstrap CLI (app.bootstrap).

All tests use temporary SQLite databases under pytest's tmp_path and never touch
permanent campus_fix.db, campus_fix_demo.db, or real backend/uploads/.
"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app import bootstrap
from app.database import _build_engine_kwargs, get_db
from app.main import app
from app.models.department import Department
from app.models.user import User
from app.services.auth_service import hash_password, verify_password

BACKEND_DIR = Path(__file__).resolve().parent.parent
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
ALEMBIC_DIR = BACKEND_DIR / "alembic"


def _migrate_scratch_db(db_path: Path, revision: str = "head") -> Path:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.resolve().as_posix()}")
    command.upgrade(cfg, revision)
    return db_path


def _open_scratch_session(db_path: Path):
    engine = create_engine(
        f"sqlite:///{db_path.resolve().as_posix()}",
        **_build_engine_kwargs("sqlite"),
    )
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return engine, session_factory


def _seed_department(db_path: Path, *, name: str = "Computer Science", code: str = "CS", building: str = "Block A") -> int:
    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            dept = Department(name=name, code=code, building_name=building)
            session.add(dept)
            session.commit()
            session.refresh(dept)
            return dept.id
    finally:
        engine.dispose()


def _seed_user(db_path: Path, *, full_name: str, email: str, role: str, password: str) -> tuple[int, str]:
    engine, session_factory = _open_scratch_session(db_path)
    try:
        pw_hash = hash_password(password)
        with session_factory() as session:
            user = User(
                full_name=full_name,
                email=email,
                hashed_password=pw_hash,
                role=role,
            )
            session.add(user)
            session.commit()
            session.refresh(user)
            return user.id, user.hashed_password
    finally:
        engine.dispose()


def _mock_inputs(monkeypatch, *, confirm: str = "y", passwords: list[str] | None = None):
    monkeypatch.setattr("builtins.input", lambda _prompt="": confirm)
    if passwords is not None:
        it = iter(passwords)
        monkeypatch.setattr(bootstrap.getpass, "getpass", lambda _prompt="": next(it))


# 1. Create admin without department + login compatibility via isolated get_db override
def test_create_admin_without_department_and_login_works(tmp_path, monkeypatch, capsys):
    db_path = _migrate_scratch_db(tmp_path / "scratch.db")
    secret_pw = "StrongPass#2026"
    _mock_inputs(monkeypatch, confirm="y", passwords=[secret_pw, secret_pw])

    exit_code = bootstrap.main(
        [
            "create-admin",
            "--sqlite-path",
            str(db_path),
            "--full-name",
            "  Dean Alice  ",
            "--email",
            "  ADMIN@Campus.EDU ",
            "--designation",
            "  Dean of Facilities ",
            "--phone-number",
            " 9876543210 ",
        ]
    )
    out = capsys.readouterr()
    assert exit_code == 0, out.err
    assert secret_pw not in out.out
    assert secret_pw not in out.err
    assert "pbkdf2_sha256" not in out.out
    assert "0006_seed_official_departments" in out.out

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            user = session.query(User).filter(User.email == "admin@campus.edu").one()
            assert user.full_name == "Dean Alice"
            assert user.role == "ADMIN"
            assert user.academic_department_id is None
            assert user.trade_specialty is None
            assert user.designation == "Dean of Facilities"
            assert user.phone_number == "9876543210"
            assert user.hashed_password.startswith("pbkdf2_sha256$600000$")
            assert verify_password(secret_pw, user.hashed_password)

        def _override_get_db():
            with session_factory() as session:
                yield session

        previous_overrides = dict(app.dependency_overrides)
        app.dependency_overrides[get_db] = _override_get_db
        try:
            with TestClient(app) as client:
                resp = client.post(
                    "/api/v1/auth/login",
                    json={"email": "admin@campus.edu", "password": secret_pw},
                )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["authenticated"] is True
            assert body["role"] == "ADMIN"
            assert body["email"] == "admin@campus.edu"
            assert "access_token" not in body
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous_overrides)
    finally:
        engine.dispose()


# 2. Create admin with existing department (case-insensitive code)
def test_create_admin_with_existing_department(tmp_path, monkeypatch):
    db_path = _migrate_scratch_db(tmp_path / "scratch.db")
    dept_id = _seed_department(db_path, name="Computer Science", code="CSE", building="Block A")
    _mock_inputs(monkeypatch, confirm="yes", passwords=["DeptAdmin#123", "DeptAdmin#123"])

    exit_code = bootstrap.main(
        [
            "create-admin",
            "--sqlite-path",
            str(db_path),
            "--full-name",
            "CSE Admin",
            "--email",
            "cse.admin@campus.edu",
            "--department-code",
            " cse ",
        ]
    )
    assert exit_code == 0

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            user = session.query(User).filter(User.email == "cse.admin@campus.edu").one()
            assert user.role == "ADMIN"
            assert user.academic_department_id == dept_id
    finally:
        engine.dispose()


# 3. Reject unknown department without creating user or department
def test_create_admin_rejects_unknown_department(tmp_path, monkeypatch, capsys):
    db_path = _migrate_scratch_db(tmp_path / "scratch.db")
    _mock_inputs(monkeypatch, confirm="y", passwords=["ValidPass123", "ValidPass123"])

    exit_code = bootstrap.main(
        [
            "create-admin",
            "--sqlite-path",
            str(db_path),
            "--full-name",
            "Missing Dept Admin",
            "--email",
            "nodept@campus.edu",
            "--department-code",
            "UNKNOWN",
        ]
    )
    err = capsys.readouterr().err
    assert exit_code == 1
    assert "UNKNOWN" in err

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            assert session.query(User).count() == 0
            # Only the 8 canonical departments from migration 0006 exist
            assert session.query(Department).count() == 8
            assert session.query(Department).filter_by(code="UNKNOWN").first() is None
    finally:
        engine.dispose()


# 4. Reject --password, --password=value, -p, -pVALUE, and unknown flags without echoing values
@pytest.mark.parametrize(
    "extra_args,secret_marker",
    [
        (["--password", "SecretPwArg1"], "SecretPwArg1"),
        (["--password=SecretPwArg2"], "SecretPwArg2"),
        (["-p", "SecretPwArg3"], "SecretPwArg3"),
        (["-pSecretPwArg4"], "SecretPwArg4"),
        (["--pw=SecretPwArg5"], "SecretPwArg5"),
        (["--passwd", "SecretPwArg6"], "SecretPwArg6"),
    ],
)
def test_rejects_password_cli_flags(tmp_path, capsys, extra_args, secret_marker):
    db_path = _migrate_scratch_db(tmp_path / "scratch.db")
    with pytest.raises(SystemExit) as exc_info:
        bootstrap.main(
            [
                "create-admin",
                "--sqlite-path",
                str(db_path),
                "--full-name",
                "CLI Pw Admin",
                "--email",
                "clipw@campus.edu",
                *extra_args,
            ]
        )
    out = capsys.readouterr()
    assert exc_info.value.code == 2
    assert secret_marker not in out.out
    assert secret_marker not in out.err

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            assert session.query(User).count() == 0
    finally:
        engine.dispose()


# 5. Reject mismatched password confirmation
def test_rejects_mismatched_password_confirmation(tmp_path, monkeypatch, capsys):
    db_path = _migrate_scratch_db(tmp_path / "scratch.db")
    _mock_inputs(monkeypatch, confirm="y", passwords=["FirstSecret123", "SecondSecret456"])

    exit_code = bootstrap.main(
        [
            "create-admin",
            "--sqlite-path",
            str(db_path),
            "--full-name",
            "Mismatch Admin",
            "--email",
            "mismatch@campus.edu",
        ]
    )
    out = capsys.readouterr()
    assert exit_code == 2
    assert "FirstSecret123" not in out.out + out.err
    assert "SecondSecret456" not in out.out + out.err

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            assert session.query(User).count() == 0
    finally:
        engine.dispose()


# 6. Reject short, whitespace-only, and overlong passwords without leaking input
@pytest.mark.parametrize(
    "bad_password",
    [
        "short1",
        "         ",
        "A" * 129,
    ],
)
def test_rejects_invalid_passwords_without_leaking(tmp_path, monkeypatch, capsys, bad_password):
    db_path = _migrate_scratch_db(tmp_path / "scratch.db")
    _mock_inputs(monkeypatch, confirm="y", passwords=[bad_password, bad_password])

    exit_code = bootstrap.main(
        [
            "create-admin",
            "--sqlite-path",
            str(db_path),
            "--full-name",
            "Policy Admin",
            "--email",
            "policy@campus.edu",
        ]
    )
    out = capsys.readouterr()
    assert exit_code == 1
    assert bad_password not in out.err
    if bad_password.strip():
        assert bad_password not in out.out

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            assert session.query(User).count() == 0
    finally:
        engine.dispose()


# 7. Handle EOFError and KeyboardInterrupt during getpass
@pytest.mark.parametrize("exc_cls", [EOFError, KeyboardInterrupt])
def test_handles_getpass_interruption(tmp_path, monkeypatch, capsys, exc_cls):
    db_path = _migrate_scratch_db(tmp_path / "scratch.db")
    monkeypatch.setattr("builtins.input", lambda _prompt="": "y")

    def _raise(_prompt=""):
        raise exc_cls()

    monkeypatch.setattr(bootstrap.getpass, "getpass", _raise)

    exit_code = bootstrap.main(
        [
            "create-admin",
            "--sqlite-path",
            str(db_path),
            "--full-name",
            "Abort Admin",
            "--email",
            "abort@campus.edu",
        ]
    )
    err = capsys.readouterr().err
    assert exit_code == 2
    assert "Traceback" not in err

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            assert session.query(User).count() == 0
    finally:
        engine.dispose()


# 8. Validate and normalize email and full name
@pytest.mark.parametrize(
    "full_name,email",
    [
        ("   ", "valid@campus.edu"),
        ("X" * 101, "valid@campus.edu"),
        ("Valid Name", "not-an-email"),
        ("Valid Name", "bad@domain"),
    ],
)
def test_rejects_invalid_admin_email_and_full_name(tmp_path, capsys, full_name, email):
    db_path = _migrate_scratch_db(tmp_path / "scratch.db")
    exit_code = bootstrap.main(
        [
            "create-admin",
            "--sqlite-path",
            str(db_path),
            "--full-name",
            full_name,
            "--email",
            email,
        ]
    )
    err = capsys.readouterr().err
    assert exit_code == 1
    assert "Invalid admin input" in err


# 9. Refuse duplicate STUDENT email without modifying role or password
def test_refuses_duplicate_student_email_without_escalation(tmp_path, monkeypatch):
    db_path = _migrate_scratch_db(tmp_path / "scratch.db")
    orig_id, orig_hash = _seed_user(
        db_path,
        full_name="Existing Student",
        email="dup@campus.edu",
        role="STUDENT",
        password="StudentOrigPassword",
    )
    _mock_inputs(monkeypatch, confirm="y", passwords=["NewAdminPass123", "NewAdminPass123"])

    exit_code = bootstrap.main(
        [
            "create-admin",
            "--sqlite-path",
            str(db_path),
            "--full-name",
            "Attempted Admin",
            "--email",
            "DUP@Campus.edu",
        ]
    )
    assert exit_code == 1

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            users = session.query(User).all()
            assert len(users) == 1
            assert users[0].id == orig_id
            assert users[0].role == "STUDENT"
            assert users[0].hashed_password == orig_hash
    finally:
        engine.dispose()


# 10. Refuse duplicate ADMIN email without modifying password
def test_refuses_duplicate_admin_email_without_password_overwrite(tmp_path, monkeypatch):
    db_path = _migrate_scratch_db(tmp_path / "scratch.db")
    orig_id, orig_hash = _seed_user(
        db_path,
        full_name="Original Admin",
        email="owner@campus.edu",
        role="ADMIN",
        password="OriginalAdminPassword",
    )
    _mock_inputs(monkeypatch, confirm="y", passwords=["ReplacementPass123", "ReplacementPass123"])

    exit_code = bootstrap.main(
        [
            "create-admin",
            "--sqlite-path",
            str(db_path),
            "--full-name",
            "Second Admin",
            "--email",
            "OWNER@campus.edu",
        ]
    )
    assert exit_code == 1

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            users = session.query(User).all()
            assert len(users) == 1
            assert users[0].id == orig_id
            assert users[0].hashed_password == orig_hash
            assert verify_password("OriginalAdminPassword", users[0].hashed_password)
    finally:
        engine.dispose()


# 11. Create department with normalized fields and blank description -> None
def test_create_department_normalizes_fields(tmp_path, monkeypatch):
    db_path = _migrate_scratch_db(tmp_path / "scratch.db")
    _mock_inputs(monkeypatch, confirm="y")

    exit_code = bootstrap.main(
        [
            "create-department",
            "--sqlite-path",
            str(db_path),
            "--name",
            "  Mechanical Engineering  ",
            "--code",
            " me ",
            "--building-name",
            "  Block B  ",
            "--description",
            "   ",
        ]
    )
    assert exit_code == 0

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            dept = session.query(Department).filter(Department.code == "ME").one()
            assert dept.name == "Mechanical Engineering"
            assert dept.code == "ME"
            assert dept.building_name == "Block B"
            assert dept.description is None
    finally:
        engine.dispose()


# 12. Reject duplicate department code and invalid fields
def test_rejects_duplicate_and_invalid_departments(tmp_path, monkeypatch):
    db_path = _migrate_scratch_db(tmp_path / "scratch.db")
    _seed_department(db_path, name="Civil Engineering", code="CE", building="Block C")
    _mock_inputs(monkeypatch, confirm="y")

    dup_code = bootstrap.main(
        [
            "create-department",
            "--sqlite-path",
            str(db_path),
            "--name",
            "Duplicate Civil",
            "--code",
            " ce ",
            "--building-name",
            "Block Z",
        ]
    )
    assert dup_code == 1

    for bad_args in (
        ("--name", "   ", "--code", "EE", "--building-name", "Block D"),
        ("--name", "Electrical", "--code", "X" * 21, "--building-name", "Block D"),
        ("--name", "Electrical", "--code", "EE", "--building-name", "   "),
        ("--name", "Electrical", "--code", "EE", "--building-name", "Block D", "--description", "D" * 256),
    ):
        assert (
            bootstrap.main(
                ["create-department", "--sqlite-path", str(db_path), *bad_args]
            )
            == 1
        )

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            depts = session.query(Department).all()
            # 8 canonical departments from migration 0006 + seeded CE department
            assert len(depts) == 9
            ce_dept = session.query(Department).filter_by(code="CE").one()
            assert ce_dept.name == "Civil Engineering"
            assert ce_dept.building_name == "Block C"
    finally:
        engine.dispose()


# 13. Reject missing target, both targets, :memory:, and nonexistent SQLite files
def test_rejects_invalid_or_missing_targets(tmp_path):
    db_path = _migrate_scratch_db(tmp_path / "exists.db")
    missing_path = tmp_path / "does_not_exist.db"

    with pytest.raises(SystemExit) as missing_exc:
        bootstrap.main(
            ["create-department", "--name", "CS", "--code", "CS", "--building-name", "A"]
        )
    assert missing_exc.value.code == 2

    with pytest.raises(SystemExit) as both_exc:
        bootstrap.main(
            [
                "create-department",
                "--sqlite-path",
                str(db_path),
                "--database-url",
                f"sqlite:///{db_path.as_posix()}",
                "--name",
                "CS",
                "--code",
                "CS",
                "--building-name",
                "A",
            ]
        )
    assert both_exc.value.code == 2

    assert (
        bootstrap.main(
            [
                "create-department",
                "--database-url",
                "sqlite:///:memory:",
                "--name",
                "CS",
                "--code",
                "CS",
                "--building-name",
                "A",
            ]
        )
        == 1
    )

    assert (
        bootstrap.main(
            [
                "create-department",
                "--sqlite-path",
                str(missing_path),
                "--name",
                "CS",
                "--code",
                "CS",
                "--building-name",
                "A",
            ]
        )
        == 1
    )
    assert not missing_path.exists()

    assert (
        bootstrap.main(
            [
                "create-department",
                "--sqlite-path",
                str(tmp_path),
                "--name",
                "CS",
                "--code",
                "CS",
                "--building-name",
                "A",
            ]
        )
        == 1
    )


# 14. PostgreSQL password/query masking, unencoded @, dialect/port/IPv6/fragment validation
def test_format_safe_database_target_masking_and_redaction():
    masked = bootstrap.format_safe_database_target(
        "postgresql+psycopg://campus_admin:S3cr3t%21Pass@db.internal:5432/campusfix"
    )
    assert masked == "postgresql+psycopg://campus_admin:***@db.internal:5432/campusfix"
    assert "S3cr3t" not in masked
    assert "campus_admin" in masked

    legacy_masked = bootstrap.format_safe_database_target(
        "postgres://ops_user:TopSecret@pg.internal:5432/campusfix"
    )
    assert legacy_masked == "postgresql://ops_user:***@pg.internal:5432/campusfix"
    assert "TopSecret" not in legacy_masked

    ipv6_masked = bootstrap.format_safe_database_target(
        "postgresql+psycopg://ops_user:TopSecret@[::1]:5432/campusfix"
    )
    assert ipv6_masked == "postgresql+psycopg://ops_user:***@::1:5432/campusfix" or (
        ipv6_masked == "postgresql+psycopg://ops_user:***@[::1]:5432/campusfix"
    )
    assert "TopSecret" not in ipv6_masked

    query_masked = bootstrap.format_safe_database_target(
        "postgresql+psycopg://u:pw@host:5432/db?sslmode=require&password=SEC1&sslpassword=SEC2&options=SEC3&password=SEC4"
    )
    assert "u:***@host:5432/db" in query_masked
    assert "sslmode=require" in query_masked
    for secret_val in ("pw", "SEC1", "SEC2", "SEC3", "SEC4"):
        assert secret_val not in query_masked
    assert "password=REDACTED" in query_masked
    assert "sslpassword=REDACTED" in query_masked
    assert "options=REDACTED" in query_masked

    for bad_url in (
        "",
        "not-a-url",
        "://missing-scheme",
        "http://user:supersecret@example.com/db",
        "mysql://user:supersecret@db.internal:3306/campusfix",
        "mssql://user:supersecret@db.internal:1433/campusfix",
        "postgresql://user:supersecret@host:0/db",
        "postgresql://user:supersecret@host:99999/db",
        "postgresql://user:supersecret@[invalid-host/db",
        "postgresql://user:supersecret@[not-an-ip]/db",
        "postgresql+psycopg://user:p@ss@host:5432/db",
        "postgresql://user:supersecret@host:5432/db#frag",
        "sqlite:///file:foo.db?mode=rwc",
    ):
        redacted = bootstrap.format_safe_database_target(bad_url)
        assert redacted == "<redacted>", bad_url
        assert "supersecret" not in redacted
        assert "@ss" not in redacted
        with pytest.raises(bootstrap.BootstrapError):
            bootstrap.resolve_target_database_url(
                sqlite_path=None,
                database_url=bad_url,
                demo_mode=False,
            )


# 15. Reject empty, unmigrated, and 0004_upload_records databases
def test_rejects_empty_unmigrated_and_outdated_revision_dbs(tmp_path, capsys):
    empty_db = tmp_path / "empty.db"
    sqlite3.connect(empty_db).close()

    assert (
        bootstrap.main(
            [
                "create-department",
                "--sqlite-path",
                str(empty_db),
                "--name",
                "Physics",
                "--code",
                "PHY",
                "--building-name",
                "Science Block",
            ]
        )
        == 1
    )
    conn = sqlite3.connect(empty_db)
    try:
        tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        assert tables == []
    finally:
        conn.close()

    old_db = _migrate_scratch_db(tmp_path / "old_0004.db", revision="0004_upload_records")
    rc = bootstrap.main(
        [
            "create-department",
            "--sqlite-path",
            str(old_db),
            "--name",
            "Physics",
            "--code",
            "PHY",
            "--building-name",
            "Science Block",
        ]
    )
    err = capsys.readouterr().err
    assert rc == 1
    assert "0004_upload_records" in err
    assert "0006_seed_official_departments" in err


# 16. Declined confirmation aborts cleanly & demo-mode production DB guard
def test_declined_confirmation_and_demo_mode_guards(tmp_path, monkeypatch, capsys):
    db_path = _migrate_scratch_db(tmp_path / "confirm.db")
    seen_prompt = []

    def _decline(prompt=""):
        seen_prompt.append(prompt)
        return "n"

    monkeypatch.setattr("builtins.input", _decline)

    rc = bootstrap.main(
        [
            "create-department",
            "--sqlite-path",
            str(db_path),
            "--name",
            "Chemistry",
            "--code",
            "CHEM",
            "--building-name",
            "Science Block",
        ]
    )
    out = capsys.readouterr()
    assert rc == 2
    assert db_path.resolve().as_posix() in out.out
    assert seen_prompt == ["Proceed? [y/N]: "]

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            # Declined confirmation must leave only the 8 migrated departments
            assert session.query(Department).count() == 8
            assert session.query(Department).filter_by(code="CHEM").first() is None
    finally:
        engine.dispose()

    prod_named = _migrate_scratch_db(tmp_path / "campus_fix.db")
    demo_named = _migrate_scratch_db(tmp_path / "campus_fix_demo.db")
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")

    rc_prod = bootstrap.main(
        [
            "create-department",
            "--sqlite-path",
            str(prod_named),
            "--name",
            "Blocked",
            "--code",
            "BLK",
            "--building-name",
            "Block X",
        ]
    )
    assert rc_prod == 1
    assert "campus_fix.db" in capsys.readouterr().err

    monkeypatch.setattr("builtins.input", lambda _prompt="": "n")
    rc_demo = bootstrap.main(
        [
            "create-department",
            "--sqlite-path",
            str(demo_named),
            "--name",
            "Demo Dept",
            "--code",
            "DEMO",
            "--building-name",
            "Block D",
        ]
    )
    demo_out = capsys.readouterr().out
    assert rc_demo == 2
    assert "WARNING" in demo_out
    assert "campus_fix_demo.db" in demo_out


# 17. Transaction rollback on IntegrityError + no automatic startup integration + --help without SECRET_KEY
def test_integrity_error_rollback_and_no_startup_integration(tmp_path, monkeypatch):
    db_path = _migrate_scratch_db(tmp_path / "rollback.db")
    target = bootstrap.resolve_target_database_url(
        sqlite_path=db_path,
        database_url=None,
        demo_mode=False,
    )
    rolled_back = {"called": False}
    orig_commit = Session.commit
    orig_rollback = Session.rollback

    def _failing_commit(self):
        raise IntegrityError("INSERT INTO departments ...", {}, Exception("simulated constraint error"))

    def _tracking_rollback(self):
        rolled_back["called"] = True
        return orig_rollback(self)

    monkeypatch.setattr(Session, "commit", _failing_commit)
    monkeypatch.setattr(Session, "rollback", _tracking_rollback)

    with pytest.raises(bootstrap.BootstrapError) as exc_info:
        bootstrap.create_department_record(
            target,
            name="Should Rollback",
            code="RB",
            building_name="Block R",
            description=None,
        )
    assert "simulated constraint error" not in str(exc_info.value)
    assert rolled_back["called"] is True

    monkeypatch.setattr(Session, "commit", orig_commit)
    monkeypatch.setattr(Session, "rollback", orig_rollback)

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            # Rolled-back insert must leave only the 8 migrated departments
            assert session.query(Department).count() == 8
            assert session.query(Department).filter_by(code="RB").first() is None
    finally:
        engine.dispose()

    main_source = (BACKEND_DIR / "app" / "main.py").read_text(encoding="utf-8")
    assert "bootstrap" not in main_source

    env_without_secret = {
        k: v
        for k, v in os.environ.items()
        if k != "SECRET_KEY"
    }
    proc = subprocess.run(
        [sys.executable, "-m", "app.bootstrap", "--help"],
        cwd=str(BACKEND_DIR),
        env=env_without_secret,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert "create-admin" in proc.stdout
    assert "create-department" in proc.stdout


# 18. Demo guard blocks parent-directory campus_fix.db, mocked symlink resolution, and real OS symlinks
def test_demo_guard_blocks_parent_dir(tmp_path):
    nested_dir = tmp_path / "campus_fix.db"
    nested_dir.mkdir()
    nested_demo = _migrate_scratch_db(nested_dir / "campus_fix_demo.db")
    with pytest.raises(bootstrap.BootstrapError):
        bootstrap.resolve_target_database_url(
            sqlite_path=nested_demo,
            database_url=None,
            demo_mode=True,
        )


def test_demo_guard_blocks_resolved_symlink_target_mocked(tmp_path, monkeypatch):
    prod_dir = tmp_path / "prod"
    prod_dir.mkdir()
    prod_db = _migrate_scratch_db(prod_dir / "campus_fix.db")
    alias_file = _migrate_scratch_db(tmp_path / "alias_sim.db")
    orig_resolve = Path.resolve

    def _fake_resolve(self, strict=False):
        if self == alias_file:
            return prod_db
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _fake_resolve)
    with pytest.raises(bootstrap.BootstrapError):
        bootstrap.resolve_target_database_url(
            sqlite_path=alias_file,
            database_url=None,
            demo_mode=True,
        )


def test_demo_guard_blocks_real_os_symlink(tmp_path):
    prod_dir = tmp_path / "prod"
    prod_dir.mkdir()
    prod_db = _migrate_scratch_db(prod_dir / "campus_fix.db")
    link_path = tmp_path / "innocent_alias.db"
    try:
        link_path.symlink_to(prod_db)
    except OSError as exc:
        pytest.skip(
            f"Real OS symlink creation unavailable on this host ({type(exc).__name__}); "
            "resolved-path guard is verified by test_demo_guard_blocks_resolved_symlink_target_mocked."
        )

    with pytest.raises(bootstrap.BootstrapError):
        bootstrap.resolve_target_database_url(
            sqlite_path=link_path,
            database_url=None,
            demo_mode=True,
        )


# 18b. Invalid positional subcommands, empty command, and abbreviated/ambiguous flags never echo values
@pytest.mark.parametrize(
    "argv,secret_marker",
    [
        (["badsubcmd_SECRET123"], "SECRET123"),
        ([""], "invalid choice"),
        (["create-admin", "badpos_SECRET456"], "SECRET456"),
        (["create-department", "badsubcmd_SECRET789"], "SECRET789"),
        (["--", "SECRET000"], "SECRET000"),
        (
            ["create-admin", "--sqlite-path", "missing.db", "--full-name", "A", "--email", "a@b.com", "--em=ABBR_SECRET1"],
            "ABBR_SECRET1",
        ),
        (
            ["create-admin", "--sqlite-path", "missing.db", "--full-name", "A", "--email", "a@b.com", "--d=ABBR_SECRET2"],
            "ABBR_SECRET2",
        ),
        (
            ["create-admin", "--sqlite-path", "missing.db", "--full-name", "A", "--email", "a@b.com", "--full=ABBR_SECRET3"],
            "ABBR_SECRET3",
        ),
        (
            ["create-admin", "--sqlite-path", "missing.db", "--full-name", "A", "--email", "a@b.com", "--dept=ABBR_SECRET4"],
            "ABBR_SECRET4",
        ),
        (
            ["create-admin", "--sqlite-path", "missing.db", "--full-name", "A", "--email", "a@b.com", "--sq=ABBR_SECRET5"],
            "ABBR_SECRET5",
        ),
        (
            ["create-admin", "--sqlite-path", "missing.db", "--full-name", "A", "--email", "a@b.com", "--db=ABBR_SECRET6"],
            "ABBR_SECRET6",
        ),
        (
            ["create-department", "--sqlite-path", "missing.db", "--name", "N", "--code", "CS", "--building-name", "B", "--b=ABBR_SECRET7"],
            "ABBR_SECRET7",
        ),
        (
            ["create-department", "--sqlite-path", "missing.db", "--name", "N", "--code", "CS", "--building-name", "B", "--desc=ABBR_SECRET8"],
            "ABBR_SECRET8",
        ),
        (
            ["create-department", "--sqlite-path", "missing.db", "--name", "N", "--code", "CS", "--building-name", "B", "--co=ABBR_SECRET9"],
            "ABBR_SECRET9",
        ),
    ],
)
def test_invalid_subcommand_and_abbreviated_flags_do_not_echo_values(capsys, argv, secret_marker):
    with pytest.raises(SystemExit) as exc_info:
        bootstrap.main(argv)
    out = capsys.readouterr()
    assert exc_info.value.code == 2
    if secret_marker == "invalid choice":
        assert "invalid choice" in out.err
        assert "create-admin" in out.err
        assert "create-department" in out.err
    else:
        assert secret_marker not in out.out
        assert secret_marker not in out.err


def test_ambiguous_option_and_parser_fallback_omit_values(capsys):
    parser = bootstrap.build_parser()
    with pytest.raises(SystemExit) as exc_ambig:
        parser.error("ambiguous option: --d=SUPER_SECRET_OPT could match --department-code, --designation")
    assert exc_ambig.value.code == 2
    err_ambig = capsys.readouterr().err
    assert "SUPER_SECRET_OPT" not in err_ambig
    assert "ambiguous option (value omitted for safety)" in err_ambig

    with pytest.raises(SystemExit) as exc_other:
        parser.error("unexpected token parser message containing SUPER_SECRET_OTHER")
    assert exc_other.value.code == 2
    err_other = capsys.readouterr().err
    assert "SUPER_SECRET_OTHER" not in err_other
    assert "invalid CLI arguments (values omitted for safety)" in err_other


# 19. Unexpected exception sanitization in main()
def test_unexpected_exception_is_sanitized(tmp_path, monkeypatch, capsys):
    db_path = _migrate_scratch_db(tmp_path / "unexpected.db")

    def _boom(*_args, **_kwargs):
        raise RuntimeError("INTERNAL_DSN_SECRET_XYZ")

    monkeypatch.setattr(bootstrap, "verify_target_revision_and_schema", _boom)

    rc = bootstrap.main(
        [
            "create-department",
            "--sqlite-path",
            str(db_path),
            "--name",
            "Math",
            "--code",
            "MATH",
            "--building-name",
            "Block M",
        ]
    )
    out = capsys.readouterr()
    assert rc == 1
    assert "INTERNAL_DSN_SECRET_XYZ" not in out.out + out.err
    assert "Traceback" not in out.out + out.err
    assert "RuntimeError" in out.err


# 20. Zero and duplicate alembic_version rows, corrupt SQLite, and missing required tables
def test_rejects_zero_duplicate_revisions_corrupt_and_missing_tables(tmp_path, capsys):
    zero_db = _migrate_scratch_db(tmp_path / "zero_rev.db")
    conn = sqlite3.connect(zero_db)
    try:
        conn.execute("DELETE FROM alembic_version")
        conn.commit()
    finally:
        conn.close()
    assert (
        bootstrap.main(
            [
                "create-department",
                "--sqlite-path",
                str(zero_db),
                "--name",
                "Bio",
                "--code",
                "BIO",
                "--building-name",
                "Block B",
            ]
        )
        == 1
    )

    dup_db = _migrate_scratch_db(tmp_path / "dup_rev.db")
    conn = sqlite3.connect(dup_db)
    try:
        conn.execute("INSERT INTO alembic_version (version_num) VALUES ('0004_upload_records')")
        conn.commit()
    finally:
        conn.close()
    assert (
        bootstrap.main(
            [
                "create-department",
                "--sqlite-path",
                str(dup_db),
                "--name",
                "Bio",
                "--code",
                "BIO",
                "--building-name",
                "Block B",
            ]
        )
        == 1
    )

    corrupt_db = tmp_path / "corrupt.db"
    corrupt_db.write_bytes(b"definitely not a valid sqlite database file")
    rc_corrupt = bootstrap.main(
        [
            "create-department",
            "--sqlite-path",
            str(corrupt_db),
            "--name",
            "Bio",
            "--code",
            "BIO",
            "--building-name",
            "Block B",
        ]
    )
    corrupt_err = capsys.readouterr().err
    assert rc_corrupt == 1
    assert "Traceback" not in corrupt_err

    missing_tbl_db = _migrate_scratch_db(tmp_path / "missing_tbl.db")
    conn = sqlite3.connect(missing_tbl_db)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("DROP TABLE departments")
        conn.commit()
    finally:
        conn.close()
    rc_missing = bootstrap.main(
        [
            "create-department",
            "--sqlite-path",
            str(missing_tbl_db),
            "--name",
            "Bio",
            "--code",
            "BIO",
            "--building-name",
            "Block B",
        ]
    )
    missing_err = capsys.readouterr().err
    assert rc_missing == 1
    assert "departments" in missing_err


# 21. Admin rollback, SQLAlchemyError sanitization, and in-transaction revision re-check (TOCTOU)
def test_admin_rollback_sqlalchemy_sanitization_and_toctou_revision_check(tmp_path, monkeypatch):
    db_path = _migrate_scratch_db(tmp_path / "admin_rb.db")
    target = bootstrap.resolve_target_database_url(sqlite_path=db_path, database_url=None, demo_mode=False)
    rolled_back = {"count": 0}
    orig_commit = Session.commit
    orig_rollback = Session.rollback

    def _tracking_rollback(self):
        rolled_back["count"] += 1
        return orig_rollback(self)

    def _op_error_commit(self):
        raise OperationalError(
            "INSERT INTO users ...",
            {"pw": "DSN_SECRET_999"},
            Exception("DSN_SECRET_999"),
        )

    monkeypatch.setattr(Session, "commit", _op_error_commit)
    monkeypatch.setattr(Session, "rollback", _tracking_rollback)

    with pytest.raises(bootstrap.BootstrapError) as exc_admin:
        bootstrap.create_admin_account(
            target,
            full_name="Rollback Admin",
            email="rb@campus.edu",
            hashed_password=hash_password("ValidPass123"),
        )
    assert "OperationalError" in str(exc_admin.value)
    assert "DSN_SECRET_999" not in str(exc_admin.value)
    assert rolled_back["count"] >= 1

    with pytest.raises(bootstrap.BootstrapError) as exc_dept:
        bootstrap.create_department_record(
            target,
            name="Rollback Dept",
            code="RBD",
            building_name="Block R",
        )
    assert "OperationalError" in str(exc_dept.value)
    assert "DSN_SECRET_999" not in str(exc_dept.value)

    monkeypatch.setattr(Session, "commit", orig_commit)
    monkeypatch.setattr(Session, "rollback", orig_rollback)

    # Simulate TOCTOU downgrade between preflight and write transaction
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("UPDATE alembic_version SET version_num = '0004_upload_records'")
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(bootstrap.BootstrapError) as exc_toctou:
        bootstrap.create_admin_account(
            target,
            full_name="Late Admin",
            email="late@campus.edu",
            hashed_password=hash_password("ValidPass123"),
        )
    assert "0004_upload_records" in str(exc_toctou.value)

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            assert session.query(User).count() == 0
            # Rolled-back insert must leave only the 8 migrated departments
            assert session.query(Department).count() == 8
            assert session.query(Department).filter_by(code="RBD").first() is None
    finally:
        engine.dispose()


# 22. Mocked PostgreSQL read-only preflight enforces NullPool, SET TRANSACTION READ ONLY, rollback, dispose
def test_mocked_postgresql_readonly_preflight_order_and_cleanup(monkeypatch):
    events: list[str] = []

    class _FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def fetchall(self):
            return self._rows

        def fetchone(self):
            return self._rows[0] if self._rows else None

    class _FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, stmt, params=None):
            sql = str(stmt)
            events.append(sql)
            if "SET TRANSACTION READ ONLY" in sql:
                return _FakeResult([])
            if "FROM alembic_version" in sql:
                return _FakeResult([("0006_seed_official_departments",)])
            if "FROM departments" in sql:
                assert params == {"code": "CSE"}
                return _FakeResult([("CSE", "Computer Science")])
            return _FakeResult([])

        def rollback(self):
            events.append("rollback")

    class _FakeDialect:
        name = "postgresql"

    class _FakeEngine:
        dialect = _FakeDialect()

        def connect(self):
            return _FakeConn()

        def dispose(self):
            events.append("dispose")

    class _FakeInspector:
        def get_table_names(self):
            events.append("inspect_tables")
            return ["alembic_version", "departments", "users"]

    captured_kwargs = {}

    def _fake_create_engine(_url, **kwargs):
        captured_kwargs.update(kwargs)
        return _FakeEngine()

    monkeypatch.setattr(bootstrap, "create_engine", _fake_create_engine)
    monkeypatch.setattr(bootstrap, "inspect", lambda _conn: _FakeInspector())

    target = bootstrap.resolve_target_database_url(
        sqlite_path=None,
        database_url="postgresql+psycopg://ops_user:SecretPw@db.internal:5432/campusfix?sslmode=require",
        demo_mode=False,
    )
    rev, dept_display = bootstrap.verify_target_revision_and_schema(
        target,
        department_code="CSE",
    )
    assert rev == "0006_seed_official_departments"
    assert dept_display == "CSE — Computer Science"
    assert captured_kwargs.get("poolclass") is NullPool
    assert events[0] == "SET TRANSACTION READ ONLY"
    assert events.index("SET TRANSACTION READ ONLY") < events.index("inspect_tables")
    assert events.index("inspect_tables") < next(i for i, e in enumerate(events) if "alembic_version" in e)
    assert events[-2:] == ["rollback", "dispose"]


# 23. SQLite foreign-key enforcement & busy_timeout on bootstrap engine config
def test_sqlite_foreign_keys_and_busy_timeout_enforced(tmp_path):
    db_path = _migrate_scratch_db(tmp_path / "fk_check.db")
    engine = create_engine(
        f"sqlite:///{db_path.resolve().as_posix()}",
        **_build_engine_kwargs("sqlite"),
    )
    try:
        with engine.connect() as conn:
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
            assert conn.execute(text("PRAGMA busy_timeout")).scalar() == 30000
            with pytest.raises(IntegrityError):
                conn.execute(
                    text(
                        "INSERT INTO users (full_name, email, hashed_password, role, academic_department_id) "
                        "VALUES ('Bad FK', 'badfk@campus.edu', 'hash', 'ADMIN', 9999)"
                    )
                )
                conn.commit()
    finally:
        engine.dispose()


# 24. Missing and undersized SECRET_KEY fail cleanly with exit 1
@pytest.mark.parametrize("secret_value", [None, "too-short-key"])
def test_missing_and_undersized_secret_key_fail_cleanly(tmp_path, secret_value):
    db_path = _migrate_scratch_db(tmp_path / "secret_check.db")
    env = {k: v for k, v in os.environ.items() if k not in ("SECRET_KEY", "CAMPUS_FIX_DEMO")}
    env["CAMPUS_FIX_DEMO"] = "0"
    if secret_value is not None:
        env["SECRET_KEY"] = secret_value

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.bootstrap",
            "create-department",
            "--sqlite-path",
            str(db_path),
            "--name",
            "Sec Dept",
            "--code",
            "SEC",
            "--building-name",
            "Block S",
        ],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert "SECRET_KEY" in proc.stderr
    assert "Traceback" not in proc.stderr
    if secret_value:
        assert secret_value not in proc.stderr


# 25. Case-insensitive duplicate checks for legacy mixed-case email and lowercase dept code
def test_case_insensitive_legacy_duplicates_refused(tmp_path, monkeypatch):
    db_path = _migrate_scratch_db(tmp_path / "legacy_case.db")
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO departments (name, code, building_name) VALUES (?, ?, ?)",
            ("Legacy Math", "math", "Old Block"),
        )
        conn.execute(
            "INSERT INTO users (full_name, email, hashed_password, role) VALUES (?, ?, ?, ?)",
            ("Legacy User", "Legacy@Campus.EDU", hash_password("LegacyPass123"), "STUDENT"),
        )
        conn.commit()
    finally:
        conn.close()

    _mock_inputs(monkeypatch, confirm="y", passwords=["NewPass12345", "NewPass12345"])
    assert (
        bootstrap.main(
            [
                "create-department",
                "--sqlite-path",
                str(db_path),
                "--name",
                "Duplicate Math",
                "--code",
                "MATH",
                "--building-name",
                "New Block",
            ]
        )
        == 1
    )
    assert (
        bootstrap.main(
            [
                "create-admin",
                "--sqlite-path",
                str(db_path),
                "--full-name",
                "Promote Legacy",
                "--email",
                "legacy@campus.edu",
            ]
        )
        == 1
    )

    engine, session_factory = _open_scratch_session(db_path)
    try:
        with session_factory() as session:
            # 8 canonical departments from migration 0006 + legacy 'math' row
            assert session.query(Department).count() == 9
            assert session.query(Department).filter_by(code="MATH").first() is None
            math_dept = session.query(Department).filter_by(code="math").one()
            assert math_dept.name == "Legacy Math"
            user = session.query(User).one()
            assert user.role == "STUDENT"
            assert user.email == "Legacy@Campus.EDU"
    finally:
        engine.dispose()


# 26. SQLite --database-url relative path, query string, and file: URI edge cases
def test_sqlite_database_url_edge_cases(tmp_path, monkeypatch):
    db_path = _migrate_scratch_db(tmp_path / "rel_target.db")
    monkeypatch.chdir(tmp_path)

    resolved = bootstrap.resolve_target_database_url(
        sqlite_path=None,
        database_url="sqlite:///./rel_target.db",
        demo_mode=False,
    )
    assert resolved.is_sqlite is True
    assert resolved.sqlite_path == db_path.resolve()

    for bad_sqlite_url in (
        "sqlite:///./rel_target.db?mode=rwc",
        "sqlite:///file:rel_target.db",
    ):
        assert (
            bootstrap.main(
                [
                    "create-department",
                    "--database-url",
                    bad_sqlite_url,
                    "--name",
                    "Bad",
                    "--code",
                    "BAD",
                    "--building-name",
                    "Block B",
                ]
            )
            == 1
        )
