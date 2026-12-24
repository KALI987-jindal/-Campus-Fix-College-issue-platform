"""
Phase 17 Security Hardening Regression Tests:
1. Protected upload image serving (GET /uploads/{filename}) with auth, traversal block, and issue scoping
2. Department statistics privacy (GET /api/v1/departments/{id}/stats)
3. Read-only health endpoint (GET /api/v1/health) with zero DB mutations
"""

from datetime import datetime, timedelta
import pytest

from app.models.interactions import ProofPhoto
from app.models.issue import Issue
from tests.conftest import _auth_header, _make_user


VALID_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00" + b"\x00" * 32


@pytest.fixture()
def isolated_uploads_dir(tmp_path, monkeypatch):
    """Isolate UPLOAD_DIR for safe filesystem assertions without touching backend/uploads."""
    monkeypatch.setattr("app.main.UPLOAD_DIR", tmp_path)
    return tmp_path


@pytest.fixture()
def seeded_media_issues(db, isolated_uploads_dir, department, department_b, student_a, teacher_same_dept, teacher_other_dept, technician_user):
    """Create physical PNG files and issues across scopes/departments."""
    now = datetime.utcnow()
    cse_file = "cse_dept_attach_01.png"
    cse_fac_file = "cse_faculty_private_02.png"
    me_proof_file = "me_proof_03.png"
    orphan_file = "orphan_unlinked_04.png"

    for fname in (cse_file, cse_fac_file, me_proof_file, orphan_file):
        (isolated_uploads_dir / fname).write_bytes(VALID_PNG_BYTES)

    cse_dept_issue = Issue(
        title="CSE Projector Wire",
        description="Needs cable",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="IT",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        image_url=f"/uploads/{cse_file}",
        location_room_or_block="A-101",
        sla_deadline=now + timedelta(hours=24),
    )
    cse_faculty_issue = Issue(
        title="CSE Faculty Locker Leak",
        description="Private staff room issue",
        scope="FACULTY_ROOM",
        academic_department_id=department.id,
        service_trade="PLUMBING",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=teacher_same_dept.id,
        is_faculty_private=True,
        image_url=f"/uploads/{cse_fac_file}",
        location_room_or_block="Faculty Cabin A-204",
        sla_deadline=now + timedelta(hours=12),
    )
    me_issue = Issue(
        title="ME Lathe Guard",
        description="Fixed guard",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department_b.id,
        service_trade="GENERAL",
        priority="MEDIUM",
        status="RESOLVED",
        reported_by_user_id=teacher_other_dept.id,
        resolution_proof_url=f"/uploads/{me_proof_file}",
        location_room_or_block="ME Workshop",
        sla_deadline=now + timedelta(hours=24),
    )

    db.add_all([cse_dept_issue, cse_faculty_issue, me_issue])
    db.commit()
    for item in (cse_dept_issue, cse_faculty_issue, me_issue):
        db.refresh(item)

    proof = ProofPhoto(
        issue_id=me_issue.id,
        photo_url=f"/uploads/{me_proof_file}",
        photo_type="AFTER_FIX",
        uploaded_by_user_id=technician_user.id,
    )
    db.add(proof)
    db.commit()

    return {
        "cse_file": cse_file,
        "cse_fac_file": cse_fac_file,
        "me_proof_file": me_proof_file,
        "orphan_file": orphan_file,
    }


# ── 1. Private Uploads Authorization Tests ───────────────────────────────────

def test_uploads_require_authentication(client, seeded_media_issues):
    """Unauthenticated GET /uploads/{filename} must be rejected with HTTP 401."""
    for key in ("cse_file", "cse_fac_file", "me_proof_file", "orphan_file"):
        resp = client.get(f"/uploads/{seeded_media_issues[key]}")
        assert resp.status_code == 401


def test_uploads_authorized_reporter_and_scoped_staff_allowed(
    client, student_a, teacher_same_dept, technician_user, admin_user, seeded_media_issues
):
    """Authorized viewers can fetch permitted issue photos and proofs."""
    # CSE student can fetch own CSE department issue image
    ok_student = client.get(
        f"/uploads/{seeded_media_issues['cse_file']}",
        headers=_auth_header(student_a),
    )
    assert ok_student.status_code == 200
    assert ok_student.content == VALID_PNG_BYTES

    # Same-dept teacher can fetch CSE faculty-room private image
    ok_teacher = client.get(
        f"/uploads/{seeded_media_issues['cse_fac_file']}",
        headers=_auth_header(teacher_same_dept),
    )
    assert ok_teacher.status_code == 200

    # Plumbing technician can fetch PLUMBING-trade issue image
    ok_tech = client.get(
        f"/uploads/{seeded_media_issues['cse_fac_file']}",
        headers=_auth_header(technician_user),
    )
    assert ok_tech.status_code == 200

    # Admin can fetch cross-dept proof photo
    ok_admin = client.get(
        f"/uploads/{seeded_media_issues['me_proof_file']}",
        headers=_auth_header(admin_user),
    )
    assert ok_admin.status_code == 200


