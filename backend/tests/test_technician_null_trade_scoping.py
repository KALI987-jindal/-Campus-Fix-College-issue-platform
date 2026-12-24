"""
Phase 14 Security Hardening Regression Tests:
1. Technician with trade_specialty = NULL fail-closed scoping & staff authorization
2. Department isolation for STUDENT/TEACHER/HOD with academic_department_id = NULL
   and unauthorized cross-department CAMPUS_WIDE association
"""

from datetime import datetime, timedelta
import pytest

from app.models.department import Department
from app.models.issue import Issue
from tests.conftest import _auth_header, _make_user


VALID_UPLOAD_URL = "/uploads/303ecc9ed44f42c4980e90d33b613bd9.png"


@pytest.fixture()
def tech_no_trade(db):
    """Technician account registered without any trade_specialty (NULL)."""
    return _make_user(
        db,
        full_name="Unassigned Trade Tech",
        email="tech.nulltrade@campus.edu",
        role="TECHNICIAN",
        trade=None,
    )


@pytest.fixture()
def tech_empty_trade(db):
    """Technician account with whitespace/empty trade_specialty."""
    return _make_user(
        db,
        full_name="Blank Trade Tech",
        email="tech.blanktrade@campus.edu",
        role="TECHNICIAN",
        trade="   ",
    )


@pytest.fixture()
def multi_trade_issues(db, department, department_b, student_a, teacher_same_dept, technician_user, tech_no_trade):
    """Seed issues across trades, scopes, and technician assignments."""
    now = datetime.utcnow()
    unassigned_plumbing = Issue(
        title="Unassigned Plumbing Leak",
        description="Sink pipe leaking",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="PLUMBING",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="Block A Restroom",
        sla_deadline=now + timedelta(hours=12),
    )
    unassigned_it_faculty = Issue(
        title="Confidential Faculty Router Fault",
        description="Private faculty lounge Wi-Fi down",
        scope="FACULTY_ROOM",
        academic_department_id=department_b.id,
        service_trade="IT",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=teacher_same_dept.id,
        is_faculty_private=True,
        location_room_or_block="ME Faculty Cabin 201",
        sla_deadline=now + timedelta(hours=24),
    )
    assigned_to_plumbing_tech = Issue(
        title="Assigned To Suresh",
        description="Washbasin tap replacement",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="PLUMBING",
        priority="MEDIUM",
        status="ASSIGNED",
        reported_by_user_id=student_a.id,
        assigned_technician_id=technician_user.id,
        location_room_or_block="Block A, 1st Floor",
        sla_deadline=now + timedelta(hours=24),
    )
    assigned_to_null_trade_tech = Issue(
        title="Explicitly Assigned General Task",
        description="Door closer hinge adjustment",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="GENERAL",
        priority="LOW",
        status="ASSIGNED",
        reported_by_user_id=student_a.id,
        assigned_technician_id=tech_no_trade.id,
        location_room_or_block="Seminar Hall 1",
        sla_deadline=now + timedelta(hours=72),
    )

    all_items = [
        unassigned_plumbing,
        unassigned_it_faculty,
        assigned_to_plumbing_tech,
        assigned_to_null_trade_tech,
    ]
    db.add_all(all_items)
    db.commit()
    for item in all_items:
        db.refresh(item)

    return {
        "unassigned_plumbing": unassigned_plumbing,
        "unassigned_it_faculty": unassigned_it_faculty,
        "assigned_to_plumbing_tech": assigned_to_plumbing_tech,
        "assigned_to_null_trade_tech": assigned_to_null_trade_tech,
    }


def _issue_payload(*, dept_id, scope="DEPARTMENT_ONLY", title="Phase 14 Test Issue"):
    return {
        "title": title,
        "description": "Testing department isolation rules",
        "scope": scope,
        "academic_department_id": dept_id,
        "service_trade": "IT",
        "priority": "MEDIUM",
        "location_room_or_block": "Block B, Room 105",
    }


# ── Technician NULL / Empty Trade Tests ──────────────────────────────────────

def test_null_and_empty_trade_technician_only_sees_explicitly_assigned_issues_in_feed(
    client, tech_no_trade, tech_empty_trade, multi_trade_issues
):
    """A technician without a trade_specialty must NOT receive all campus issues on GET /api/v1/issues."""
    resp_null = client.get("/api/v1/issues", headers=_auth_header(tech_no_trade))
    assert resp_null.status_code == 200
    returned_ids = {item["id"] for item in resp_null.json()}
    assert returned_ids == {multi_trade_issues["assigned_to_null_trade_tech"].id}

    resp_blank = client.get("/api/v1/issues", headers=_auth_header(tech_empty_trade))
    assert resp_blank.status_code == 200
    assert resp_blank.json() == []


