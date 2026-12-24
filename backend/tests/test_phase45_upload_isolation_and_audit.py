"""
Phase 45 Regression Tests:
Upload Test Directory Isolation and Read-Only Upload Storage Audit Reliability.
"""

from datetime import datetime, timedelta
import io
import os
from pathlib import Path
from types import SimpleNamespace

from app import config as app_config
from app import main as app_main
from app.models.interactions import ProofPhoto
from app.models.issue import Issue
from app.services import upload_service
from app.services.upload_service import audit_upload_storage
from tests.conftest import _auth_header

VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    + b"\x00" * 32
)
REAL_UPLOADS_DIR = Path(__file__).resolve().parent.parent / "uploads"


def _snapshot_dir(directory: Path) -> dict[str, tuple[int, int]]:
    if not directory.is_dir():
        return {}
    return {
        p.name: (p.stat().st_size, p.stat().st_mtime_ns)
        for p in sorted(directory.iterdir(), key=lambda x: x.name)
    }


def _create_issue(
    db,
    *,
    dept_id: int,
    reporter_id: int,
    title: str,
    image_url: str | None = None,
    resolution_proof_url: str | None = None,
) -> Issue:
    issue = Issue(
        title=title,
        description=f"Details for {title}",
        scope="DEPARTMENT_ONLY",
        academic_department_id=dept_id,
        service_trade="IT",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=reporter_id,
        image_url=image_url,
        resolution_proof_url=resolution_proof_url,
        location_room_or_block="Room 101",
        sla_deadline=datetime.utcnow() + timedelta(hours=12),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


def test_default_test_uploads_use_isolated_temp_storage_and_never_touch_real_uploads(
    client, db, department, student_a
):
    """
    conftest autouse isolation redirects uploads to pytest tmp_path and leaves
    real backend/uploads/ untouched across upload + issue + download flows.
    """
    before_real = _snapshot_dir(REAL_UPLOADS_DIR)
    assert app_main.UPLOAD_DIR.resolve() != REAL_UPLOADS_DIR.resolve()
    assert app_config.UPLOAD_DIR.resolve() == app_main.UPLOAD_DIR.resolve()

    up = client.post(
        "/api/v1/uploads",
        files={"file": ("isolated.png", io.BytesIO(VALID_PNG_BYTES), "image/png")},
        headers=_auth_header(student_a),
    )
    assert up.status_code == 200
    filename = up.json()["filename"]
    url = up.json()["url"]
    assert (app_main.UPLOAD_DIR / filename).is_file()
    assert not (REAL_UPLOADS_DIR / filename).exists()

    issue_resp = client.post(
        "/api/v1/issues",
        json={
            "title": "Isolated Upload Issue",
            "description": "Confirm download serves from temp storage",
            "scope": "DEPARTMENT_ONLY",
            "academic_department_id": department.id,
            "service_trade": "IT",
            "priority": "MEDIUM",
            "location_room_or_block": "Room 102",
            "image_url": url,
        },
        headers=_auth_header(student_a),
    )
    assert issue_resp.status_code == 200

    dl = client.get(url, headers=_auth_header(student_a))
    assert dl.status_code == 200
    assert dl.content == VALID_PNG_BYTES

    after_real = _snapshot_dir(REAL_UPLOADS_DIR)
    assert after_real == before_real


def test_audit_handles_missing_and_non_directory_paths_without_creating_directories(
    db, department, student_a, tmp_path
):
    """Missing upload directories return upload_dir_exists=False cleanly and still report missing DB refs."""
    missing_dir = tmp_path / "does_not_exist_uploads"
    _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Missing Dir Issue",
        image_url="/uploads/missing_in_absent_dir.png",
    )

    rep = audit_upload_storage(db, missing_dir)
    assert rep.upload_dir_exists is False
    assert not missing_dir.exists()
    assert rep.referenced_existing_count == 0
    assert rep.missing_referenced_count == 1
    assert rep.missing_referenced_files[0].filename == "missing_in_absent_dir.png"
    assert rep.unreferenced_count == 0
    assert rep.total_disk_files == 0

    # Regular file instead of directory -> safe suspicious report, no crash
    not_a_dir = tmp_path / "regular_file_marker"
    not_a_dir.write_text("marker", encoding="utf-8")
    rep_file = audit_upload_storage(db, not_a_dir)
    assert rep_file.upload_dir_exists is False
    assert rep_file.suspicious_count >= 1
    assert any(
        s.location == "filesystem" and "not a directory" in s.reason
        for s in rep_file.suspicious_entries
    )


