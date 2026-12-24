"""
Phase 41 Regression Tests:
Verify SQLite PRAGMA foreign_keys=ON enforcement on every newly created
SQLAlchemy DBAPI connection, rejection of invalid foreign keys, rollback
on integrity violations, and no-op on non-SQLite connections.
"""

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.database import Base, _enable_sqlite_foreign_keys
from app.models.department import Department
from app.models.issue import Issue
from app.models.user import User


def test_new_and_second_sqlite_connections_enable_foreign_keys(tmp_path):
    """Every newly created SQLite connection returns PRAGMA foreign_keys = 1."""
    db_file = tmp_path / "fk_pool_test.db"
    eng = sa.create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
    try:
        with eng.connect() as conn1:
            assert conn1.execute(sa.text("PRAGMA foreign_keys")).scalar() == 1

        with eng.connect() as conn2:
            assert conn2.execute(sa.text("PRAGMA foreign_keys")).scalar() == 1

        # Also check concurrent pooled connections on a standard pooled engine
        pooled = sa.create_engine(
            f"sqlite:///{db_file.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        try:
            with pooled.connect() as p1, pooled.connect() as p2:
                assert p1.execute(sa.text("PRAGMA foreign_keys")).scalar() == 1
                assert p2.execute(sa.text("PRAGMA foreign_keys")).scalar() == 1
        finally:
            pooled.dispose()
    finally:
        eng.dispose()


def test_invalid_foreign_key_rejected_valid_succeeds_and_rollback_clean(tmp_path):
    """Invalid FKs raise IntegrityError, rollback cleanly leaves DB intact, and valid inserts succeed."""
    db_file = tmp_path / "fk_enforcement.db"
    eng = sa.create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    try:
        # 1. Valid parent-child insert succeeds
        with Session() as s:
            dept = Department(name="Electrical Eng", code="EE", building_name="Block E")
            s.add(dept)
            s.flush()
            user = User(
                full_name="Valid Student",
                email="valid@fk.test",
                hashed_password="hash",
                role="STUDENT",
                academic_department_id=dept.id,
            )
            s.add(user)
            s.flush()
            issue = Issue(
                title="Switch Fault",
                description="Broken switch",
                scope="DEPARTMENT_ONLY",
                academic_department_id=dept.id,
                service_trade="ELECTRICAL",
                priority="MEDIUM",
                status="SUBMITTED",
                reported_by_user_id=user.id,
                location_room_or_block="E-101",
            )
            s.add(issue)
            s.commit()
            valid_dept_id = dept.id

        # 2. Invalid FK in transaction fails and rolls back cleanly (including prior uncommitted row)
        with Session() as s:
            extra_dept = Department(name="Should Rollback", code="RB", building_name="Block R")
            s.add(extra_dept)
            bad_user = User(
                full_name="Orphan User",
                email="orphan@fk.test",
                hashed_password="hash",
                role="STUDENT",
                academic_department_id=999999,
            )
            s.add(bad_user)
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

        with Session() as s:
            assert s.query(Department).filter(Department.code == "RB").first() is None
            assert s.query(User).filter(User.email == "orphan@fk.test").first() is None
            assert s.query(Department).filter(Department.id == valid_dept_id).first() is not None
            assert s.query(User).filter(User.email == "valid@fk.test").first() is not None
            assert s.query(Issue).count() == 1
    finally:
        eng.dispose()


def test_non_sqlite_connection_does_not_execute_sqlite_pragma():
    """Non-SQLite DBAPI connections must never receive SQLite-specific PRAGMA statements."""
    executed = []

    class FakeNonSqliteConn:
        def cursor(self):
            executed.append("cursor")
            raise AssertionError("Non-SQLite connection should not open cursor for PRAGMA")

    _enable_sqlite_foreign_keys(FakeNonSqliteConn(), None)
    assert executed == []


def test_app_engine_and_conftest_session_enforce_foreign_keys(db):
    """Both app.database.SessionLocal and the shared test fixture operate with PRAGMA foreign_keys = 1."""
    from app.database import SessionLocal, engine as app_engine

    assert sa.event.contains(sa.Engine, "connect", _enable_sqlite_foreign_keys) is True
    assert db.execute(sa.text("PRAGMA foreign_keys")).scalar() == 1
    if app_engine.dialect.name == "sqlite":
        with SessionLocal() as app_sess:
            assert app_sess.execute(sa.text("PRAGMA foreign_keys")).scalar() == 1