def test_null_trade_technician_blocked_on_direct_lookup_comments_and_upvotes(
    client, tech_no_trade, multi_trade_issues
):
    """NULL-trade technician cannot view, comment on, or upvote unassigned or other-tech issues."""
    for key in ("unassigned_plumbing", "unassigned_it_faculty", "assigned_to_plumbing_tech"):
        issue_id = multi_trade_issues[key].id
        assert client.get(f"/api/v1/issues/{issue_id}", headers=_auth_header(tech_no_trade)).status_code == 403
        assert (
            client.post(
                f"/api/v1/issues/{issue_id}/comments",
                json={"message": "Unauthorized probe"},
                headers=_auth_header(tech_no_trade),
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/issues/{issue_id}/upvote",
                headers=_auth_header(tech_no_trade),
            ).status_code
            == 403
        )

    # Explicitly assigned issue remains accessible per assignment policy
    own_id = multi_trade_issues["assigned_to_null_trade_tech"].id
    assert client.get(f"/api/v1/issues/{own_id}", headers=_auth_header(tech_no_trade)).status_code == 200


def test_null_trade_technician_staff_tasks_status_and_proof_authorization(
    client, tech_no_trade, multi_trade_issues
):
    """
    NULL-trade technician sees only assigned tasks in /staff/my-tasks,
    cannot update status or upload proof on unassigned/other-tech issues,
    and can complete explicitly assigned tasks.
    """
    tasks_resp = client.get("/api/v1/staff/my-tasks", headers=_auth_header(tech_no_trade))
    assert tasks_resp.status_code == 200
    task_ids = {t["id"] for t in tasks_resp.json()}
    assert task_ids == {multi_trade_issues["assigned_to_null_trade_tech"].id}

    for key in ("unassigned_plumbing", "unassigned_it_faculty", "assigned_to_plumbing_tech"):
        issue_id = multi_trade_issues[key].id
        assert (
            client.put(
                f"/api/v1/staff/issues/{issue_id}/status",
                json={"status": "RESOLVED", "resolution_proof_url": VALID_UPLOAD_URL},
                headers=_auth_header(tech_no_trade),
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/staff/issues/{issue_id}/proof",
                data={"photo_url": VALID_UPLOAD_URL, "resolution_note": "Bypass attempt"},
                headers=_auth_header(tech_no_trade),
            ).status_code
            == 403
        )

    # Explicitly assigned issue workflow works
    own_id = multi_trade_issues["assigned_to_null_trade_tech"].id
    assert (
        client.put(
            f"/api/v1/staff/issues/{own_id}/status",
            json={"status": "IN_PROGRESS"},
            headers=_auth_header(tech_no_trade),
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/staff/issues/{own_id}/proof",
            data={"photo_url": VALID_UPLOAD_URL, "resolution_note": "Adjusted door closer"},
            headers=_auth_header(tech_no_trade),
        ).status_code
        == 200
    )


def test_valid_trade_technician_scoping_preserved(
    client, technician_user, multi_trade_issues
):
    """Valid-trade technician sees own-trade and assigned issues, and is blocked from unrelated unassigned trades."""
    feed_resp = client.get("/api/v1/issues", headers=_auth_header(technician_user))
    assert feed_resp.status_code == 200
    feed_ids = {item["id"] for item in feed_resp.json()}
    assert multi_trade_issues["unassigned_plumbing"].id in feed_ids
    assert multi_trade_issues["assigned_to_plumbing_tech"].id in feed_ids
    assert multi_trade_issues["unassigned_it_faculty"].id not in feed_ids
    assert multi_trade_issues["assigned_to_null_trade_tech"].id not in feed_ids

    tasks_resp = client.get("/api/v1/staff/my-tasks", headers=_auth_header(technician_user))
    assert tasks_resp.status_code == 200
    task_ids = {item["id"] for item in tasks_resp.json()}
    assert multi_trade_issues["unassigned_plumbing"].id in task_ids
    assert multi_trade_issues["assigned_to_plumbing_tech"].id in task_ids
    assert multi_trade_issues["unassigned_it_faculty"].id not in task_ids

    assert (
        client.get(
            f"/api/v1/issues/{multi_trade_issues['unassigned_it_faculty'].id}",
            headers=_auth_header(technician_user),
        ).status_code
        == 403
    )