def test_audit_reports_symlinks_without_following_targets_outside_upload_root(
    db, tmp_path, monkeypatch
):
    """Symlink root and symlink entries inside upload_dir are flagged safely without dereferencing targets."""
    # 1. Symlink upload root itself must not be scanned
    symlink_root = tmp_path / "symlink_root"
    symlink_root.mkdir()
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == symlink_root)

    rep_root = audit_upload_storage(db, symlink_root)
    assert rep_root.upload_dir_exists is False
    assert any(
        s.location == "filesystem" and "symlink" in s.reason.lower()
        for s in rep_root.suspicious_entries
    )

    # 2. Symlink entry inside upload directory must be reported without follow_symlinks stat
    real_dir = tmp_path / "real_uploads"
    real_dir.mkdir()
    normal_file = real_dir / "valid_orphan_01.png"
    normal_file.write_bytes(VALID_PNG_BYTES)

    fake_symlink_entry = SimpleNamespace(
        name="escape_link.png",
        is_symlink=lambda: True,
        is_dir=lambda follow_symlinks=False: False,
        is_file=lambda follow_symlinks=False: False,
        stat=lambda follow_symlinks=False: (_ for _ in ()).throw(
            AssertionError("Must never stat symlink targets")
        ),
    )

    real_scandir = os.scandir

    class _WrappedScan:
        def __init__(self, path):
            self._inner = real_scandir(path)

        def __enter__(self):
            entries = list(self._inner.__enter__())
            entries.append(fake_symlink_entry)
            return iter(entries)

        def __exit__(self, *args):
            return self._inner.__exit__(*args)

    monkeypatch.setattr(Path, "is_symlink", lambda _self: False)
    monkeypatch.setattr(upload_service.os, "scandir", lambda p: _WrappedScan(p))

    rep_entry = audit_upload_storage(db, real_dir)
    assert rep_entry.upload_dir_exists is True
    assert any(
        s.location == "filesystem" and s.identifier == "escape_link.png" and "Symlink" in s.reason
        for s in rep_entry.suspicious_entries
    )
    assert [u.filename for u in rep_entry.unreferenced_files] == ["valid_orphan_01.png"]


def test_audit_does_not_misclassify_unsupported_reference_formats_as_orphans(
    db, department, student_a, technician_user, tmp_path
):
    """
    Physical files referenced via unsupported DB URL formats (e.g. missing leading '/',
    external wrapper URL, or query string) must be flagged as suspicious DB references
    AND must NOT be falsely classified as unreferenced orphan files.
    """
    non_canonical_disk = "legacy_ref_01.png"
    cdn_wrapped_disk = "cdn_wrapped_02.jpg"
    true_orphan_disk = "true_orphan_03.png"
    valid_disk = "canonical_04.png"

    audit_dir = tmp_path / "audit_target"
    audit_dir.mkdir()

    for fname in (non_canonical_disk, cdn_wrapped_disk, true_orphan_disk, valid_disk):
        (audit_dir / fname).write_bytes(VALID_PNG_BYTES)

    issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Mixed Ref Formats",
        image_url=f"uploads/{non_canonical_disk}",  # unsupported: missing leading '/'
        resolution_proof_url=f"/uploads/{valid_disk}",
    )
    proof = ProofPhoto(
        issue_id=issue.id,
        photo_url=f"https://portal.example.edu/uploads/{cdn_wrapped_disk}?v=1",
        photo_type="AFTER_FIX",
        uploaded_by_user_id=technician_user.id,
    )
    missing_proof = ProofPhoto(
        issue_id=issue.id,
        photo_url="/uploads/missing_canonical_99.png",
        photo_type="BEFORE_WORK",
        uploaded_by_user_id=technician_user.id,
    )
    db.add_all([proof, missing_proof])
    db.commit()

    before = _snapshot_dir(audit_dir)
    report = audit_upload_storage(db, audit_dir)

    assert report.upload_dir_exists is True
    assert report.total_disk_files == 4
    assert report.referenced_existing_count == 1
    assert [r.filename for r in report.referenced_existing] == [valid_disk]
    assert report.missing_referenced_count == 1
    assert report.missing_referenced_files[0].filename == "missing_canonical_99.png"

    # Only true_orphan_03.png is truly unreferenced; unsupported-format refs are NOT misclassified!
    assert [u.filename for u in report.unreferenced_files] == [true_orphan_disk]
    assert report.unreferenced_count == 1

    # Unsupported DB refs are still flagged in suspicious_entries
    assert report.suspicious_count == 2
    assert {s.identifier for s in report.suspicious_entries} == {
        f"issues#{issue.id}.image_url",
        f"proof_photos#{proof.id}.photo_url",
    }

    # Audit remains strictly read-only
    assert _snapshot_dir(audit_dir) == before
