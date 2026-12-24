"""
Phase 3 Security Hardening Regression Tests: Staff-Only Comment Authoring & Visibility.

Covers:
1. Students blocked from creating staff-only notes (403)
2. Teachers and authorized staff allowed to create staff-only notes (200)
3. Staff-only comments hidden from students in issue details and feed
4. Staff-only comments visible to authorized faculty/staff
5. Ordinary comments remain visible per existing permissions
6. Cross-department users blocked from viewing restricted comments
7. Existing ordinary comment creation & display preserved
"""

from datetime import datetime, timedelta
import pytest

from app.models.issue import Issue
from app.models.interactions import Comment
from tests.conftest import _auth_header, _make_user


@pytest.fixture()
def cse_issue(db, department, student_a, technician_user):
    """Create a CSE DEPARTMENT_ONLY issue accessible to CSE students/faculty and staff."""
    issue = Issue(
        title="Lab 101 Leaking Sink",
        description="Sink trap dripping",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="PLUMBING",
        priority="HIGH",
        status="ASSIGNED",
        reported_by_user_id=student_a.id,
        assigned_technician_id=technician_user.id,
        location_room_or_block="Block A, Lab 101",
        sla_deadline=datetime.utcnow() + timedelta(hours=12),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


def test_student_cannot_create_staff_only_note(client, db, student_a, cse_issue):
    """Students must receive HTTP 403 when attempting to create a staff-only comment."""
    resp = client.post(
        f"/api/v1/issues/{cse_issue.id}/comments",
        json={"message": "Forged staff note", "is_staff_only_note": True},
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 403
    assert db.query(Comment).filter(Comment.issue_id == cse_issue.id).count() == 0


def test_teacher_and_staff_can_create_staff_only_notes(
    client, db, teacher_same_dept, hod_user, technician_user, supervisor_user, admin_user, cse_issue
):
    """Teachers, HODs, Technicians, Supervisors, and Admins can create staff-only notes."""
    for actor in (teacher_same_dept, hod_user, technician_user, supervisor_user, admin_user):
        resp = client.post(
            f"/api/v1/issues/{cse_issue.id}/comments",
            json={"message": f"  Internal note by {actor.role}  ", "is_staff_only_note": True},
            headers=_auth_header(actor),
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["is_staff_only_note"] is True
        assert body["message"] == f"Internal note by {actor.role}"
        assert body["user_role"] == actor.role

    assert db.query(Comment).filter(Comment.issue_id == cse_issue.id, Comment.is_staff_only_note == True).count() == 5


def test_students_cannot_see_staff_only_comments_in_details_or_feed(
    client, db, student_a, student_b, teacher_same_dept, supervisor_user, cse_issue
):
    """Staff-only comments (including assignment logs) must be stripped from student responses."""
    public_comment = Comment(
        issue_id=cse_issue.id,
        user_id=student_a.id,
        message="Water still dripping near sink.",
        is_staff_only_note=False,
    )
    staff_comment = Comment(
        issue_id=cse_issue.id,
        user_id=teacher_same_dept.id,
        message="[INTERNAL]: Check valve pressure before lab exam.",
        is_staff_only_note=True,
    )
    assignment_comment = Comment(
        issue_id=cse_issue.id,
        user_id=supervisor_user.id,
        message="[ASSIGNMENT]: Supervisor assigned task.",
        is_staff_only_note=True,
    )
    db.add_all([public_comment, staff_comment, assignment_comment])
    db.commit()

    # Check detail endpoint as reporter and peer same-dept student
    for student in (student_a, student_b):
        detail = client.get(
            f"/api/v1/issues/{cse_issue.id}",
            headers=_auth_header(student),
        )
        assert detail.status_code == 200
        messages = [c["message"] for c in detail.json()["comments"]]
        assert messages == ["Water still dripping near sink."]

        # Check feed endpoint as student
        feed = client.get("/api/v1/issues?scope_view=ALL", headers=_auth_header(student))
        assert feed.status_code == 200
        matching = [i for i in feed.json() if i["id"] == cse_issue.id][0]
        assert [c["message"] for c in matching["comments"]] == ["Water still dripping near sink."]


def test_authorized_staff_can_see_staff_only_and_ordinary_comments(
    client, db, student_a, teacher_same_dept, hod_user, technician_user, supervisor_user, admin_user, cse_issue
):
    """Same-dept faculty and staff roles see both ordinary and staff-only comments."""
    db.add_all([
        Comment(
            issue_id=cse_issue.id,
            user_id=student_a.id,
            message="Public update",
            is_staff_only_note=False,
        ),
        Comment(
            issue_id=cse_issue.id,
            user_id=supervisor_user.id,
            message="Staff-only dispatch remark",
            is_staff_only_note=True,
        ),
    ])
    db.commit()

    for staff in (teacher_same_dept, hod_user, technician_user, supervisor_user, admin_user):
        detail = client.get(f"/api/v1/issues/{cse_issue.id}", headers=_auth_header(staff))
        assert detail.status_code == 200
        messages = {c["message"] for c in detail.json()["comments"]}
        assert messages == {"Public update", "Staff-only dispatch remark"}

        feed = client.get("/api/v1/issues?scope_view=ALL", headers=_auth_header(staff))
        assert feed.status_code == 200
        matching = [i for i in feed.json() if i["id"] == cse_issue.id][0]
        assert {c["message"] for c in matching["comments"]} == {"Public update", "Staff-only dispatch remark"}

    # Technician / Supervisor also keep seeing staff-only notes on /staff/my-tasks
    for workboard_user in (technician_user, supervisor_user, admin_user):
        tasks_resp = client.get("/api/v1/staff/my-tasks", headers=_auth_header(workboard_user))
        assert tasks_resp.status_code == 200
        matching_task = [t for t in tasks_resp.json() if t["id"] == cse_issue.id][0]
        assert {c["message"] for c in matching_task["comments"]} == {"Public update", "Staff-only dispatch remark"}


def test_cross_department_users_cannot_see_restricted_comments(
    client, db, department_b, teacher_other_dept, supervisor_user, cse_issue
):
    """Cross-department teachers and students cannot access another department's restricted comments."""
    db.add(
        Comment(
            issue_id=cse_issue.id,
            user_id=supervisor_user.id,
            message="Confidential CSE internal note",
            is_staff_only_note=True,
        )
    )
    db.commit()

    me_student = _make_user(
        db,
        full_name="ME Student",
        email="me_stud_comm@campus.edu",
        role="STUDENT",
        dept_id=department_b.id,
    )

    for outsider in (teacher_other_dept, me_student):
        assert client.get(f"/api/v1/issues/{cse_issue.id}", headers=_auth_header(outsider)).status_code == 403
        feed = client.get("/api/v1/issues?scope_view=ALL", headers=_auth_header(outsider)).json()
        assert all(i["id"] != cse_issue.id for i in feed)


def test_ordinary_comment_creation_and_display_preserved(client, student_a, student_b, cse_issue):
    """Ordinary comments (is_staff_only_note=False or omitted) work normally for permitted users."""
    post_resp = client.post(
        f"/api/v1/issues/{cse_issue.id}/comments",
        json={"message": "  Please fix before morning class.  "},
        headers=_auth_header(student_a),
    )
    assert post_resp.status_code == 200
    created = post_resp.json()
    assert created["user_id"] == student_a.id
    assert created["user_name"] == student_a.full_name
    assert created["user_role"] == "STUDENT"
    assert created["message"] == "Please fix before morning class."
    assert created["is_staff_only_note"] is False
    assert created["created_at"]

    detail = client.get(f"/api/v1/issues/{cse_issue.id}", headers=_auth_header(student_b))
    assert detail.status_code == 200
    assert [c["message"] for c in detail.json()["comments"]] == ["Please fix before morning class."]
