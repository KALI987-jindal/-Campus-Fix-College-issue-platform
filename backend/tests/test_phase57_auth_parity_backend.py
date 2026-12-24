"""Phase 57 Backend Authorization Parity Regression Tests.

Covers remaining cross-department FACULTY/HOD verification boundaries on
CAMPUS_WIDE issues, TECHNICIAN verification rejection, and admin dashboard vs
broadcast/audit endpoint role parity.
"""

from datetime import datetime, timedelta

from app.models.issue import Issue
from tests.conftest import _auth_header, _make_user


def _create_resolved_issue(db, *, reporter_id, dept_id, scope="CAMPUS_WIDE", tech_id=None):
    issue = Issue(
        title="Campus Corridor Electrical Fault",
        description="Shared corridor distribution panel tripped",
        scope=scope,
        academic_department_id=dept_id,
        service_trade="ELECTRICAL",
        priority="LECTURE_CRITICAL",
        status="RESOLVED",
        reported_by_user_id=reporter_id,
        assigned_technician_id=tech_id,
        resolution_proof_url="/uploads/parity_proof.png",
        location_room_or_block="Central Corridor",
        sla_deadline=datetime.utcnow() + timedelta(minutes=15),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


def test_cross_dept_hod_and_teacher_cannot_verify_campus_wide_issue_they_can_view(
    client, db, department, department_b, student_a, teacher_other_dept, hod_user
):
    """Cross-department HOD/TEACHER can view CAMPUS_WIDE issues but receive 403 on /verify; same-dept HOD succeeds."""
    hod_other_dept = _make_user(
        db,
        full_name="Other Dept HOD",
        email="hod.other@college.edu",
        role="HOD",
        dept_id=department_b.id,
    )
    issue = _create_resolved_issue(
        db, reporter_id=student_a.id, dept_id=department.id, scope="CAMPUS_WIDE"
    )

    # Readable via feed/detail
    assert client.get(f"/api/v1/issues/{issue.id}", headers=_auth_header(hod_other_dept)).status_code == 200
    assert client.get(f"/api/v1/issues/{issue.id}", headers=_auth_header(teacher_other_dept)).status_code == 200

    # Verification strictly blocked (403) for cross-department HOD and TEACHER
    for caller in (hod_other_dept, teacher_other_dept):
        resp = client.post(
            f"/api/v1/issues/{issue.id}/verify",
            json={"action": "ACCEPT", "star_rating": 5},
            headers=_auth_header(caller),
        )
        assert resp.status_code == 403

    # Same-department HOD succeeds
    ok_resp = client.post(
        f"/api/v1/issues/{issue.id}/verify",
        json={"action": "ACCEPT", "star_rating": 5, "feedback_comment": "HOD verified"},
        headers=_auth_header(hod_user),
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == "CLOSED"


def test_assigned_technician_cannot_self_verify_issue(
    client, db, department, student_a, technician_user
):
    """Even the assigned technician receives 403 when attempting /verify."""
    issue = _create_resolved_issue(
        db,
        reporter_id=student_a.id,
        dept_id=department.id,
        scope="DEPARTMENT_ONLY",
        tech_id=technician_user.id,
    )
    resp = client.post(
        f"/api/v1/issues/{issue.id}/verify",
        json={"action": "ACCEPT", "star_rating": 5},
        headers=_auth_header(technician_user),
    )
    assert resp.status_code == 403


def test_admin_endpoints_role_boundaries_for_hod_supervisor_and_admin(
    client, hod_user, supervisor_user, admin_user
):
    """HOD/SUPERVISOR can view /admin/dashboard, only ADMIN/SUPERVISOR can broadcast, only ADMIN can export audit."""
    for user in (hod_user, supervisor_user, admin_user):
        assert client.get("/api/v1/admin/dashboard", headers=_auth_header(user)).status_code == 200

    # Audit export is strictly ADMIN-only
    assert client.get("/api/v1/admin/audit-report", headers=_auth_header(hod_user)).status_code == 403
    assert client.get("/api/v1/admin/audit-report", headers=_auth_header(supervisor_user)).status_code == 403
    assert client.get("/api/v1/admin/audit-report", headers=_auth_header(admin_user)).status_code == 200

    # Broadcast creation permits ADMIN and SUPERVISOR, rejects HOD
    notice = {"title": "Parity Notice", "message": "Planned inspection", "scope": "CAMPUS_WIDE"}
    assert client.post("/api/v1/admin/broadcasts", json=notice, headers=_auth_header(hod_user)).status_code == 403
    assert client.post("/api/v1/admin/broadcasts", json=notice, headers=_auth_header(supervisor_user)).status_code == 200
    assert client.post("/api/v1/admin/broadcasts", json=notice, headers=_auth_header(admin_user)).status_code == 200
