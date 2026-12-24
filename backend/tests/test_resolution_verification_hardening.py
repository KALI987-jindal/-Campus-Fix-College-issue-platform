"""
Phase 10 Security Hardening Regression Tests:
Resolution Verification State Guard and Star Rating Bounds on POST /api/v1/issues/{id}/verify.
"""

from datetime import datetime, timedelta
import pytest

from app.models.issue import Issue
from tests.conftest import _auth_header


def _create_issue(db, *, reporter_id, dept_id, status="RESOLVED", tech_id=None):
    issue = Issue(
        title=f"Verification Test Issue ({status})",
        description="Testing verify endpoint preconditions and rating bounds",
        scope="DEPARTMENT_ONLY",
        academic_department_id=dept_id,
        service_trade="ELECTRICAL",
        priority="MEDIUM",
        status=status,
        reported_by_user_id=reporter_id,
        assigned_technician_id=tech_id,
        resolution_proof_url="/uploads/fix_proof.png" if status == "RESOLVED" else None,
        location_room_or_block="Block A, Room 201",
        sla_deadline=datetime.utcnow() + timedelta(hours=24),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


def test_accept_and_reopen_on_resolved_issue_succeed(
    client, db, department, student_a, teacher_same_dept
):
    """ACCEPT and REOPEN succeed on RESOLVED issues with valid permissions."""
    resolved_for_accept = _create_issue(db, reporter_id=student_a.id, dept_id=department.id, status="RESOLVED")
    r_accept = client.post(
        f"/api/v1/issues/{resolved_for_accept.id}/verify",
        json={"action": "ACCEPT", "star_rating": 5, "feedback_comment": "Works well"},
        headers=_auth_header(student_a),
    )
    assert r_accept.status_code == 200
    assert r_accept.json()["status"] == "CLOSED"
    db.refresh(resolved_for_accept)
    assert resolved_for_accept.status == "CLOSED"
    assert resolved_for_accept.star_rating == 5
    assert resolved_for_accept.closed_at is not None

    resolved_for_reopen = _create_issue(db, reporter_id=student_a.id, dept_id=department.id, status="RESOLVED")
    r_reopen = client.post(
        f"/api/v1/issues/{resolved_for_reopen.id}/verify",
        json={"action": "REOPEN", "feedback_comment": "Still flickering"},
        headers=_auth_header(teacher_same_dept),
    )
    assert r_reopen.status_code == 200
    assert r_reopen.json()["status"] == "REOPENED"
    db.refresh(resolved_for_reopen)
    assert resolved_for_reopen.status == "REOPENED"
    assert resolved_for_reopen.priority == "HIGH"


@pytest.mark.parametrize("non_resolved_status", ["SUBMITTED", "ASSIGNED", "IN_PROGRESS", "REOPENED", "CLOSED"])
@pytest.mark.parametrize("action", ["ACCEPT", "REOPEN"])
def test_verify_rejected_when_issue_is_not_resolved(
    client, db, department, student_a, teacher_same_dept, non_resolved_status, action
):
    """ACCEPT and REOPEN must be rejected when issue status is not RESOLVED, leaving state untouched."""
    issue = _create_issue(db, reporter_id=student_a.id, dept_id=department.id, status=non_resolved_status)
    payload = {"action": action, "feedback_comment": "Premature verify"}
    if action == "ACCEPT":
        payload["star_rating"] = 5

    for caller in (student_a, teacher_same_dept):
        resp = client.post(
            f"/api/v1/issues/{issue.id}/verify",
            json=payload,
            headers=_auth_header(caller),
        )
        assert resp.status_code == 400
        db.refresh(issue)
        assert issue.status == non_resolved_status
        assert issue.star_rating is None
        assert issue.closed_at is None


@pytest.mark.parametrize("valid_rating", [1, 5, None])
def test_valid_boundary_and_optional_star_ratings_accepted(
    client, db, department, student_a, valid_rating
):
    """Ratings 1, 5, and None (omitted) are accepted on RESOLVED issues."""
    issue = _create_issue(db, reporter_id=student_a.id, dept_id=department.id, status="RESOLVED")
    payload = {"action": "ACCEPT"}
    if valid_rating is not None:
        payload["star_rating"] = valid_rating

    resp = client.post(
        f"/api/v1/issues/{issue.id}/verify",
        json=payload,
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "CLOSED"
    db.refresh(issue)
    assert issue.star_rating == valid_rating


@pytest.mark.parametrize("invalid_rating", [-50, -1, 0, 6, 100])
def test_out_of_range_star_ratings_rejected_without_mutating_issue(
    client, db, department, student_a, invalid_rating
):
    """Ratings below 1 or above 5 must be rejected with 422 without changing status or rating."""
    issue = _create_issue(db, reporter_id=student_a.id, dept_id=department.id, status="RESOLVED")
    resp = client.post(
        f"/api/v1/issues/{issue.id}/verify",
        json={"action": "ACCEPT", "star_rating": invalid_rating, "feedback_comment": "Bad rating"},
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 422
    db.refresh(issue)
    assert issue.status == "RESOLVED"
    assert issue.star_rating is None
    assert issue.closed_at is None


def test_unauthorized_users_cannot_verify_resolved_or_non_resolved_issues(
    client, db, department, student_a, student_b, teacher_other_dept, technician_user
):
    """Unauthorized callers receive 403 without mutating the issue."""
    resolved = _create_issue(
        db, reporter_id=student_a.id, dept_id=department.id, status="RESOLVED", tech_id=technician_user.id
    )
    submitted = _create_issue(db, reporter_id=student_a.id, dept_id=department.id, status="SUBMITTED")

    for target in (resolved, submitted):
        for outsider in (student_b, teacher_other_dept, technician_user):
            resp = client.post(
                f"/api/v1/issues/{target.id}/verify",
                json={"action": "ACCEPT", "star_rating": 4},
                headers=_auth_header(outsider),
            )
            assert resp.status_code == 403
            db.refresh(target)
            assert target.star_rating is None
