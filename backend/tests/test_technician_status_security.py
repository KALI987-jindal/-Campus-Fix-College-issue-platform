"""
Phase 5 Security Hardening Regression Tests:
Technician Authorization, Status Validation, and Resolution Proof Enforcement on /api/v1/staff/issues/{id}/status.
"""

from datetime import datetime, timedelta
import pytest

from app.models.issue import Issue
from tests.conftest import _auth_header, _make_user


@pytest.fixture()
def tech_electrician(db, department):
    """Second technician with ELECTRICAL trade specialty."""
    return _make_user(
        db,
        full_name="Tech Electrician",
        email="elec_tech@campus.edu",
        role="TECHNICIAN",
        dept_id=department.id,
        trade="ELECTRICAL",
    )


def _create_issue(db, *, dept_id, reporter_id, trade="PLUMBING", status="SUBMITTED", tech_id=None, proof_url=None):
    issue = Issue(
        title=f"{trade} Issue ({status})",
        description="Test issue for status workflow security",
        scope="DEPARTMENT_ONLY",
        academic_department_id=dept_id,
        service_trade=trade,
        priority="HIGH",
        status=status,
        reported_by_user_id=reporter_id,
        assigned_technician_id=tech_id,
        resolution_proof_url=proof_url,
        location_room_or_block="Block A, Room 105",
        sla_deadline=datetime.utcnow() + timedelta(hours=12),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


def test_assigned_technician_permitted_transitions_with_proof(
    client, db, department, student_a, technician_user
):
    """Assigned technician can move ASSIGNED -> IN_PROGRESS and IN_PROGRESS -> RESOLVED with proof."""
    issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        trade="PLUMBING",
        status="ASSIGNED",
        tech_id=technician_user.id,
    )

    start_resp = client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={"status": "in_progress", "resolution_note": "Started pipe work"},
        headers=_auth_header(technician_user),
    )
    assert start_resp.status_code == 200
    assert start_resp.json()["status"] == "IN_PROGRESS"

    resolve_resp = client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={
            "status": "RESOLVED",
            "resolution_note": "Replaced joint",
            "resolution_proof_url": "/uploads/fixed_joint.png",
        },
        headers=_auth_header(technician_user),
    )
    assert resolve_resp.status_code == 200
    assert resolve_resp.json()["status"] == "RESOLVED"
    db.refresh(issue)
    assert issue.status == "RESOLVED"
    assert issue.resolution_proof_url == "/uploads/fixed_joint.png"
    assert issue.resolved_at is not None


@pytest.mark.parametrize("target_status", ["SUBMITTED", "ASSIGNED", "IN_PROGRESS", "RESOLVED", "REOPENED", "CLOSED"])
def test_other_technician_cannot_update_assigned_issue_with_any_status(
    client, db, department, student_a, technician_user, tech_electrician, target_status
):
    """A technician cannot update an issue assigned to a different technician using any status."""
    issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        trade="PLUMBING",
        status="ASSIGNED",
        tech_id=technician_user.id,
    )
    payload = {"status": target_status}
    if target_status == "RESOLVED":
        payload["resolution_proof_url"] = "/uploads/forged.png"

    resp = client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json=payload,
        headers=_auth_header(tech_electrician),
    )
    assert resp.status_code == 403
    db.refresh(issue)
    assert issue.status == "ASSIGNED"


@pytest.mark.parametrize("target_status", ["SUBMITTED", "ASSIGNED", "RESOLVED", "REOPENED", "CLOSED"])
def test_technician_cannot_bypass_assignment_on_unassigned_issue(
    client, db, department, student_a, technician_user, tech_electrician, target_status
):
    """Unassigned issues cannot be transitioned by technicians via SUBMITTED, RESOLVED, or other statuses."""
    # Even a matching-trade technician cannot bypass assignment via PUT /status
    same_trade_issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        trade="PLUMBING",
        status="SUBMITTED",
        tech_id=None,
    )
    payload = {"status": target_status}
    if target_status == "RESOLVED":
        payload["resolution_proof_url"] = "/uploads/bypass.png"

    r_same = client.put(
        f"/api/v1/staff/issues/{same_trade_issue.id}/status",
        json=payload,
        headers=_auth_header(technician_user),
    )
    assert r_same.status_code == 403
    db.refresh(same_trade_issue)
    assert same_trade_issue.status == "SUBMITTED"

    # Wrong-trade technician also rejected with 403
    r_other = client.put(
        f"/api/v1/staff/issues/{same_trade_issue.id}/status",
        json=payload,
        headers=_auth_header(tech_electrician),
    )
    assert r_other.status_code == 403


