"""
Phase 19 Scratch Database Tests for Alembic Migration Infrastructure.

All tests run strictly against temporary scratch SQLite databases inside pytest's
tmp_path directory using synthetic test records only. Neither permanent database
(campus_fix.db or campus_fix_demo.db) is ever touched.
"""

import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError


BACKEND_DIR = Path(__file__).resolve().parent.parent
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


def _scratch_alembic_config(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def test_alembic_refuses_implicit_permanent_db_during_pytest(monkeypatch):
    """Safety guard must prevent Alembic tests from ever falling back to permanent DBs."""
    monkeypatch.delenv("ALEMBIC_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("sqlalchemy.url", "")

    with pytest.raises(RuntimeError, match="SAFETY ERROR"):
        command.current(cfg)


def test_scratch_full_alembic_upgrade_constraints_downgrade_and_reupgrade(tmp_path):
    """
    Verify on a scratch SQLite DB:
    1. 0001 baseline creates the 9 pre-Phase-11 tables cleanly
    2. Synthetic pre-upgrade records are preserved across upgrade to head
    3. Both uq_upvote_issue_user and uq_suggestion_upvote_user enforce uniqueness
    4. Multi-user same-issue and same-user multi-issue votes succeed (issues & suggestions)
    5. Foreign-key metadata, PRAGMA foreign_key_check, and PRAGMA integrity_check remain valid
    6. Downgrade cleanly removes 0002 constraints & indexes while keeping data
    7. Re-upgrade restores constraints & indexes cleanly
    """
    scratch_db = tmp_path / "scratch_migration.db"
    cfg = _scratch_alembic_config(scratch_db)

    # 1. Create baseline 0001_initial_schema (pre-Phase-11)
    command.upgrade(cfg, "0001_initial_schema")

    con = sqlite3.connect(str(scratch_db))
    con.execute("PRAGMA foreign_keys = ON")
    tables = {
        row[0]
        for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
        ).fetchall()
    }
    assert tables == {
        "departments",
        "users",
        "issues",
        "proof_photos",
        "comments",
        "upvotes",
        "broadcast_notices",
        "suggestions",
        "suggestion_upvotes",
    }

    # Seed synthetic pre-upgrade records
    con.execute(
        "INSERT INTO departments (id, name, code, building_name) VALUES (1, 'Synthetic Eng', 'SYNE', 'Block S')"
    )
    con.execute(
        "INSERT INTO users (id, full_name, email, hashed_password, role, academic_department_id) "
        "VALUES (1, 'Synth User 1', 's1@test.local', 'hash1', 'STUDENT', 1)"
    )
    con.execute(
        "INSERT INTO users (id, full_name, email, hashed_password, role, academic_department_id) "
        "VALUES (2, 'Synth User 2', 's2@test.local', 'hash2', 'STUDENT', 1)"
    )
    con.execute(
        "INSERT INTO issues (id, title, description, scope, academic_department_id, service_trade, priority, status, reported_by_user_id, location_room_or_block, upvotes_count) "
        "VALUES (1, 'Synth Issue 1', 'Desc 1', 'DEPARTMENT_ONLY', 1, 'IT', 'MEDIUM', 'SUBMITTED', 1, 'Room 1', 1)"
    )
    con.execute(
        "INSERT INTO issues (id, title, description, scope, academic_department_id, service_trade, priority, status, reported_by_user_id, location_room_or_block, upvotes_count) "
        "VALUES (2, 'Synth Issue 2', 'Desc 2', 'DEPARTMENT_ONLY', 1, 'PLUMBING', 'HIGH', 'SUBMITTED', 2, 'Room 2', 0)"
    )
    con.execute(
        "INSERT INTO comments (id, issue_id, user_id, message, is_staff_only_note) VALUES (1, 1, 1, 'Synth comment', 0)"
    )
    con.execute(
        "INSERT INTO proof_photos (id, issue_id, photo_url, photo_type, uploaded_by_user_id) "
        "VALUES (1, 1, '/uploads/synth.png', 'AFTER_FIX', 1)"
    )
    con.execute("INSERT INTO upvotes (id, issue_id, user_id) VALUES (1, 1, 1)")
    con.execute(
        "INSERT INTO suggestions (id, title, description, category, submitted_by_user_id, upvotes_count, status) "
        "VALUES (1, 'Synth Sugg 1', 'Sugg desc 1', 'GENERAL', 1, 1, 'UNDER_REVIEW')"
    )
    con.execute(
        "INSERT INTO suggestions (id, title, description, category, submitted_by_user_id, upvotes_count, status) "
        "VALUES (2, 'Synth Sugg 2', 'Sugg desc 2', 'ACADEMIC', 2, 0, 'UNDER_REVIEW')"
    )
    con.execute("INSERT INTO suggestion_upvotes (id, suggestion_id, user_id) VALUES (1, 1, 1)")
    con.execute(
        "INSERT INTO broadcast_notices (id, title, message, scope, is_active, created_by_user_id) "
        "VALUES (1, 'Synth Notice', 'Msg', 'CAMPUS_WIDE', 1, 1)"
    )
    con.commit()
    con.close()

    # 2. Upgrade to head (0002_upvote_uniques_and_indexes)
    command.upgrade(cfg, "head")

    engine = sa.create_engine(f"sqlite:///{scratch_db.as_posix()}")
    insp = sa.inspect(engine)

    upvote_uqs = {uq["name"]: uq["column_names"] for uq in insp.get_unique_constraints("upvotes")}
    assert upvote_uqs.get("uq_upvote_issue_user") == ["issue_id", "user_id"]

    sugg_uqs = {uq["name"]: uq["column_names"] for uq in insp.get_unique_constraints("suggestion_upvotes")}
    assert sugg_uqs.get("uq_suggestion_upvote_user") == ["suggestion_id", "user_id"]

    issue_indexes = {ix["name"] for ix in insp.get_indexes("issues")}
    assert {
        "ix_issues_academic_department_id",
        "ix_issues_status",
        "ix_issues_assigned_technician_id",
    }.issubset(issue_indexes)
    assert "ix_comments_issue_id" in {ix["name"] for ix in insp.get_indexes("comments")}
    assert "ix_proof_photos_issue_id" in {ix["name"] for ix in insp.get_indexes("proof_photos")}

    # Verify synthetic records survived, foreign keys intact, integrity OK, and constraints work
    with engine.connect() as conn:
        conn.execute(sa.text("PRAGMA foreign_keys = ON"))
        assert conn.execute(sa.text("PRAGMA integrity_check")).fetchone() == ("ok",)
        assert conn.execute(sa.text("PRAGMA foreign_key_check")).fetchall() == []
        assert conn.execute(sa.text("SELECT COUNT(*) FROM upvotes")).scalar() == 1
        assert conn.execute(sa.text("SELECT COUNT(*) FROM suggestion_upvotes")).scalar() == 1
        assert conn.execute(sa.text("SELECT COUNT(*) FROM issues")).scalar() == 2

        # Duplicate issue upvote (1, 1) must raise IntegrityError
        with pytest.raises(IntegrityError):
            conn.execute(sa.text("INSERT INTO upvotes (issue_id, user_id) VALUES (1, 1)"))
        conn.rollback()

        # Different user on same issue succeeds; same user on different issue succeeds
        conn.execute(sa.text("INSERT INTO upvotes (issue_id, user_id) VALUES (1, 2)"))
        conn.execute(sa.text("INSERT INTO upvotes (issue_id, user_id) VALUES (2, 1)"))
        conn.commit()
        assert conn.execute(sa.text("SELECT COUNT(*) FROM upvotes")).scalar() == 3

        # Duplicate suggestion upvote (1, 1) must raise IntegrityError
        with pytest.raises(IntegrityError):
            conn.execute(sa.text("INSERT INTO suggestion_upvotes (suggestion_id, user_id) VALUES (1, 1)"))
        conn.rollback()

        # Different user on same suggestion and same user on different suggestion succeed
        conn.execute(sa.text("INSERT INTO suggestion_upvotes (suggestion_id, user_id) VALUES (1, 2)"))
        conn.execute(sa.text("INSERT INTO suggestion_upvotes (suggestion_id, user_id) VALUES (2, 1)"))
        conn.commit()
        assert conn.execute(sa.text("SELECT COUNT(*) FROM suggestion_upvotes")).scalar() == 3

        # Foreign keys remain enforced when PRAGMA foreign_keys = ON
        upvote_fks = {(tuple(fk["constrained_columns"]), fk["referred_table"]) for fk in insp.get_foreign_keys("upvotes")}
        assert (("issue_id",), "issues") in upvote_fks
        assert (("user_id",), "users") in upvote_fks

        sugg_fks = {
            (tuple(fk["constrained_columns"]), fk["referred_table"])
            for fk in insp.get_foreign_keys("suggestion_upvotes")
        }
        assert (("suggestion_id",), "suggestions") in sugg_fks
        assert (("user_id",), "users") in sugg_fks

    engine.dispose()

    # 3. Downgrade to 0001_initial_schema (delete extra votes first? No — dropping unique allows existing rows!)
    command.downgrade(cfg, "0001_initial_schema")

    engine_down = sa.create_engine(f"sqlite:///{scratch_db.as_posix()}")
    insp_down = sa.inspect(engine_down)
    assert "uq_upvote_issue_user" not in {uq["name"] for uq in insp_down.get_unique_constraints("upvotes")}
    assert "uq_suggestion_upvote_user" not in {
        uq["name"] for uq in insp_down.get_unique_constraints("suggestion_upvotes")
    }
    assert "ix_issues_status" not in {ix["name"] for ix in insp_down.get_indexes("issues")}
    with engine_down.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM upvotes")).scalar() == 3
        assert conn.execute(sa.text("SELECT COUNT(*) FROM suggestion_upvotes")).scalar() == 3
        assert conn.execute(sa.text("PRAGMA integrity_check")).fetchone() == ("ok",)
    engine_down.dispose()

    # 4. Re-upgrade to head succeeds cleanly with surviving valid rows
    command.upgrade(cfg, "head")
    engine_reup = sa.create_engine(f"sqlite:///{scratch_db.as_posix()}")
    insp_reup = sa.inspect(engine_reup)
    assert "uq_upvote_issue_user" in {uq["name"] for uq in insp_reup.get_unique_constraints("upvotes")}
    assert "uq_suggestion_upvote_user" in {
        uq["name"] for uq in insp_reup.get_unique_constraints("suggestion_upvotes")
    }
    with engine_reup.connect() as conn:
        assert conn.execute(sa.text("PRAGMA integrity_check")).fetchone() == ("ok",)
        assert conn.execute(sa.text("PRAGMA foreign_key_check")).fetchall() == []
    engine_reup.dispose()
