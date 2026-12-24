"""
Phase 4 Security Hardening Regression Tests: HOD Department Boundaries on Staff Endpoints.

Covers PUT /api/v1/staff/issues/{issue_id}/assign and PUT /api/v1/staff/issues/{issue_id}/status:
1. HOD can assign and update issues within their own department
2. HOD cannot assign issues belonging to another department (403)
3. HOD cannot update another department's issue status (403)
4. HOD can assign and update permitted CAMPUS_WIDE issues
5. ADMIN and SUPERVISOR retain cross-department access
6. STUDENT, TEACHER, and unauthorized roles remain blocked (403 / 401)
"""

from datetime import datetime, timedelta
import pytest

from app.models.issue import Issue
from tests.conftest import _auth_header


@pytest.fixture()
def department_issues(db, department, department_b, student_a, teacher_same_dept, teacher_other_dept):
    """Seed CSE, ME, and CAMPUS_WIDE issues for HOD boundary verification."""
    now = datetime.utcnow()
    cse_dept = Issue(
        title="CSE Projector Lamp",
        description="Needs replacement",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="IT",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="Block A, 101",
        sla_deadline=now + timedelta(hours=12),
    )
    cse_faculty = Issue(
        title="CSE Faculty Cabin Door",
        description="Hinge loose",
        scope="FACULTY_ROOM",
        academic_department_id=department.id,
        service_trade="CIVIL_CARPENTRY",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=teacher_same_dept.id,
        is_faculty_private=True,
        location_room_or_block="Cabin A-204",
        sla_deadline=now + timedelta(hours=24),
    )
    me_dept = Issue(
        title="ME Lathe Alignment",
        description="Workshop issue",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department_b.id,
        service_trade="GENERAL",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=teacher_other_dept.id,
        location_room_or_block="Block B, Workshop 2",
        sla_deadline=now + timedelta(hours=12),
    )
    me_faculty = Issue(
        title="ME Faculty Cabin AC",
        description="Confidential ME faculty issue",
        scope="FACULTY_ROOM",
        academic_department_id=department_b.id,
        service_trade="ELECTRICAL",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=teacher_other_dept.id,
        is_faculty_private=True,
        location_room_or_block="Cabin B-101",
        sla_deadline=now + timedelta(hours=12),
    )
    campus_wide = Issue(
        title="Campus Drinking Water Cooler",
        description="Main block cooler leak",
        scope="CAMPUS_WIDE",
        academic_department_id=department_b.id,
        service_trade="PLUMBING",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=teacher_other_dept.id,
        location_room_or_block="Central Lawn",
        sla_deadline=now + timedelta(hours=24),
    )
    issues = [cse_dept, cse_faculty, me_dept, me_faculty, campus_wide]
    db.add_all(issues)
    db.commit()
    for iss in issues:
        db.refresh(iss)

    return {
        "cse_dept": cse_dept,
        "cse_faculty": cse_faculty,
        "me_dept": me_dept,
        "me_faculty": me_faculty,
        "campus_wide": campus_wide,
    }


def test_hod_can_assign_and_update_own_department_issues(
    client, db, hod_user, technician_user, department_issues
):
    """CSE HOD can assign technicians and update status on CSE DEPARTMENT_ONLY and FACULTY_ROOM issues."""
    for key in ("cse_dept", "cse_faculty"):
        issue = department_issues[key]
        assign_resp = client.put(
            f"/api/v1/staff/issues/{issue.id}/assign",
            json={"assigned_technician_id": technician_user.id},
            headers=_auth_header(hod_user),
        )
        assert assign_resp.status_code == 200
        assert assign_resp.json()["status"] == "ASSIGNED"

        status_resp = client.put(
            f"/api/v1/staff/issues/{issue.id}/status",
            json={
                "status": "RESOLVED",
                "resolution_note": "Verified by CSE HOD",
                "resolution_proof_url": "/uploads/hod_verified.png",
            },
            headers=_auth_header(hod_user),
        )
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == "RESOLVED"
        db.refresh(issue)
        assert issue.status == "RESOLVED"


def test_hod_blocked_from_assigning_other_department_issues(
    client, db, hod_user, technician_user, department_issues
):
    """CSE HOD must receive 403 when attempting to assign ME DEPARTMENT_ONLY or FACULTY_ROOM issues."""
    for key in ("me_dept", "me_faculty"):
        issue = department_issues[key]
        resp = client.put(
            f"/api/v1/staff/issues/{issue.id}/assign",
            json={"assigned_technician_id": technician_user.id},
            headers=_auth_header(hod_user),
        )
        assert resp.status_code == 403
        db.refresh(issue)
        assert issue.status == "SUBMITTED"
        assert issue.assigned_technician_id is None


