"""
Phase 44 Regression & Security Tests:
Upload Authorization, Cross-Issue Reference Protection, Path/Collision Safety,
Content Validation, Non-Leakage of Filesystem Paths, and Read-Only Orphan Auditing.
"""

from datetime import datetime, timedelta
import io
import uuid
import pytest
from fastapi import HTTPException

from app import config as app_config
from app import main as app_main
from app.models.interactions import ProofPhoto
from app.models.issue import Issue
from app.services import upload_service
from app.services.upload_service import (
    audit_upload_storage,
    resolve_safe_upload_path,
    save_validated_upload,
)
from tests.conftest import _auth_header, _make_user

VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    + b"\x00" * 32
)
VALID_JPEG_BYTES = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\x00" * 32
)


@pytest.fixture(autouse=True)
def isolated_upload_dir(tmp_path, monkeypatch):
    """Isolate UPLOAD_DIR strictly to a pytest temporary directory."""
    monkeypatch.setattr(app_config, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(app_main, "UPLOAD_DIR", tmp_path)
    return tmp_path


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
    is_faculty_private: bool = False,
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
        is_faculty_private=is_faculty_private,
        image_url=image_url,
        resolution_proof_url=resolution_proof_url,
        location_room_or_block="Block A, Room 201",
        sla_deadline=datetime.utcnow() + timedelta(hours=12),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


# ── 1 & 2. Upload/Download Authorization & Cross-Issue Link Protection ───────

def test_unknown_role_blocked_from_upload_and_download(client, db, department, isolated_upload_dir):
    """Unrecognized roles fail closed on both POST /api/v1/uploads and GET /uploads/{filename}."""
    weird_user = _make_user(
        db,
        full_name="Unknown Role",
        email="weird_upload@campus.edu",
        role="GUEST",
        dept_id=department.id,
    )
    up = client.post(
        "/api/v1/uploads",
        files={"file": ("test.png", io.BytesIO(VALID_PNG_BYTES), "image/png")},
        headers=_auth_header(weird_user),
    )
    assert up.status_code == 403

    fname = "protected_sample.png"
    (isolated_upload_dir / fname).write_bytes(VALID_PNG_BYTES)
    _create_issue(
        db,
        dept_id=department.id,
        reporter_id=weird_user.id,
        title="Campus Issue",
        scope="CAMPUS_WIDE",
        image_url=f"/uploads/{fname}",
    )
    dl = client.get(f"/uploads/{fname}", headers=_auth_header(weird_user))
    assert dl.status_code == 403


def test_cross_issue_upload_reference_hijacking_blocked(
    client, db, department, department_b, student_a, teacher_same_dept, technician_user, isolated_upload_dir
):
    """Users cannot link another inaccessible issue's /uploads/ URL onto their own issue or proof."""
    fac_filename = "faculty_confidential_99.png"
    (isolated_upload_dir / fac_filename).write_bytes(VALID_PNG_BYTES)
    fac_url = f"/uploads/{fac_filename}"

    _create_issue(
        db,
        dept_id=department.id,
        reporter_id=teacher_same_dept.id,
        title="Private Faculty Safe",
        scope="FACULTY_ROOM",
        trade="IT",
        is_faculty_private=True,
        image_url=fac_url,
    )

    # Student attempts to attach teacher's faculty-private file URL to a public issue
    hijack_issue = client.post(
        "/api/v1/issues",
        json={
            "title": "Public Hijack Attempt",
            "description": "Trying to reference private file URL",
            "scope": "DEPARTMENT_ONLY",
            "academic_department_id": department.id,
            "service_trade": "IT",
            "priority": "MEDIUM",
            "location_room_or_block": "Room 101",
            "image_url": fac_url,
        },
        headers=_auth_header(student_a),
    )
    assert hijack_issue.status_code == 403

    # Verify student still cannot download the faculty-private file
    assert client.get(fac_url, headers=_auth_header(student_a)).status_code == 403

    # Technician assigned to a different PLUMBING issue cannot attach the IT faculty image URL via /proof or /status
    assigned_plumbing = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Assigned Plumbing Pipe",
        trade="PLUMBING",
        status="IN_PROGRESS",
        tech_id=technician_user.id,
    )
    proof_hijack = client.post(
        f"/api/v1/staff/issues/{assigned_plumbing.id}/proof",
        data={"photo_url": fac_url, "photo_type": "AFTER_FIX", "resolution_note": "Hijack"},
        headers=_auth_header(technician_user),
    )
    assert proof_hijack.status_code == 403

    status_hijack = client.put(
        f"/api/v1/staff/issues/{assigned_plumbing.id}/status",
        json={"status": "RESOLVED", "resolution_proof_url": fac_url},
        headers=_auth_header(technician_user),
    )
    assert status_hijack.status_code == 403


