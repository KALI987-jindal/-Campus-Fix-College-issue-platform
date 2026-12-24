"""
Phase 8 Regression Tests: Technician Status Transition Authorization on PUT /api/v1/staff/issues/{id}/status.

Covers:
1. Assigned technician can set IN_PROGRESS
2. Assigned technician can set RESOLVED only with valid proof
3. Technician cannot set CLOSED directly (403)
4. Technician cannot reset an issue to SUBMITTED (403)
5. Technician cannot set ASSIGNED or REOPENED directly (403)
6. Unauthorized (other/unassigned) technician remains blocked (403/400)
7. Supervisor/Admin authorized workflows remain unchanged
8. HOD/Teacher verification workflows (/verify) continue working
9. Existing POST /proof workflow remains compatible
"""

from datetime import datetime, timedelta
import pytest

from app.models.issue import Issue
from tests.conftest import _auth_header, _make_user


def _make_issue(db, *, dept_id, reporter_id, status="ASSIGNED", tech_id=None, proof_url=None):
    issue = Issue(
        title=f"Plumbing Maintenance ({status})",
        description="Pipe repair task",
        scope="DEPARTMENT_ONLY",
        academic_department_id=dept_id,
        service_trade="PLUMBING",
        priority="HIGH",
        status=status,
        reported_by_user_id=reporter_id,
        assigned_technician_id=tech_id,
        resolution_proof_url=proof_url,
        location_room_or_block="Block A, Room 201",
        sla_deadline=datetime.utcnow() + timedelta(hours=12),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


def test_assigned_technician_can_set_in_progress_and_resolved_with_proof(
    client, db, department, student_a, technician_user
):
    """Assigned technician can transition ASSIGNED -> IN_PROGRESS and IN_PROGRESS -> RESOLVED (with proof)."""
    issue = _make_issue(
        db, dept_id=department.id, reporter_id=student_a.id, status="ASSIGNED", tech_id=technician_user.id
    )

    r_prog = client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={"status": "IN_PROGRESS", "resolution_note": "Working on pipe"},
        headers=_auth_header(technician_user),
    )
    assert r_prog.status_code == 200
    assert r_prog.json()["status"] == "IN_PROGRESS"

    # RESOLVED without proof rejected (400)
    r_no_proof = client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={"status": "RESOLVED", "resolution_note": "Missing proof"},
        headers=_auth_header(technician_user),
    )
    assert r_no_proof.status_code == 400
    db.refresh(issue)
    assert issue.status == "IN_PROGRESS"

    # RESOLVED with valid /uploads/ proof succeeds (200)
    r_res = client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={
            "status": "RESOLVED",
            "resolution_note": "Coupling tightened",
            "resolution_proof_url": "/uploads/repair_201.jpg",
        },
        headers=_auth_header(technician_user),
    )
    assert r_res.status_code == 200
    assert r_res.json()["status"] == "RESOLVED"


@pytest.mark.parametrize("disallowed_status", ["CLOSED", "SUBMITTED", "ASSIGNED", "REOPENED"])
def test_assigned_technician_cannot_set_disallowed_statuses(
    client, db, department, student_a, technician_user, disallowed_status
):
    """Assigned technician must receive HTTP 403 for CLOSED, SUBMITTED, ASSIGNED, and REOPENED."""
    issue = _make_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        status="IN_PROGRESS",
        tech_id=technician_user.id,
    )

    resp = client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={"status": disallowed_status, "resolution_note": "Attempt disallowed transition"},
        headers=_auth_header(technician_user),
    )
    assert resp.status_code == 403
    db.refresh(issue)
    assert issue.status == "IN_PROGRESS"


def test_unauthorized_technician_remains_blocked(
    client, db, department, student_a, technician_user
):
    """Another technician or unassigned technician cannot transition the issue."""
    other_tech = _make_user(
        db,
        full_name="Other Tech",
        email="other_plumb@campus.edu",
        role="TECHNICIAN",
        dept_id=department.id,
        trade="PLUMBING",
    )

    assigned_issue = _make_issue(
        db, dept_id=department.id, reporter_id=student_a.id, status="ASSIGNED", tech_id=technician_user.id
    )
    for target in ("IN_PROGRESS", "RESOLVED", "CLOSED"):
        payload = {"status": target}
        if target == "RESOLVED":
            payload["resolution_proof_url"] = "/uploads/other.jpg"
        assert client.put(
            f"/api/v1/staff/issues/{assigned_issue.id}/status",
            json=payload,
            headers=_auth_header(other_tech),
        ).status_code == 403

    unassigned_issue = _make_issue(
        db, dept_id=department.id, reporter_id=student_a.id, status="SUBMITTED", tech_id=None
    )
    assert client.put(
        f"/api/v1/staff/issues/{unassigned_issue.id}/status",
        json={"status": "IN_PROGRESS"},
        headers=_auth_header(technician_user),
    ).status_code == 400
    assert client.put(
        f"/api/v1/staff/issues/{unassigned_issue.id}/status",
        json={"status": "RESOLVED", "resolution_proof_url": "/uploads/unassigned.jpg"},
        headers=_auth_header(technician_user),
    ).status_code == 403


def test_supervisor_admin_hod_teacher_and_proof_workflows_unchanged(
    client, db, department, student_a, teacher_same_dept, hod_user, technician_user, supervisor_user, admin_user
):
    """Supervisor/Admin status transitions, POST /proof, and Teacher/HOD /verify workflows stay functional."""
    issue = _make_issue(
        db, dept_id=department.id, reporter_id=student_a.id, status="IN_PROGRESS", tech_id=technician_user.id
    )

    # POST /proof marks RESOLVED
    proof_resp = client.post(
        f"/api/v1/staff/issues/{issue.id}/proof",
        data={"photo_url": "/uploads/tech_fix.png", "resolution_note": "Pipe fixed"},
        headers=_auth_header(technician_user),
    )
    assert proof_resp.status_code == 200
    assert proof_resp.json()["status"] == "RESOLVED"

    # Teacher reopens via /verify
    reopen_resp = client.post(
        f"/api/v1/issues/{issue.id}/verify",
        json={"action": "REOPEN", "feedback_comment": "Needs second check"},
        headers=_auth_header(teacher_same_dept),
    )
    assert reopen_resp.status_code == 200
    assert reopen_resp.json()["status"] == "REOPENED"

    # Supervisor can still set ASSIGNED / REOPENED via /status
    assert client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={"status": "ASSIGNED"},
        headers=_auth_header(supervisor_user),
    ).status_code == 200

    # Admin can set RESOLVED (proof URL already exists or provided) and CLOSED
    assert client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={"status": "RESOLVED", "resolution_proof_url": "/uploads/admin_check.png"},
        headers=_auth_header(admin_user),
    ).status_code == 200

    # HOD verifies and closes via /verify
    hod_verify = client.post(
        f"/api/v1/issues/{issue.id}/verify",
        json={"action": "ACCEPT", "star_rating": 5, "feedback_comment": "HOD approved"},
        headers=_auth_header(hod_user),
    )
    assert hod_verify.status_code == 200
    assert hod_verify.json()["status"] == "CLOSED"