def test_hod_blocked_from_updating_other_department_issue_status(
    client, db, hod_user, department_issues
):
    """CSE HOD must receive 403 when attempting to update ME issue status."""
    for key in ("me_dept", "me_faculty"):
        issue = department_issues[key]
        resp = client.put(
            f"/api/v1/staff/issues/{issue.id}/status",
            json={"status": "RESOLVED", "resolution_note": "Cross-dept tampering"},
            headers=_auth_header(hod_user),
        )
        assert resp.status_code == 403
        db.refresh(issue)
        assert issue.status == "SUBMITTED"


def test_hod_can_manage_permitted_campus_wide_issues(
    client, db, hod_user, technician_user, department_issues
):
    """Per scoping policy, HOD can assign and update CAMPUS_WIDE issues."""
    campus_issue = department_issues["campus_wide"]
    assign_resp = client.put(
        f"/api/v1/staff/issues/{campus_issue.id}/assign",
        json={"assigned_technician_id": technician_user.id},
        headers=_auth_header(hod_user),
    )
    assert assign_resp.status_code == 200
    assert assign_resp.json()["status"] == "ASSIGNED"

    status_resp = client.put(
        f"/api/v1/staff/issues/{campus_issue.id}/status",
        json={
            "status": "RESOLVED",
            "resolution_note": "Campus issue resolved",
            "resolution_proof_url": "/uploads/campus_verified.png",
        },
        headers=_auth_header(hod_user),
    )
    assert status_resp.status_code == 200
    assert status_resp.json()["status"] == "RESOLVED"


def test_admin_and_supervisor_retain_cross_department_access(
    client, db, admin_user, supervisor_user, technician_user, department_issues
):
    """ADMIN and SUPERVISOR retain permission to assign and update issues in any department."""
    me_dept = department_issues["me_dept"]
    me_faculty = department_issues["me_faculty"]

    assert client.put(
        f"/api/v1/staff/issues/{me_dept.id}/assign",
        json={"assigned_technician_id": technician_user.id},
        headers=_auth_header(supervisor_user),
    ).status_code == 200

    assert client.put(
        f"/api/v1/staff/issues/{me_dept.id}/status",
        json={
            "status": "RESOLVED",
            "resolution_note": "Supervisor resolved",
            "resolution_proof_url": "/uploads/sup_verified.png",
        },
        headers=_auth_header(supervisor_user),
    ).status_code == 200

    assert client.put(
        f"/api/v1/staff/issues/{me_faculty.id}/assign",
        json={"assigned_technician_id": technician_user.id},
        headers=_auth_header(admin_user),
    ).status_code == 200

    assert client.put(
        f"/api/v1/staff/issues/{me_faculty.id}/status",
        json={
            "status": "RESOLVED",
            "resolution_note": "Admin resolved",
            "resolution_proof_url": "/uploads/admin_verified.png",
        },
        headers=_auth_header(admin_user),
    ).status_code == 200


def test_unauthorized_roles_and_missing_issues_blocked(
    client, student_a, teacher_same_dept, technician_user, hod_user, department_issues
):
    """Students, teachers, technicians (for assign), and unauthenticated users remain blocked."""
    issue_id = department_issues["cse_dept"].id

    assert client.put(
        f"/api/v1/staff/issues/{issue_id}/assign",
        json={"assigned_technician_id": technician_user.id},
    ).status_code == 401
    assert client.put(
        f"/api/v1/staff/issues/{issue_id}/status",
        json={"status": "RESOLVED"},
    ).status_code == 401

    for actor in (student_a, teacher_same_dept, technician_user):
        assert client.put(
            f"/api/v1/staff/issues/{issue_id}/assign",
            json={"assigned_technician_id": technician_user.id},
            headers=_auth_header(actor),
        ).status_code == 403

    for actor in (student_a, teacher_same_dept):
        assert client.put(
            f"/api/v1/staff/issues/{issue_id}/status",
            json={"status": "RESOLVED"},
            headers=_auth_header(actor),
        ).status_code == 403

    assert client.put(
        "/api/v1/staff/issues/99999/assign",
        json={"assigned_technician_id": technician_user.id},
        headers=_auth_header(hod_user),
    ).status_code == 404
    assert client.put(
        "/api/v1/staff/issues/99999/status",
        json={"status": "RESOLVED"},
        headers=_auth_header(hod_user),
    ).status_code == 404