def test_uploads_cross_department_and_student_faculty_private_blocked(
    client, db, department_b, student_a, teacher_same_dept, technician_user, seeded_media_issues
):
    """Students, cross-dept users, and unrelated-trade technicians get 403 on unauthorized images."""
    # CSE student cannot view CSE FACULTY_ROOM photo or ME photo or unlinked orphan
    assert (
        client.get(
            f"/uploads/{seeded_media_issues['cse_fac_file']}",
            headers=_auth_header(student_a),
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/uploads/{seeded_media_issues['me_proof_file']}",
            headers=_auth_header(student_a),
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/uploads/{seeded_media_issues['orphan_file']}",
            headers=_auth_header(student_a),
        ).status_code
        == 403
    )

    # CSE teacher cannot view ME department proof photo
    assert (
        client.get(
            f"/uploads/{seeded_media_issues['me_proof_file']}",
            headers=_auth_header(teacher_same_dept),
        ).status_code
        == 403
    )

    # Plumbing technician cannot view unrelated IT or GENERAL images
    assert (
        client.get(
            f"/uploads/{seeded_media_issues['cse_file']}",
            headers=_auth_header(technician_user),
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/uploads/{seeded_media_issues['me_proof_file']}",
            headers=_auth_header(technician_user),
        ).status_code
        == 403
    )

    # ME student cannot view CSE department photo
    me_student = _make_user(db, full_name="ME Stud", email="me_up@campus.edu", role="STUDENT", dept_id=department_b.id)
    assert (
        client.get(
            f"/uploads/{seeded_media_issues['cse_file']}",
            headers=_auth_header(me_student),
        ).status_code
        == 403
    )


def test_uploads_path_traversal_rejected_and_missing_returns_404(client, student_a, seeded_media_issues):
    """Path traversal attempts are blocked and nonexistent files return safe 404."""
    traversal_paths = [
        "/uploads/..%2Fmain.py",
        "/uploads/%2e%2e/%2e%2e/config.py",
        "/uploads/nested/file.png",
        "/uploads/bad.svg",
    ]
    for path in traversal_paths:
        resp = client.get(path, headers=_auth_header(student_a))
        assert resp.status_code in (400, 404), f"Unexpected status {resp.status_code} for {path}"
        assert "Campus-Fix" not in resp.text

    missing = client.get("/uploads/nonexistent_00001.png", headers=_auth_header(student_a))
    assert missing.status_code == 404


# ── 2. Department Statistics Privacy Tests ───────────────────────────────────

def test_department_stats_requires_auth_and_blocks_cross_department(
    client, db, department, department_b, student_a, teacher_same_dept, teacher_other_dept
):
    """Unauthenticated callers get 401 and cross-department callers get 403 on /departments/{id}/stats."""
    unauth = client.get(f"/api/v1/departments/{department.id}/stats")
    assert unauth.status_code == 401

    assert (
        client.get(f"/api/v1/departments/{department.id}/stats", headers=_auth_header(teacher_other_dept)).status_code
        == 403
    )

    me_student = _make_user(db, full_name="ME Stu", email="me_stat@campus.edu", role="STUDENT", dept_id=department_b.id)
    assert (
        client.get(f"/api/v1/departments/{department.id}/stats", headers=_auth_header(me_student)).status_code
        == 403
    )


def test_department_stats_excludes_faculty_private_counts_from_students(
    client, db, department, student_a, teacher_same_dept, hod_user, admin_user
):
    """Students see only non-private department totals; faculty/HOD/Admin retain full department counts."""
    now = datetime.utcnow()
    public_dept_issue = Issue(
        title="Public CSE Issue",
        description="Classroom fan",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="ELECTRICAL",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="A-101",
        sla_deadline=now + timedelta(hours=24),
        is_sla_breached=False,
    )
    faculty_private_issue = Issue(
        title="Private Faculty Safe",
        description="Confidential faculty cabinet",
        scope="FACULTY_ROOM",
        academic_department_id=department.id,
        service_trade="GENERAL",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=teacher_same_dept.id,
        is_faculty_private=True,
        location_room_or_block="Cabin 2",
        sla_deadline=now - timedelta(hours=1),
        is_sla_breached=True,
    )
    db.add_all([public_dept_issue, faculty_private_issue])
    db.commit()

    stu_resp = client.get(f"/api/v1/departments/{department.id}/stats", headers=_auth_header(student_a))
    assert stu_resp.status_code == 200
    assert stu_resp.json()["total_issues"] == 1
    assert stu_resp.json()["sla_breached_count"] == 0

    for staff_actor in (teacher_same_dept, hod_user, admin_user):
        staff_resp = client.get(f"/api/v1/departments/{department.id}/stats", headers=_auth_header(staff_actor))
        assert staff_resp.status_code == 200
        assert staff_resp.json()["total_issues"] == 2
        assert staff_resp.json()["sla_breached_count"] == 1


# ── 3. Read-Only Health Endpoint Tests ───────────────────────────────────────

def test_health_endpoint_is_read_only_and_does_not_mutate_issues(client, db, department, student_a):
    """GET /api/v1/health must remain read-only and never mutate Issue.is_sla_breached."""
    overdue = Issue(
        title="Overdue Open Issue",
        description="Past SLA deadline",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="IT",
        priority="CRITICAL",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="Lab 1",
        sla_deadline=datetime.utcnow() - timedelta(hours=2),
        is_sla_breached=False,
    )
    db.add(overdue)
    db.commit()
    db.refresh(overdue)

    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "healthy"
    assert "sla_breached_updated_count" in body

    db.expire_all()
    unchanged = db.query(Issue).filter(Issue.id == overdue.id).first()
    assert unchanged.is_sla_breached is False