# ── Department Isolation Tests (NULL dept & cross-dept CAMPUS_WIDE) ──────────

@pytest.mark.parametrize("role", ["STUDENT", "TEACHER", "HOD"])
@pytest.mark.parametrize("scope", ["DEPARTMENT_ONLY", "FACULTY_ROOM"])
def test_null_department_user_cannot_create_department_scoped_issues(
    client, db, department, role, scope
):
    """STUDENT, TEACHER, or HOD with academic_department_id=NULL must get 403 for DEPARTMENT_ONLY or FACULTY_ROOM."""
    actor = _make_user(
        db,
        full_name=f"NoDept {role}",
        email=f"nodept_{role.lower()}_{scope.lower()}@campus.edu",
        role=role,
        dept_id=None,
    )
    resp = client.post(
        "/api/v1/issues",
        json=_issue_payload(dept_id=department.id, scope=scope),
        headers=_auth_header(actor),
    )
    assert resp.status_code == 403
    assert db.query(Issue).count() == 0


def test_users_cannot_associate_campus_wide_issue_with_other_academic_department(
    client, db, department, department_b, student_a, teacher_same_dept, hod_user
):
    """STUDENT, TEACHER, and HOD must receive 403 when filing CAMPUS_WIDE under another academic department (ME)."""
    nodept_student = _make_user(
        db,
        full_name="NoDept Campus Student",
        email="nodept_campus@campus.edu",
        role="STUDENT",
        dept_id=None,
    )
    for actor in (student_a, teacher_same_dept, hod_user, nodept_student):
        resp = client.post(
            "/api/v1/issues",
            json=_issue_payload(dept_id=department_b.id, scope="CAMPUS_WIDE", title=f"Spoofed {actor.role}"),
            headers=_auth_header(actor),
        )
        assert resp.status_code == 403
    assert db.query(Issue).count() == 0


def test_legitimate_campus_wide_and_department_owned_creation_preserved(
    client, db, department, department_b, student_a, teacher_same_dept, hod_user, admin_user, supervisor_user
):
    """
    Legitimate CAMPUS_WIDE workflows succeed under CENTRAL department or user's own department,
    valid own-department issues succeed, and ADMIN/SUPERVISOR retain cross-department access.
    """
    central_dept = Department(
        name="Central Campus & Shared Amenities",
        code="CENTRAL",
        building_name="University Central Campus",
    )
    db.add(central_dept)
    db.commit()
    db.refresh(central_dept)

    nodept_student = _make_user(
        db,
        full_name="NoDept Central Reporter",
        email="nodept_central@campus.edu",
        role="STUDENT",
        dept_id=None,
    )

    # All users (including academic_department_id=None) may file CAMPUS_WIDE against CENTRAL
    for actor in (student_a, teacher_same_dept, hod_user, nodept_student):
        resp = client.post(
            "/api/v1/issues",
            json=_issue_payload(dept_id=central_dept.id, scope="CAMPUS_WIDE", title=f"Central by {actor.email}"),
            headers=_auth_header(actor),
        )
        assert resp.status_code == 200
        assert resp.json()["scope"] == "CAMPUS_WIDE"

    # Users with a department may file CAMPUS_WIDE or DEPARTMENT_ONLY under their own department
    for actor in (student_a, teacher_same_dept, hod_user):
        assert (
            client.post(
                "/api/v1/issues",
                json=_issue_payload(dept_id=department.id, scope="CAMPUS_WIDE", title=f"OwnDept Campus {actor.role}"),
                headers=_auth_header(actor),
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/v1/issues",
                json=_issue_payload(dept_id=department.id, scope="DEPARTMENT_ONLY", title=f"OwnDept {actor.role}"),
                headers=_auth_header(actor),
            ).status_code
            == 200
        )

    # Faculty can create FACULTY_ROOM in own department
    assert (
        client.post(
            "/api/v1/issues",
            json=_issue_payload(dept_id=department.id, scope="FACULTY_ROOM", title="CSE Staff Room"),
            headers=_auth_header(teacher_same_dept),
        ).status_code
        == 200
    )

    # ADMIN and SUPERVISOR retain cross-department creation ability
    for staff in (admin_user, supervisor_user):
        assert (
            client.post(
                "/api/v1/issues",
                json=_issue_payload(dept_id=department_b.id, scope="DEPARTMENT_ONLY", title=f"Staff {staff.role}"),
                headers=_auth_header(staff),
            ).status_code
            == 200
        )
