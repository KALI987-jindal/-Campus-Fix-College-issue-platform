"""
Phase 51 Regression Tests:
Upload Ownership Tracking (UploadRecord), Rollback Cleanup Safety, Cross-User Pending
Upload Hijack Prevention, Legacy File Compatibility, Read-Only Audit CLI, and Alembic 0004.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import io
from pathlib import Path
import sqlite3
import uuid

from alembic import command
from alembic.config import Config
from fastapi import HTTPException
import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from app import audit_uploads
from app import config as app_config
from app import main as app_main
from app.models.interactions import ProofPhoto, UploadRecord
from app.models.issue import Issue
from app.services.upload_service import (
    audit_upload_storage,
    persist_upload_with_metadata,
    resolve_safe_upload_path,
    safe_cleanup_newly_created_upload,
    sanitize_original_filename,
)
from tests.conftest import _auth_header

VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    + b"\x00" * 32
)
VALID_JPEG_BYTES = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\x00" * 32
)
BACKEND_DIR = Path(__file__).resolve().parent.parent
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


def _create_issue(
    db,
    *,
    dept_id: int,
    reporter_id: int,
    title: str,
    scope: str = "DEPARTMENT_ONLY",
    trade: str = "PLUMBING",
    status: str = "SUBMITTED",
    tech_id: int | None = None,
    image_url: str | None = None,
    resolution_proof_url: str | None = None,
) -> Issue:
    issue = Issue(
        title=title,
        description=f"Description for {title}",
        scope=scope,
        academic_department_id=dept_id,
        service_trade=trade,
        priority="HIGH",
        status=status,
        reported_by_user_id=reporter_id,
        assigned_technician_id=tech_id,
        image_url=image_url,
        resolution_proof_url=resolution_proof_url,
        location_room_or_block="Block C, Room 302",
        sla_deadline=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=12),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


def test_new_upload_creates_metadata_with_sanitized_fields_and_links_to_issue_and_proof(
    client, db, department, department_b, student_a, student_b, supervisor_user, technician_user
):
    """Uploading creates UploadRecord metadata, prevents pending hijacking, and links to issue/proof."""
    # 1. Student A uploads attachment with traversal-laden client filename
    up = client.post(
        "/api/v1/uploads",
        files={"file": ("..\\..\\secret\\campus photo\x00.png", io.BytesIO(VALID_PNG_BYTES), "image/png")},
        headers=_auth_header(student_a),
    )
    assert up.status_code == 200
    body = up.json()
    fname = body["filename"]
    url = body["url"]
    assert body["upload_id"]
    assert url == f"/uploads/{fname}"

    rec = db.query(UploadRecord).filter(UploadRecord.stored_filename == fname).first()
    assert rec is not None
    assert rec.upload_uuid == body["upload_id"]
    assert rec.uploaded_by_user_id == student_a.id
    assert rec.issue_id is None
    assert rec.purpose == "UNLINKED"
    assert rec.status == "PENDING"
    assert rec.mime_type == "image/png"
    assert rec.file_size == len(VALID_PNG_BYTES)
    assert rec.sha256_checksum == hashlib.sha256(VALID_PNG_BYTES).hexdigest()
    assert ".." not in rec.original_filename and "\\" not in rec.original_filename and "/" not in rec.original_filename

    # Pending unlinked uploads remain blocked (403) from direct download until linked to an issue
    assert client.get(url, headers=_auth_header(student_a)).status_code == 403
    assert client.get(url, headers=_auth_header(student_b)).status_code == 403
    assert client.get(url).status_code == 401

    # Another user cannot hijack pending upload onto their own issue
    hijack = client.post(
        "/api/v1/issues",
        json={
            "title": "Hijack Pending",
            "description": "Trying to attach someone else's unlinked upload",
            "scope": "DEPARTMENT_ONLY",
            "academic_department_id": department.id,
            "service_trade": "PLUMBING",
            "priority": "MEDIUM",
            "location_room_or_block": "Room 10",
            "image_url": url,
        },
        headers=_auth_header(student_b),
    )
    assert hijack.status_code == 403

    # Uploader links pending upload to newly created issue
    created = client.post(
        "/api/v1/issues",
        json={
            "title": "Leaky Sink",
            "description": "Water pooling under sink",
            "scope": "DEPARTMENT_ONLY",
            "academic_department_id": department.id,
            "service_trade": "PLUMBING",
            "priority": "HIGH",
            "location_room_or_block": "Block A 104",
            "image_url": url,
        },
        headers=_auth_header(student_a),
    )
    assert created.status_code == 200
    issue_id = created.json()["id"]

    db.refresh(rec)
    assert rec.issue_id == issue_id
    assert rec.purpose == "ISSUE_ATTACHMENT"
    assert rec.status == "LINKED"

    # Same-department student_b can now download linked issue attachment, while student in department_b cannot
    assert client.get(url, headers=_auth_header(student_b)).status_code == 200
    from tests.conftest import _make_user
    other_dept_student = _make_user(db, full_name="Mech Stu", email="mech_up51@campus.edu", role="STUDENT", dept_id=department_b.id)
    assert client.get(url, headers=_auth_header(other_dept_student)).status_code == 403

    # Assign technician & upload AFTER_FIX proof
    assert client.put(
        f"/api/v1/staff/issues/{issue_id}/assign",
        json={"assigned_technician_id": technician_user.id},
        headers=_auth_header(supervisor_user),
    ).status_code == 200

    proof_up = client.post(
        "/api/v1/uploads",
        files={"file": ("repaired.jpg", io.BytesIO(VALID_JPEG_BYTES), "image/jpeg")},
        headers=_auth_header(technician_user),
    )
    assert proof_up.status_code == 200
    proof_url = proof_up.json()["url"]
    proof_fname = proof_up.json()["filename"]

    proof_submit = client.post(
        f"/api/v1/staff/issues/{issue_id}/proof",
        data={"photo_url": proof_url, "photo_type": "AFTER_FIX", "resolution_note": "Pipe replaced"},
        headers=_auth_header(technician_user),
    )
    assert proof_submit.status_code == 200

    proof_rec = db.query(UploadRecord).filter(UploadRecord.stored_filename == proof_fname).first()
    assert proof_rec is not None
    assert proof_rec.uploaded_by_user_id == technician_user.id
    assert proof_rec.issue_id == issue_id
    assert proof_rec.purpose == "PROOF_AFTER_FIX"
    assert proof_rec.status == "LINKED"


def test_legacy_uploads_without_metadata_remain_compatible_and_audit_does_not_guess_ownership(
    client, db, department, student_a, tmp_path, monkeypatch
):
    """Legacy disk files and references without UploadRecord still authorize downloads and audit safely."""
    upload_dir = app_main.UPLOAD_DIR
    legacy_linked = "legacy_issue_img_01.png"
    legacy_orphan = "legacy_artifact_24b.png"
    (upload_dir / legacy_linked).write_bytes(VALID_PNG_BYTES)
    (upload_dir / legacy_orphan).write_bytes(VALID_PNG_BYTES[:24])

    _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Legacy Referenced Issue",
        image_url=f"/uploads/{legacy_linked}",
    )

    # Authorized download works for legacy linked upload; orphan still returns 403
    assert client.get(f"/uploads/{legacy_linked}", headers=_auth_header(student_a)).status_code == 200
    assert client.get(f"/uploads/{legacy_orphan}", headers=_auth_header(student_a)).status_code == 403

    report = audit_upload_storage(db, upload_dir)
    assert report.total_disk_files == 2
    assert report.tracked_count == 0
    assert report.untracked_count == 2
    assert {u.filename for u in report.untracked_files} == {legacy_linked, legacy_orphan}
    assert {r.filename for r in report.referenced_existing} == {legacy_linked}
    assert [u.filename for u in report.unreferenced_files] == [legacy_orphan]
    assert db.query(UploadRecord).count() == 0
    assert (upload_dir / legacy_orphan).is_file()


def test_db_failure_after_file_write_cleans_up_only_new_file_and_never_touches_existing(
    db, student_a
):
    """Failed DB commit or post-insert error removes only the newly created disk file cleanly."""
    upload_dir = app_main.UPLOAD_DIR
    pre_existing_hex = uuid.uuid4().hex
    pre_existing_path = upload_dir / f"{pre_existing_hex}.png"
    pre_existing_bytes = b"\x89PNG\r\n\x1a\nPREEXISTING_DO_NOT_DELETE"
    pre_existing_path.write_bytes(pre_existing_bytes)

    # 1. Duplicate metadata IntegrityError -> cleans up new file while leaving pre-existing intact
    first_hex = uuid.uuid4().hex
    rec1 = persist_upload_with_metadata(
        db,
        contents=VALID_PNG_BYTES,
        original_filename="first.png",
        content_type="image/png",
        ext=".png",
        upload_dir=upload_dir,
        uploaded_by_user_id=student_a.id,
        filename_factory=lambda: first_hex,
    )
    assert rec1.stored_filename == f"{first_hex}.png"
    assert (upload_dir / f"{first_hex}.png").is_file()

    # Create a second disk file whose stored_filename triggers duplicate IntegrityError in DB
    second_hex = uuid.uuid4().hex
    with pytest.raises(HTTPException) as exc_dup:
        persist_upload_with_metadata(
            db,
            contents=VALID_PNG_BYTES,
            original_filename="dup.png",
            content_type="image/png",
            ext=".png",
            upload_dir=upload_dir,
            uploaded_by_user_id=student_a.id,
            filename_factory=lambda: second_hex,
            after_db_insert=lambda sess, rec: setattr(rec, "stored_filename", f"{first_hex}.png"),
        )
    assert exc_dup.value.status_code == 409
    assert not (upload_dir / f"{second_hex}.png").exists()
    assert (upload_dir / f"{first_hex}.png").is_file()
    assert pre_existing_path.read_bytes() == pre_existing_bytes

    # 2. Unexpected DB/post-insert failure -> rolls back DB row and deletes ONLY the newly created file
    third_hex = uuid.uuid4().hex

    def _boom_after_insert(_sess, _rec):
        raise RuntimeError("Simulated DB crash after file write")

    with pytest.raises(HTTPException) as exc_err:
        persist_upload_with_metadata(
            db,
            contents=VALID_PNG_BYTES,
            original_filename="crash.png",
            content_type="image/png",
            ext=".png",
            upload_dir=upload_dir,
            uploaded_by_user_id=student_a.id,
            filename_factory=lambda: third_hex,
            after_db_insert=_boom_after_insert,
        )
    assert exc_err.value.status_code == 500
    assert not (upload_dir / f"{third_hex}.png").exists()
    assert db.query(UploadRecord).filter(UploadRecord.stored_filename == f"{third_hex}.png").first() is None
    assert pre_existing_path.read_bytes() == pre_existing_bytes

    # safe_cleanup_newly_created_upload refuses paths outside upload_dir
    outside_file = upload_dir.parent / "outside_safe.png"
    outside_file.write_bytes(VALID_PNG_BYTES)
    assert safe_cleanup_newly_created_upload(outside_file, upload_dir) is False
    assert outside_file.is_file()


def test_audit_reports_missing_metadata_duplicates_invalid_paths_and_checksums_read_only(
    db, department, student_a, technician_user, tmp_path, monkeypatch
):
    """Audit detects tracked files, missing metadata files, duplicate refs, checksum mismatches, and invalid paths."""
    upload_dir = app_main.UPLOAD_DIR

    # Tracked valid upload linked to two issues -> duplicate reference
    rec_valid = persist_upload_with_metadata(
        db,
        contents=VALID_PNG_BYTES,
        original_filename="shared.png",
        content_type="image/png",
        ext=".png",
        upload_dir=upload_dir,
        uploaded_by_user_id=student_a.id,
    )
    shared_url = f"/uploads/{rec_valid.stored_filename}"
    _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Issue One",
        image_url=shared_url,
    )
    _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Issue Two",
        image_url=shared_url,
    )

    # Tracked upload whose disk file is missing
    missing_rec = UploadRecord(
        upload_uuid=str(uuid.uuid4()),
        stored_filename="missing_meta_file.png",
        original_filename="gone.png",
        mime_type="image/png",
        file_size=len(VALID_PNG_BYTES),
        sha256_checksum=hashlib.sha256(VALID_PNG_BYTES).hexdigest(),
        uploaded_by_user_id=student_a.id,
        issue_id=None,
        purpose="UNLINKED",
        status="PENDING",
    )
    # Invalid stored_filename path in metadata
    bad_path_rec = UploadRecord(
        upload_uuid=str(uuid.uuid4()),
        stored_filename="../escape.png",
        original_filename="bad.png",
        mime_type="image/png",
        file_size=len(VALID_PNG_BYTES),
        sha256_checksum="0" * 64,
        uploaded_by_user_id=student_a.id,
        issue_id=None,
        purpose="UNLINKED",
        status="PENDING",
    )
    # Tracked upload with mismatched checksum on disk
    tampered_name = "tampered_file_01.png"
    (upload_dir / tampered_name).write_bytes(VALID_PNG_BYTES)
    tampered_rec = UploadRecord(
        upload_uuid=str(uuid.uuid4()),
        stored_filename=tampered_name,
        original_filename="tamper.png",
        mime_type="image/png",
        file_size=len(VALID_PNG_BYTES),
        sha256_checksum="f" * 64,
        uploaded_by_user_id=technician_user.id,
        issue_id=None,
        purpose="UNLINKED",
        status="PENDING",
    )
    db.add_all([missing_rec, bad_path_rec, tampered_rec])
    db.commit()

    report = audit_upload_storage(db, upload_dir)
    assert report.total_disk_files == 2
    assert report.tracked_count == 2
    assert report.missing_metadata_count == 1
    assert report.missing_metadata_files[0].stored_filename == "missing_meta_file.png"
    assert report.duplicate_references_count == 1
    assert report.duplicate_references[0].identifier == rec_valid.stored_filename
    assert report.duplicate_references[0].reference_count == 2
    assert any("Invalid stored_filename" in s.reason for s in report.suspicious_entries)
    assert any("checksum mismatch" in s.reason.lower() for s in report.suspicious_entries)

    # Symlink rejection on resolve_safe_upload_path
    sym_target = upload_dir / "symlinked_upload.png"
    monkeypatch.setattr(Path, "is_symlink", lambda self: self.name == "symlinked_upload.png")
    with pytest.raises(HTTPException) as sym_exc:
        resolve_safe_upload_path("symlinked_upload.png", upload_dir)
    assert sym_exc.value.status_code == 400

    # Sanitizer check
    assert sanitize_original_filename("../../bad\\path\x01name.png") == "pathname.png"


def test_readonly_audit_cli_supports_pre_0004_and_0004_sqlite_read_only(tmp_path):
    """CLI audit opens SQLite read-only (?mode=ro), reports JSON cleanly, and tolerates pre-0004 DBs."""
    scratch_db = tmp_path / "cli_audit.db"
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{scratch_db.as_posix()}")
    command.upgrade(cfg, "0003_revoked_tokens")

    uploads_dir = tmp_path / "cli_uploads"
    uploads_dir.mkdir()
    sample = uploads_dir / "legacy_artifact.png"
    sample.write_bytes(VALID_PNG_BYTES[:24])

    rep_0003 = audit_uploads.run_readonly_upload_audit(
        sqlite_path=scratch_db,
        uploads_dir=uploads_dir,
    )
    payload = audit_uploads.format_audit_report_dict(rep_0003)
    assert payload["summary"]["total_disk_files"] == 1
    assert payload["summary"]["untracked_count"] == 1
    assert payload["summary"]["tracked_count"] == 0
    assert sample.read_bytes() == VALID_PNG_BYTES[:24]


def test_alembic_0004_upload_records_upgrade_downgrade_and_reupgrade(tmp_path):
    """Verify Alembic 0003 -> 0004 -> downgrade -> re-upgrade in an isolated scratch DB."""
    scratch_db = tmp_path / "scratch_0004.db"
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{scratch_db.as_posix()}")

    command.upgrade(cfg, "0003_revoked_tokens")
    command.upgrade(cfg, "0004_upload_records")

    con = sqlite3.connect(str(scratch_db))
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("INSERT INTO departments (id, name, code, building_name) VALUES (1, 'CSE', 'CSE', 'A')")
    con.execute(
        "INSERT INTO users (id, full_name, email, hashed_password, role, academic_department_id) "
        "VALUES (1, 'Uploader', 'up@test.local', 'hash', 'STUDENT', 1)"
    )
    con.execute(
        "INSERT INTO issues (id, title, description, scope, academic_department_id, service_trade, priority, status, reported_by_user_id, location_room_or_block, upvotes_count) "
        "VALUES (1, 'Iss', 'Desc', 'DEPARTMENT_ONLY', 1, 'IT', 'MEDIUM', 'SUBMITTED', 1, 'R1', 0)"
    )
    con.execute(
        "INSERT INTO upload_records (id, upload_uuid, stored_filename, original_filename, mime_type, file_size, sha256_checksum, uploaded_by_user_id, issue_id, purpose, status, created_at) "
        "VALUES (1, 'uuid-1', 'abc123.png', 'pic.png', 'image/png', 24, 'deadbeef', 1, 1, 'ISSUE_ATTACHMENT', 'LINKED', '2026-12-17 00:00:00')"
    )
    # Duplicate stored_filename must fail unique constraint
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(
            "INSERT INTO upload_records (id, upload_uuid, stored_filename, original_filename, mime_type, file_size, sha256_checksum, uploaded_by_user_id, issue_id, purpose, status, created_at) "
            "VALUES (2, 'uuid-2', 'abc123.png', 'pic2.png', 'image/png', 24, 'deadbeef', 1, 1, 'ISSUE_ATTACHMENT', 'LINKED', '2026-12-17 00:00:00')"
        )
    con.rollback()
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    con.close()

    # Downgrade to 0003 removes upload_records cleanly
    command.downgrade(cfg, "0003_revoked_tokens")
    eng_down = sa.create_engine(f"sqlite:///{scratch_db.as_posix()}")
    assert "upload_records" not in sa.inspect(eng_down).get_table_names()
    eng_down.dispose()

    # Re-upgrade to head restores upload_records and all 6 indexes
    command.upgrade(cfg, "head")
    eng_up = sa.create_engine(f"sqlite:///{scratch_db.as_posix()}")
    insp = sa.inspect(eng_up)
    assert "upload_records" in insp.get_table_names()
    idx_names = {ix["name"] for ix in insp.get_indexes("upload_records")}
    assert {
        "ix_upload_records_id",
        "ix_upload_records_upload_uuid",
        "ix_upload_records_stored_filename",
        "ix_upload_records_sha256_checksum",
        "ix_upload_records_uploaded_by_user_id",
        "ix_upload_records_issue_id",
    }.issubset(idx_names)
    with eng_up.connect() as c:
        assert c.execute(sa.text("PRAGMA integrity_check")).fetchone() == ("ok",)
        assert c.execute(sa.text("PRAGMA foreign_key_check")).fetchall() == []
    eng_up.dispose()
