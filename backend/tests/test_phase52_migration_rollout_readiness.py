"""
Phase 52 Tests:
Alembic Migration Rollout Readiness, Read-Only Preflight Audit, Backup & Restore
Recovery Rehearsal, and Cross-Revision Upload Storage Compatibility.

All database operations execute strictly against temporary scratch SQLite databases
under pytest's tmp_path. Never touches permanent databases or backend/uploads/.
"""

import hashlib
import io
import json
from pathlib import Path
import sqlite3

from alembic import command
from alembic.config import Config
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker

from app import config as app_config
from app import main as app_main
from app import migration_preflight
from app.database import Base, DatabaseSchemaNotReadyError, get_db
from app.models.interactions import UploadRecord
from app.services.upload_service import audit_upload_storage
from tests.conftest import _auth_header

BACKEND_DIR = Path(__file__).resolve().parent.parent
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"
VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    + b"\x00" * 32
)


def _alembic_cfg(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def _sqlite_backup(src_path: Path, dst_path: Path) -> None:
    src = sqlite3.connect(f"file:{src_path.resolve().as_posix()}?mode=ro&uri=true", uri=True)
    dst = sqlite3.connect(str(dst_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _seed_representative_0003_rows(db_path: Path) -> None:
    con = sqlite3.connect(str(db_path))
    con.execute("PRAGMA foreign_keys = ON")
    con.execute(
        "INSERT INTO departments (id, name, code, building_name) "
        "VALUES (1, 'Computer Science', 'CSE', 'Block A')"
    )
    con.execute(
        "INSERT INTO users (id, full_name, email, hashed_password, role, academic_department_id) "
        "VALUES (1, 'Rehearsal Student', 'stud@rehearsal.edu', 'hash1', 'STUDENT', 1)"
    )
    con.execute(
        "INSERT INTO users (id, full_name, email, hashed_password, role, trade_specialty, academic_department_id) "
        "VALUES (2, 'Rehearsal Tech', 'tech@rehearsal.edu', 'hash2', 'TECHNICIAN', 'IT', 1)"
    )
    con.execute(
        "INSERT INTO issues (id, title, description, scope, academic_department_id, service_trade, priority, status, reported_by_user_id, assigned_technician_id, image_url, resolution_proof_url, location_room_or_block, upvotes_count, is_anonymous, is_faculty_private, is_sla_breached) "
        "VALUES (1, 'Projector Flicker', 'HDMI loose', 'DEPARTMENT_ONLY', 1, 'IT', 'HIGH', 'RESOLVED', 1, 2, '/uploads/legacy_issue.png', '/uploads/legacy_proof.png', 'Room 101', 1, 0, 0, 0)"
    )
    con.execute(
        "INSERT INTO proof_photos (id, issue_id, photo_url, photo_type, uploaded_by_user_id) "
        "VALUES (1, 1, '/uploads/legacy_proof.png', 'AFTER_FIX', 2)"
    )
    con.execute(
        "INSERT INTO comments (id, issue_id, user_id, message, is_staff_only_note) "
        "VALUES (1, 1, 2, 'HDMI port secured', 0)"
    )
    con.execute("INSERT INTO upvotes (id, issue_id, user_id) VALUES (1, 1, 1)")
    con.execute(
        "INSERT INTO broadcast_notices (id, title, message, scope, is_active, created_by_user_id) "
        "VALUES (1, 'Maintenance Window', 'Lab upgrade tonight', 'CAMPUS_WIDE', 1, 2)"
    )
    con.execute(
        "INSERT INTO suggestions (id, title, description, category, submitted_by_user_id, upvotes_count, status) "
        "VALUES (1, 'More HDMI Cables', 'Keep spares in labs', 'ACADEMIC', 1, 1, 'UNDER_REVIEW')"
    )
    con.execute("INSERT INTO suggestion_upvotes (id, suggestion_id, user_id) VALUES (1, 1, 1)")
    con.execute(
        "INSERT INTO revoked_tokens (id, jti, user_id, expires_at, revoked_at) "
        "VALUES (1, 'rehearsal-jti-001', 1, '2026-12-31 00:00:00', '2026-12-17 00:00:00')"
    )
    con.commit()
    con.close()


def test_alembic_chain_is_linear_and_matches_sqlalchemy_metadata(tmp_path):
    """Alembic has a single linear head 0006_seed_official_departments matching SQLAlchemy models."""
    head, chain = migration_preflight.get_expected_alembic_head()
    assert head == "0006_seed_official_departments"
    assert chain == [
        "0001_initial_schema",
        "0002_upvote_uniques_and_indexes",
        "0003_revoked_tokens",
        "0004_upload_records",
        "0005_notifications",
        "0006_seed_official_departments",
    ]

    scratch_db = tmp_path / "parity.db"
    command.upgrade(_alembic_cfg(scratch_db), "head")

    eng = sa.create_engine(f"sqlite:///{scratch_db.as_posix()}")
    try:
        insp = sa.inspect(eng)
        db_tables = set(insp.get_table_names()) - {"alembic_version"}
        assert db_tables == set(Base.metadata.tables.keys())
        for table_name, table_obj in Base.metadata.tables.items():
            db_cols = {c["name"] for c in insp.get_columns(table_name)}
            model_cols = {c.name for c in table_obj.columns}
            assert db_cols == model_cols, f"Column mismatch on {table_name}"
    finally:
        eng.dispose()


def test_readonly_preflight_across_0002_0003_0004_and_invalid_paths(tmp_path, capsys):
    """Preflight accurately inspects 0002, 0003, 0004, and missing/invalid paths strictly read-only."""
    # 1. Missing path must NOT create an empty file
    missing_db = tmp_path / "does_not_exist.db"
    rep_missing = migration_preflight.run_migration_preflight(missing_db)
    assert rep_missing.database_exists is False
    assert rep_missing.ready_for_current_app is False
    assert rep_missing.expected_head == "0006_seed_official_departments"
    assert not missing_db.exists()

    # 2. Directory instead of file
    dir_target = tmp_path / "dir_as_db"
    dir_target.mkdir()
    rep_dir = migration_preflight.run_migration_preflight(dir_target)
    assert rep_dir.database_exists is False
    assert rep_dir.ready_for_current_app is False
    assert "not a regular" in (rep_dir.error or "")

    # 3. Revision 0002
    db_0002 = tmp_path / "db_0002.db"
    command.upgrade(_alembic_cfg(db_0002), "0002_upvote_uniques_and_indexes")
    rep_0002 = migration_preflight.run_migration_preflight(db_0002)
    assert rep_0002.database_exists is True
    assert rep_0002.current_revision == "0002_upvote_uniques_and_indexes"
    assert rep_0002.expected_head == "0006_seed_official_departments"
    assert rep_0002.missing_migrations == [
        "0003_revoked_tokens",
        "0004_upload_records",
        "0005_notifications",
        "0006_seed_official_departments",
    ]
    assert rep_0002.sqlite_integrity == "ok"
    assert rep_0002.foreign_key_ok is True
    assert rep_0002.existing_upload_tables_available is True
    assert rep_0002.upload_records_table_available is False
    assert rep_0002.missing_app_tables == ["notifications", "revoked_tokens", "upload_records"]
    assert rep_0002.ready_for_current_app is False

    # 4. Revision 0003 (matches pre-0004 DB revision)
    db_0003 = tmp_path / "db_0003.db"
    command.upgrade(_alembic_cfg(db_0003), "0003_revoked_tokens")
    _seed_representative_0003_rows(db_0003)
    before_0003_sha = hashlib.sha256(db_0003.read_bytes()).hexdigest()

    rep_0003 = migration_preflight.run_migration_preflight(db_0003)
    assert rep_0003.current_revision == "0003_revoked_tokens"
    assert rep_0003.missing_migrations == [
        "0004_upload_records",
        "0005_notifications",
        "0006_seed_official_departments",
    ]
    assert rep_0003.sqlite_integrity == "ok"
    assert rep_0003.foreign_key_ok is True
    assert rep_0003.existing_upload_tables_available is True
    assert rep_0003.upload_records_table_available is False
    assert rep_0003.missing_app_tables == ["notifications", "upload_records"]
    assert rep_0003.ready_for_current_app is False
    # Strictly read-only: zero byte modifications
    assert hashlib.sha256(db_0003.read_bytes()).hexdigest() == before_0003_sha

    # App startup refuses unmigrated 0003 DB cleanly without creating upload_records
    eng_0003 = sa.create_engine(f"sqlite:///{db_0003.as_posix()}")
    try:
        with pytest.raises(DatabaseSchemaNotReadyError, match="upload_records"):
            app_main.prepare_database_on_startup(eng_0003)
    finally:
        eng_0003.dispose()

    # --strict CLI exits 2 when unmigrated, 0 after upgrade
    assert migration_preflight.main(["--sqlite-path", str(db_0003), "--strict", "--json"]) == 2
    out_0003 = json.loads(capsys.readouterr().out)
    assert out_0003["ready_for_current_app"] is False
    assert out_0003["missing_migrations"] == [
        "0004_upload_records",
        "0005_notifications",
        "0006_seed_official_departments",
    ]

    # 5. Revision 0004 (missing notifications table)
    db_0004 = tmp_path / "db_0004.db"
    command.upgrade(_alembic_cfg(db_0004), "0004_upload_records")
    before_0004_sha = hashlib.sha256(db_0004.read_bytes()).hexdigest()
    assert migration_preflight.main(["--sqlite-path", str(db_0004), "--strict", "--json"]) == 2
    out_0004 = json.loads(capsys.readouterr().out)
    assert out_0004["current_revision"] == "0004_upload_records"
    assert out_0004["missing_migrations"] == [
        "0005_notifications",
        "0006_seed_official_departments",
    ]
    assert out_0004["sqlite_integrity"] == "ok"
    assert out_0004["foreign_key_ok"] is True
    assert out_0004["existing_upload_tables_available"] is True
    assert out_0004["upload_records_table_available"] is True
    assert out_0004["missing_app_tables"] == ["notifications"]
    assert out_0004["ready_for_current_app"] is False
    assert hashlib.sha256(db_0004.read_bytes()).hexdigest() == before_0004_sha

    # 6. Revision 0005 (1 data migration behind head)
    db_0005 = tmp_path / "db_0005.db"
    command.upgrade(_alembic_cfg(db_0005), "0005_notifications")
    before_0005_sha = hashlib.sha256(db_0005.read_bytes()).hexdigest()
    assert migration_preflight.main(["--sqlite-path", str(db_0005), "--strict", "--json"]) == 2
    out_0005 = json.loads(capsys.readouterr().out)
    assert out_0005["current_revision"] == "0005_notifications"
    assert out_0005["missing_migrations"] == ["0006_seed_official_departments"]
    assert out_0005["sqlite_integrity"] == "ok"
    assert out_0005["foreign_key_ok"] is True
    assert out_0005["existing_upload_tables_available"] is True
    assert out_0005["upload_records_table_available"] is True
    assert out_0005["missing_app_tables"] == []
    assert out_0005["ready_for_current_app"] is False
    assert hashlib.sha256(db_0005.read_bytes()).hexdigest() == before_0005_sha

    # 7. Revision 0006 (head)
    db_0006 = tmp_path / "db_0006.db"
    command.upgrade(_alembic_cfg(db_0006), "0006_seed_official_departments")
    before_0006_sha = hashlib.sha256(db_0006.read_bytes()).hexdigest()
    assert migration_preflight.main(["--sqlite-path", str(db_0006), "--strict", "--json"]) == 0
    out_0006 = json.loads(capsys.readouterr().out)
    assert out_0006["current_revision"] == "0006_seed_official_departments"
    assert out_0006["missing_migrations"] == []
    assert out_0006["sqlite_integrity"] == "ok"
    assert out_0006["foreign_key_ok"] is True
    assert out_0006["existing_upload_tables_available"] is True
    assert out_0006["upload_records_table_available"] is True
    assert out_0006["missing_app_tables"] == []
    assert out_0006["ready_for_current_app"] is True
    assert hashlib.sha256(db_0006.read_bytes()).hexdigest() == before_0006_sha


def test_backup_upgrade_restore_recovery_and_independent_reupgrade_rehearsal(tmp_path):
    """Full Phase 52 rehearsal: source 0003 -> backup -> upgrade 0004 -> restore backup -> downgrade/reupgrade."""
    source_db = tmp_path / "rehearsal_source.db"
    backup_db = tmp_path / "rehearsal_pre_0004_backup.db"
    restored_db = tmp_path / "rehearsal_restored.db"

    # 1 & 2. Create 0003 scratch DB and populate representative records across all tables
    command.upgrade(_alembic_cfg(source_db), "0003_revoked_tokens")
    _seed_representative_0003_rows(source_db)

    # 3 & 4. Consistent SQLite backup API snapshot and preflight verification
    _sqlite_backup(source_db, backup_db)
    backup_report = migration_preflight.run_migration_preflight(backup_db)
    assert backup_report.current_revision == "0003_revoked_tokens"
    assert backup_report.sqlite_integrity == "ok"
    assert backup_report.foreign_key_ok is True

    # 5 & 6. Upgrade source DB to head (0006_seed_official_departments) and verify schema, data retention, and new metadata writes
    command.upgrade(_alembic_cfg(source_db), "head")
    upgraded_report = migration_preflight.run_migration_preflight(source_db)
    assert upgraded_report.ready_for_current_app is True

    con = sqlite3.connect(str(source_db))
    con.execute("PRAGMA foreign_keys = ON")
    assert con.execute("SELECT COUNT(*) FROM issues").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM proof_photos").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM revoked_tokens").fetchone()[0] == 1
    con.execute(
        "INSERT INTO upload_records (upload_uuid, stored_filename, original_filename, mime_type, file_size, sha256_checksum, uploaded_by_user_id, issue_id, purpose, status, created_at) "
        "VALUES ('u-52', 'new_post_upgrade.png', 'pic.png', 'image/png', 56, 'abc', 1, 1, 'ISSUE_ATTACHMENT', 'LINKED', '2026-12-17 00:00:00')"
    )
    con.commit()
    con.close()

    # Rollback test on source DB: downgrade 0004 -> 0003 preserves pre-existing rows cleanly
    command.downgrade(_alembic_cfg(source_db), "0003_revoked_tokens")
    down_report = migration_preflight.run_migration_preflight(source_db)
    assert down_report.current_revision == "0003_revoked_tokens"
    assert down_report.upload_records_table_available is False
    assert down_report.sqlite_integrity == "ok"
    assert down_report.foreign_key_ok is True

    # 7 & 8. Restore backup into a separate recovery DB and verify original 0003 state + data
    _sqlite_backup(backup_db, restored_db)
    restored_report = migration_preflight.run_migration_preflight(restored_db)
    assert restored_report.current_revision == "0003_revoked_tokens"
    assert restored_report.upload_records_table_available is False
    assert restored_report.sqlite_integrity == "ok"
    assert restored_report.foreign_key_ok is True

    con_r = sqlite3.connect(str(restored_db))
    assert con_r.execute("SELECT title FROM issues WHERE id = 1").fetchone()[0] == "Projector Flicker"
    assert con_r.execute("SELECT jti FROM revoked_tokens WHERE id = 1").fetchone()[0] == "rehearsal-jti-001"
    con_r.close()

    # 9. Verify restored recovery DB independently upgrades to head cleanly
    command.upgrade(_alembic_cfg(restored_db), "head")
    final_restored_report = migration_preflight.run_migration_preflight(restored_db)
    assert final_restored_report.ready_for_current_app is True


def test_upload_compatibility_before_and_after_0004_migration_in_temp_dirs(tmp_path, monkeypatch):
    """Legacy files remain intact without guessed ownership across 0003 -> 0004, while new uploads track metadata."""
    from fastapi.testclient import TestClient

    rehearsal_db = tmp_path / "upload_compat.db"
    rehearsal_uploads = tmp_path / "rehearsal_uploads"
    rehearsal_uploads.mkdir()

    legacy_issue_file = rehearsal_uploads / "legacy_issue.png"
    legacy_proof_file = rehearsal_uploads / "legacy_proof.png"
    legacy_24b_artifact = rehearsal_uploads / "historical_24b.png"
    legacy_issue_file.write_bytes(VALID_PNG_BYTES)
    legacy_proof_file.write_bytes(VALID_PNG_BYTES)
    legacy_24b_artifact.write_bytes(VALID_PNG_BYTES[:24])

    before_hashes = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in rehearsal_uploads.iterdir()
    }

    # Pre-migration (0003): legacy references & artifacts audited cleanly
    command.upgrade(_alembic_cfg(rehearsal_db), "0003_revoked_tokens")
    _seed_representative_0003_rows(rehearsal_db)

    eng_0003 = sa.create_engine(
        f"sqlite:///{rehearsal_db.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Sess_0003 = sessionmaker(autocommit=False, autoflush=False, bind=eng_0003)
    with Sess_0003() as s3:
        rep3 = audit_upload_storage(s3, rehearsal_uploads)
        assert rep3.total_disk_files == 3
        assert rep3.tracked_count == 0
        assert rep3.untracked_count == 3
        assert {r.filename for r in rep3.referenced_existing} == {"legacy_issue.png", "legacy_proof.png"}
        assert [u.filename for u in rep3.unreferenced_files] == ["historical_24b.png"]
    eng_0003.dispose()

    # Post-migration (head 0005): zero files moved/renamed, zero guessed ownership, legacy downloads still work
    command.upgrade(_alembic_cfg(rehearsal_db), "head")
    assert {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in rehearsal_uploads.iterdir()
    } == before_hashes

    eng_0004 = sa.create_engine(
        f"sqlite:///{rehearsal_db.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Sess_0004 = sessionmaker(autocommit=False, autoflush=False, bind=eng_0004)
    monkeypatch.setattr(app_config, "UPLOAD_DIR", rehearsal_uploads)
    monkeypatch.setattr(app_main, "UPLOAD_DIR", rehearsal_uploads)

    with Sess_0004() as s4:
        assert s4.query(UploadRecord).count() == 0  # No guessed UploadRecord rows created
        rep4_pre = audit_upload_storage(s4, rehearsal_uploads)
        assert rep4_pre.tracked_count == 0
        assert rep4_pre.untracked_count == 3

        # Legacy files continue serving to authorized users + new tracked upload succeeds
        from app.models.user import User

        student_user = s4.query(User).filter(User.id == 1).first()
        app_main.app.dependency_overrides[get_db] = lambda: s4
        try:
            with TestClient(app_main.app) as c:
                assert c.get("/uploads/legacy_issue.png", headers=_auth_header(student_user)).status_code == 200
                assert c.get("/uploads/legacy_proof.png", headers=_auth_header(student_user)).status_code == 200
                assert c.get("/uploads/historical_24b.png", headers=_auth_header(student_user)).status_code == 403

                new_up = c.post(
                    "/api/v1/uploads",
                    files={"file": ("post_0004.png", io.BytesIO(VALID_PNG_BYTES), "image/png")},
                    headers=_auth_header(student_user),
                )
                assert new_up.status_code == 200
        finally:
            app_main.app.dependency_overrides.clear()

        rep4_post = audit_upload_storage(s4, rehearsal_uploads)
        assert rep4_post.total_disk_files == 4
        assert rep4_post.tracked_count == 1
        assert rep4_post.untracked_count == 3
    eng_0004.dispose()
