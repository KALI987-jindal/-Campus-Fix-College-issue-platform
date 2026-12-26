"""
Scratch SQLite & PostgreSQL-dialect compilation tests for Alembic migration
`0006_seed_official_departments`.

All execution tests run strictly against temporary SQLite databases inside pytest's
tmp_path directory. Neither permanent database nor production PostgreSQL is touched.
"""

import importlib.util
from pathlib import Path
import sqlite3

from alembic import command
from alembic.config import Config
from sqlalchemy.dialects import postgresql

BACKEND_DIR = Path(__file__).resolve().parent.parent
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"
MIGRATION_0006_PATH = BACKEND_DIR / "alembic" / "versions" / "0006_seed_official_departments.py"
EXPECTED_CODES = {"ENG", "LAW", "DENT", "PHYSIO", "SCI", "PG", "PHD", "CENTRAL"}


def _scratch_cfg(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def _load_0006_module():
    spec = importlib.util.spec_from_file_location("mig_0006", MIGRATION_0006_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_0006_empty_db_seeds_all_eight_official_departments(tmp_path):
    db_path = tmp_path / "empty_0006.db"
    cfg = _scratch_cfg(db_path)

    command.upgrade(cfg, "0005_notifications")
    con = sqlite3.connect(str(db_path))
    assert con.execute("SELECT COUNT(*) FROM departments").fetchone()[0] == 0
    con.close()

    command.upgrade(cfg, "head")

    con = sqlite3.connect(str(db_path))
    try:
        revs = [r[0] for r in con.execute("SELECT version_num FROM alembic_version").fetchall()]
        assert revs == ["0006_seed_official_departments"]

        rows = con.execute("SELECT id, name, code, building_name, description FROM departments").fetchall()
        assert len(rows) == 8
        assert {r[2] for r in rows} == EXPECTED_CODES
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        # Ensure no users, issues, suggestions, or broadcasts were created
        for table in ("users", "issues", "suggestions", "broadcast_notices"):
            assert con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] == 0
    finally:
        con.close()


def test_0006_partial_db_preserves_existing_ids_values_and_relationships(tmp_path):
    db_path = tmp_path / "partial_0006.db"
    cfg = _scratch_cfg(db_path)

    command.upgrade(cfg, "0005_notifications")
    con = sqlite3.connect(str(db_path))
    con.execute("PRAGMA foreign_keys = ON")
    con.execute(
        "INSERT INTO departments (id, name, code, building_name, description) "
        "VALUES (42, 'Custom Engineering Name', 'ENG', 'Custom Block 99', 'Keep verbatim')"
    )
    con.execute(
        "INSERT INTO users (id, full_name, email, hashed_password, role, academic_department_id) "
        "VALUES (7, 'Real Student', 'real@campus.edu', 'hash', 'STUDENT', 42)"
    )
    con.execute(
        "INSERT INTO issues (id, title, description, scope, academic_department_id, service_trade, priority, status, reported_by_user_id, location_room_or_block, upvotes_count) "
        "VALUES (9, 'Existing Ticket', 'Desc', 'DEPARTMENT_ONLY', 42, 'IT', 'MEDIUM', 'SUBMITTED', 7, 'R101', 0)"
    )
    con.commit()
    con.close()

    command.upgrade(cfg, "head")

    con = sqlite3.connect(str(db_path))
    try:
        eng_row = con.execute(
            "SELECT id, name, code, building_name, description FROM departments WHERE code = 'ENG'"
        ).fetchone()
        assert eng_row == (42, "Custom Engineering Name", "ENG", "Custom Block 99", "Keep verbatim")

        codes = {r[0] for r in con.execute("SELECT code FROM departments").fetchall()}
        assert codes == EXPECTED_CODES
        assert con.execute("SELECT COUNT(*) FROM departments").fetchone()[0] == 8

        # FK links remain untouched
        assert con.execute("SELECT academic_department_id FROM users WHERE id = 7").fetchone()[0] == 42
        assert con.execute("SELECT academic_department_id FROM issues WHERE id = 9").fetchone()[0] == 42
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        con.close()


def test_0006_case_variant_code_and_extra_custom_department_safe(tmp_path):
    db_path = tmp_path / "case_variant_0006.db"
    cfg = _scratch_cfg(db_path)

    command.upgrade(cfg, "0005_notifications")
    con = sqlite3.connect(str(db_path))
    con.execute(
        "INSERT INTO departments (id, name, code, building_name, description) "
        "VALUES (10, 'Lowercase Eng', 'eng', 'Legacy Block', 'Legacy')"
    )
    con.execute(
        "INSERT INTO departments (id, name, code, building_name, description) "
        "VALUES (11, 'School of Management', 'MGMT', 'Block M', 'Custom')"
    )
    con.commit()
    con.close()

    command.upgrade(cfg, "head")

    con = sqlite3.connect(str(db_path))
    try:
        rows = con.execute("SELECT id, code, name FROM departments ORDER BY id").fetchall()
        upper_codes = [r[1].upper() for r in rows]
        assert len(upper_codes) == len(set(upper_codes)), f"Duplicate codes found: {rows}"
        assert set(upper_codes) == EXPECTED_CODES | {"MGMT"}
        assert (10, "eng", "Lowercase Eng") in rows
        assert (11, "MGMT", "School of Management") in rows
    finally:
        con.close()


def test_0006_already_populated_downgrade_non_destructive_and_idempotent_reupgrade(tmp_path):
    db_path = tmp_path / "idempotent_0006.db"
    cfg = _scratch_cfg(db_path)

    command.upgrade(cfg, "head")
    con = sqlite3.connect(str(db_path))
    snapshot_before = con.execute(
        "SELECT id, name, code, building_name, description FROM departments ORDER BY id"
    ).fetchall()
    con.close()
    assert len(snapshot_before) == 8

    # Downgrade must NOT delete or alter department records
    command.downgrade(cfg, "0005_notifications")
    con = sqlite3.connect(str(db_path))
    revs_after_down = [r[0] for r in con.execute("SELECT version_num FROM alembic_version").fetchall()]
    snapshot_after_down = con.execute(
        "SELECT id, name, code, building_name, description FROM departments ORDER BY id"
    ).fetchall()
    con.close()
    assert revs_after_down == ["0005_notifications"]
    assert snapshot_after_down == snapshot_before

    # Re-upgrade must insert 0 duplicates and preserve every ID and value
    command.upgrade(cfg, "head")
    con = sqlite3.connect(str(db_path))
    snapshot_after_reup = con.execute(
        "SELECT id, name, code, building_name, description FROM departments ORDER BY id"
    ).fetchall()
    con.close()
    assert snapshot_after_reup == snapshot_before


def test_0006_compiles_postgresql_on_conflict_do_nothing_without_explicit_id():
    mig = _load_0006_module()
    assert len(mig.OFFICIAL_DEPARTMENTS) == 8
    assert {d["code"] for d in mig.OFFICIAL_DEPARTMENTS} == EXPECTED_CODES

    pg_dialect = postgresql.dialect()
    for dept in mig.OFFICIAL_DEPARTMENTS:
        stmt = mig.build_insert_statement("postgresql", dept)
        compiled = str(stmt.compile(dialect=pg_dialect, compile_kwargs={"literal_binds": True}))
        assert "INSERT INTO departments" in compiled
        assert "(id," not in compiled.lower()
        assert "ON CONFLICT (code) DO NOTHING" in compiled