def test_cross_department_and_technician_upload_download_scoping(
    client, db, department, department_b, student_a, teacher_other_dept, technician_user, admin_user, isolated_upload_dir
):
    """Cross-department users and unrelated/unassigned technicians are blocked; Admin retains access."""
    me_file = "me_private_proof_01.png"
    (isolated_upload_dir / me_file).write_bytes(VALID_PNG_BYTES)
    _create_issue(
        db,
        dept_id=department_b.id,
        reporter_id=teacher_other_dept.id,
        title="ME Dept Furnace",
        scope="DEPARTMENT_ONLY",
        trade="ELECTRICAL",
        status="RESOLVED",
        resolution_proof_url=f"/uploads/{me_file}",
    )

    assert client.get(f"/uploads/{me_file}", headers=_auth_header(student_a)).status_code == 403
    assert client.get(f"/uploads/{me_file}", headers=_auth_header(technician_user)).status_code == 403
    assert client.get(f"/uploads/{me_file}", headers=_auth_header(teacher_other_dept)).status_code == 200
    assert client.get(f"/uploads/{me_file}", headers=_auth_header(admin_user)).status_code == 200


# ── 3. Storage Path Safety, Non-Leakage & Collision Protection ───────────────

@pytest.mark.parametrize(
    "malicious_filename",
    [
        "../../etc/passwd.png",
        "..\\..\\app\\evil.png",
        "subdir/proof.png",
        "C:\\Windows\\Temp\\evil.png",
    ],
)
def test_upload_ignores_client_filename_and_never_leaks_physical_paths(
    client, student_a, isolated_upload_dir, malicious_filename
):
    """Client filenames never control destination paths and responses never expose disk paths."""
    resp = client.post(
        "/api/v1/uploads",
        files={"file": (malicious_filename, io.BytesIO(VALID_PNG_BYTES), "image/png")},
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 200
    body = resp.json()
    stored_name = body["filename"]
    assert "/" not in stored_name and "\\" not in stored_name and ".." not in stored_name
    assert (isolated_upload_dir / stored_name).is_file()
    assert str(isolated_upload_dir) not in resp.text

    # Unlinked upload also returns 403 without exposing physical filesystem path
    dl = client.get(body["url"], headers=_auth_header(student_a))
    assert dl.status_code == 403
    assert str(isolated_upload_dir) not in dl.text


@pytest.mark.parametrize(
    "bad_dl_path",
    [
        "/uploads/../../app/config.py",
        "/uploads/nested/file.png",
        "/uploads/bad..name/file.png",
        "/uploads/evil.svg",
        "/uploads/page.html",
        "/uploads/file%00.png",
    ],
)
def test_download_rejects_traversal_and_unsafe_extensions(client, student_a, bad_dl_path):
    """GET /uploads rejects traversal attempts, nested paths, and non-image extensions."""
    resp = client.get(bad_dl_path, headers=_auth_header(student_a))
    assert resp.status_code in (400, 404)


def test_resolve_safe_upload_path_blocks_symlinks(tmp_path, monkeypatch):
    """Symlink entries inside UPLOAD_DIR must be rejected by resolve_safe_upload_path."""
    link_target = tmp_path / "outside_secret.png"
    link_target.write_bytes(VALID_PNG_BYTES)
    link_path = tmp_path / "symlink_test.png"
    monkeypatch.setattr(type(link_path), "is_symlink", lambda self: self.name == "symlink_test.png")

    with pytest.raises(HTTPException) as exc_info:
        resolve_safe_upload_path("symlink_test.png", tmp_path)
    assert exc_info.value.status_code == 400


def test_filename_collision_never_overwrites_existing_upload(client, student_a, isolated_upload_dir, monkeypatch):
    """Atomic exclusive file creation prevents overwriting an existing upload on filename collision."""
    existing_hex = "a" * 32
    fresh_hex = "b" * 32
    existing_file = isolated_upload_dir / f"{existing_hex}.png"
    existing_bytes = VALID_PNG_BYTES + b"ORIGINAL_OWNER_DATA"
    existing_file.write_bytes(existing_bytes)

    seq = iter([existing_hex, fresh_hex])
    monkeypatch.setattr(
        upload_service.uuid,
        "uuid4",
        lambda: type("FakeUUID", (), {"hex": next(seq)})(),
    )

    resp = client.post(
        "/api/v1/uploads",
        files={"file": ("new.png", io.BytesIO(VALID_PNG_BYTES), "image/png")},
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 200
    assert resp.json()["filename"] == f"{fresh_hex}.png"
    # Existing file must remain untouched
    assert existing_file.read_bytes() == existing_bytes

    # If all collision retry attempts collide, return 409 without overwriting
    with pytest.raises(HTTPException) as exc_info:
        save_validated_upload(
            VALID_PNG_BYTES,
            ".png",
            isolated_upload_dir,
            filename_factory=lambda: existing_hex,
            max_attempts=2,
        )
    assert exc_info.value.status_code == 409
    assert existing_file.read_bytes() == existing_bytes


def test_mismatched_content_type_invalid_type_and_oversized_rejected(client, student_a):
    """Invalid content types, extensions, magic mismatches, and >10 MB payloads are rejected cleanly."""
    # Mismatched MIME Content-Type (PNG bytes & .png filename with text/html or image/jpeg)
    bad_mime_html = client.post(
        "/api/v1/uploads",
        files={"file": ("photo.png", io.BytesIO(VALID_PNG_BYTES), "text/html")},
        headers=_auth_header(student_a),
    )
    assert bad_mime_html.status_code == 400

    bad_mime_mismatch = client.post(
        "/api/v1/uploads",
        files={"file": ("photo.jpg", io.BytesIO(VALID_JPEG_BYTES), "image/png")},
        headers=_auth_header(student_a),
    )
    assert bad_mime_mismatch.status_code == 400

    # SVG script upload blocked
    svg_resp = client.post(
        "/api/v1/uploads",
        files={"file": ("xss.svg", io.BytesIO(b"<svg onload=alert(1)/>"), "image/svg+xml")},
        headers=_auth_header(student_a),
    )
    assert svg_resp.status_code == 400

    # >10 MB rejected with 413
    oversized = VALID_JPEG_BYTES[:4] + b"\x00" * (10 * 1024 * 1024 + 512)
    big_resp = client.post(
        "/api/v1/uploads",
        files={"file": ("large.jpg", io.BytesIO(oversized), "image/jpeg")},
        headers=_auth_header(student_a),
    )
    assert big_resp.status_code == 413


# ── 4 & 5. Read-Only Orphan & Missing-File Audit Service ─────────────────────

def test_audit_upload_storage_reports_all_categories_without_mutating_files_or_db(
    db, department, student_a, technician_user, isolated_upload_dir
):
    """
    audit_upload_storage accurately classifies existing references, missing referenced files,
    unreferenced physical files, and suspicious entries without deleting files or mutating DB rows.
    """
    # Disk files: 1 linked attachment, 1 linked proof, 1 unreferenced orphan, 1 suspicious non-image
    attach_file = "existing_attach_01.png"
    proof_file = "existing_proof_02.jpg"
    orphan_file = "orphan_unreferenced_03.png"
    suspicious_disk_file = "temp_notes.txt"

    (isolated_upload_dir / attach_file).write_bytes(VALID_PNG_BYTES)
    (isolated_upload_dir / proof_file).write_bytes(VALID_JPEG_BYTES)
    (isolated_upload_dir / orphan_file).write_bytes(VALID_PNG_BYTES)
    (isolated_upload_dir / suspicious_disk_file).write_text("leftover debug file", encoding="utf-8")

    issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Audit Issue",
        status="RESOLVED",
        tech_id=technician_user.id,
        image_url=f"/uploads/{attach_file}",
        resolution_proof_url="/uploads/missing_resolution_99.jpg",
    )
    proof_present = ProofPhoto(
        issue_id=issue.id,
        photo_url=f"/uploads/{proof_file}",
        photo_type="AFTER_FIX",
        uploaded_by_user_id=technician_user.id,
    )
    proof_bad_url = ProofPhoto(
        issue_id=issue.id,
        photo_url="https://evil.example/external.png",
        photo_type="BEFORE_WORK",
        uploaded_by_user_id=technician_user.id,
    )
    db.add_all([proof_present, proof_bad_url])
    db.commit()

    before_disk_names = sorted(p.name for p in isolated_upload_dir.iterdir())
    before_issue_count = db.query(Issue).count()
    before_proof_count = db.query(ProofPhoto).count()

    report = audit_upload_storage(db, isolated_upload_dir)

    assert report.upload_dir_exists is True
    assert {r.filename for r in report.referenced_existing} == {attach_file, proof_file}
    assert len(report.missing_referenced_files) == 1
    assert report.missing_referenced_files[0].filename == "missing_resolution_99.jpg"
    assert report.missing_referenced_files[0].source_table == "issues"
    assert report.missing_referenced_files[0].field_name == "resolution_proof_url"

    assert [u.filename for u in report.unreferenced_files] == [orphan_file]
    assert report.unreferenced_files[0].size_bytes == len(VALID_PNG_BYTES)

    suspicious_pairs = {(s.location, s.identifier) for s in report.suspicious_entries}
    assert ("filesystem", suspicious_disk_file) in suspicious_pairs
    assert ("database", f"proof_photos#{proof_bad_url.id}.photo_url") in suspicious_pairs

    # Verify strictly read-only behavior: no file deleted, no DB rows changed
    assert sorted(p.name for p in isolated_upload_dir.iterdir()) == before_disk_names
    assert (isolated_upload_dir / orphan_file).read_bytes() == VALID_PNG_BYTES
    assert db.query(Issue).count() == before_issue_count
    assert db.query(ProofPhoto).count() == before_proof_count