def test_technician_and_staff_cannot_mark_resolved_without_proof(
    client, db, department, student_a, technician_user, supervisor_user, admin_user
):
    """Setting status=RESOLVED via PUT /status without resolution_proof_url must fail."""
    issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        trade="PLUMBING",
        status="IN_PROGRESS",
        tech_id=technician_user.id,
    )

    for actor in (technician_user, supervisor_user, admin_user):
        resp = client.put(
            f"/api/v1/staff/issues/{issue.id}/status",
            json={"status": "RESOLVED", "resolution_note": "No proof attached"},
            headers=_auth_header(actor),
        )
        assert resp.status_code == 400
        assert "proof" in resp.json()["detail"].lower()
        db.refresh(issue)
        assert issue.status == "IN_PROGRESS"

    # Whitespace-only resolution_proof_url must also be rejected
    blank_resp = client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={"status": "RESOLVED", "resolution_proof_url": "   "},
        headers=_auth_header(technician_user),
    )
    assert blank_resp.status_code == 400


@pytest.mark.parametrize("bad_status", ["BOGUS", "INVALID_STATE", "", "   ", "DELETED"])
def test_invalid_status_strings_rejected_with_422(
    client, db, department, student_a, technician_user, bad_status
):
    """Invalid status values must be rejected with HTTP 422 validation error."""
    issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        trade="PLUMBING",
        status="ASSIGNED",
        tech_id=technician_user.id,
    )
    resp = client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={"status": bad_status},
        headers=_auth_header(technician_user),
    )
    assert resp.status_code == 422
    db.refresh(issue)
    assert issue.status == "ASSIGNED"


def test_existing_proof_upload_and_hod_verification_remain_functional(
    client, db, department, student_a, technician_user, hod_user, supervisor_user, admin_user
):
    """End-to-end proof upload (/proof) and HOD verification (/verify) continue working cleanly."""
    issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        trade="PLUMBING",
        status="IN_PROGRESS",
        tech_id=technician_user.id,
    )

    # Proof upload marks issue RESOLVED
    proof_resp = client.post(
        f"/api/v1/staff/issues/{issue.id}/proof",
        data={"photo_url": "/uploads/repair_done.png", "resolution_note": "Pipe sealed"},
        headers=_auth_header(technician_user),
    )
    assert proof_resp.status_code == 200
    assert proof_resp.json()["status"] == "RESOLVED"

    # HOD can reopen via /verify, then ADMIN/SUPERVISOR can mark RESOLVED if proof already exists or is supplied
    reopen_resp = client.post(
        f"/api/v1/issues/{issue.id}/verify",
        json={"action": "REOPEN", "feedback_comment": "Minor drip remains"},
        headers=_auth_header(hod_user),
    )
    assert reopen_resp.status_code == 200
    assert reopen_resp.json()["status"] == "REOPENED"

    # Supervisor/Admin can mark ASSIGNED / REOPENED / RESOLVED (with proof) via /status
    assert client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={"status": "ASSIGNED"},
        headers=_auth_header(supervisor_user),
    ).status_code == 200

    assert client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={"status": "RESOLVED", "resolution_proof_url": "/uploads/repaired_v2.png"},
        headers=_auth_header(admin_user),
    ).status_code == 200

    # HOD accepts & closes via /verify
    accept_resp = client.post(
        f"/api/v1/issues/{issue.id}/verify",
        json={"action": "ACCEPT", "star_rating": 5, "feedback_comment": "Verified complete"},
        headers=_auth_header(hod_user),
    )
    assert accept_resp.status_code == 200
    assert accept_resp.json()["status"] == "CLOSED"
