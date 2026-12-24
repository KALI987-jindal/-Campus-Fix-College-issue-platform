"""
Unit & Integration Tests for CampusFix Issues Router:
Creation, SLA Deadlines, Visibility Scoping, and Upvotes (/api/v1/issues).
"""

from datetime import datetime, timedelta
import pytest

from app.models.issue import Issue
from app.models.interactions import Upvote
from tests.conftest import _auth_header


def test_issues_unauthenticated_blocked(client):
    """Unauthenticated requests to protected issue endpoints must return HTTP 401."""
    assert client.get("/api/v1/issues").status_code == 401
    assert client.post(
        "/api/v1/issues",
        json={
            "title": "Test",
            "description": "Desc",
            "academic_department_id": 1,
            "location_room_or_block": "Room 101",
        },
    ).status_code == 401
    assert client.get("/api/v1/issues/1").status_code == 401
    assert client.post("/api/v1/issues/1/upvote").status_code == 401


def test_create_issue_success_and_anonymous_masking(client, db, student_a, department):
    """Creating an issue normalizes text fields, sets defaults, and supports anonymous mode."""
    resp = client.post(
        "/api/v1/issues",
        json={
            "title": "  Broken Projector  ",
            "description": "  No HDMI signal in Lab 1  ",
            "scope": "department_only",
            "academic_department_id": department.id,
            "service_trade": "it",
            "priority": "medium",
            "location_room_or_block": "  Block A, Room 101  ",
            "is_anonymous": True,
        },
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 200

    data = resp.json()
    assert data["title"] == "Broken Projector"
    assert data["description"] == "No HDMI signal in Lab 1"
    assert data["scope"] == "DEPARTMENT_ONLY"
    assert data["service_trade"] == "IT"
    assert data["priority"] == "MEDIUM"
    assert data["status"] == "SUBMITTED"
    assert data["location_room_or_block"] == "Block A, Room 101"
    assert data["is_anonymous"] is True
    assert data["reported_by_name"] == "Anonymous Student"
    assert data["is_faculty_private"] is False
    assert data["is_sla_breached"] is False
    assert data["upvotes_count"] == 0
    assert db.query(Issue).count() == 1


def test_create_issue_invalid_department_and_validation(client, student_a):
    """Invalid department ID returns 400; missing required fields return 422."""
    bad_dept = client.post(
        "/api/v1/issues",
        json={
            "title": "Broken Bench",
            "description": "Bench leg cracked",
            "academic_department_id": 99999,
            "location_room_or_block": "Room 105",
        },
        headers=_auth_header(student_a),
    )
    assert bad_dept.status_code == 400
    assert bad_dept.json()["detail"] == "Invalid academic department ID"

    missing_fields = client.post(
        "/api/v1/issues",
        json={"title": "Incomplete"},
        headers=_auth_header(student_a),
    )
    assert missing_fields.status_code == 422


def test_create_issue_faculty_room_permissions(
    client, student_a, technician_user, teacher_same_dept, department
):
    """Only TEACHER, HOD, and ADMIN may report FACULTY_ROOM issues; students/techs get 403."""
    payload = {
        "title": "Staff Lounge AC Leak",
        "description": "Water dripping near desks",
        "scope": "FACULTY_ROOM",
        "academic_department_id": department.id,
        "service_trade": "ELECTRICAL",
        "priority": "HIGH",
        "location_room_or_block": "Faculty Cabin A-204",
        "teacher_availability_slot": "2:00 PM - 3:30 PM",
    }

    for blocked_user in [student_a, technician_user]:
        resp = client.post("/api/v1/issues", json=payload, headers=_auth_header(blocked_user))
        assert resp.status_code == 403
        assert "Faculty Room" in resp.json()["detail"]

    ok_resp = client.post(
        "/api/v1/issues", json=payload, headers=_auth_header(teacher_same_dept)
    )
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["scope"] == "FACULTY_ROOM"
    assert body["is_faculty_private"] is True
    assert body["teacher_availability_slot"] == "2:00 PM - 3:30 PM"


@pytest.mark.parametrize(
    "actor_fixture,requested_priority,expected_priority,expected_delta",
    [
        ("teacher_same_dept", "LECTURE_CRITICAL", "LECTURE_CRITICAL", timedelta(minutes=15)),
        ("student_a", "LECTURE_CRITICAL", "HIGH", timedelta(hours=12)),
        ("student_a", "CRITICAL", "CRITICAL", timedelta(hours=2)),
        ("student_a", "HIGH", "HIGH", timedelta(hours=12)),
        ("student_a", "MEDIUM", "MEDIUM", timedelta(hours=24)),
        ("student_a", "LOW", "LOW", timedelta(hours=72)),
    ],
)
def test_create_issue_sla_deadlines_and_role_downgrade(
    request, client, department, actor_fixture, requested_priority, expected_priority, expected_delta
):
    """SLA deadlines match priority tiers, and student LECTURE_CRITICAL requests downgrade to HIGH."""
    actor = request.getfixturevalue(actor_fixture)
    resp = client.post(
        "/api/v1/issues",
        json={
            "title": f"Priority {requested_priority} Issue",
            "description": "SLA verification test",
            "scope": "DEPARTMENT_ONLY",
            "academic_department_id": department.id,
            "service_trade": "IT",
            "priority": requested_priority,
            "location_room_or_block": "Room 301",
        },
        headers=_auth_header(actor),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["priority"] == expected_priority

    created_at = datetime.fromisoformat(data["created_at"])
    sla_deadline = datetime.fromisoformat(data["sla_deadline"])
    diff = sla_deadline - created_at
    assert abs(diff - expected_delta) <= timedelta(seconds=10)


def test_issue_scoping_blocks_faculty_and_other_dept_feeds(
    client, db, department, department_b, student_a, teacher_same_dept, teacher_other_dept
):
    """Students never see FACULTY_ROOM or other-department tickets; teachers only see own dept + campus."""
    now = datetime.utcnow()
    cse_dept_issue = Issue(
        title="CSE Classroom Fan",
        description="Fan noisy",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="ELECTRICAL",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="A-101",
        sla_deadline=now + timedelta(hours=24),
    )
    cse_faculty_issue = Issue(
        title="CSE Faculty Room Printer",
        description="Paper jam",
        scope="FACULTY_ROOM",
        academic_department_id=department.id,
        service_trade="IT",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=teacher_same_dept.id,
        is_faculty_private=True,
        location_room_or_block="Cabin A-202",
        sla_deadline=now + timedelta(hours=12),
    )
    me_dept_issue = Issue(
        title="ME Lathe Machine",
        description="Belt loose",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department_b.id,
        service_trade="GENERAL",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=teacher_other_dept.id,
        location_room_or_block="B-101",
        sla_deadline=now + timedelta(hours=12),
    )
    me_faculty_issue = Issue(
        title="ME Faculty Cabin Door",
        description="Lock stuck",
        scope="FACULTY_ROOM",
        academic_department_id=department_b.id,
        service_trade="CIVIL_CARPENTRY",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=teacher_other_dept.id,
        is_faculty_private=True,
        location_room_or_block="Cabin B-205",
        sla_deadline=now + timedelta(hours=24),
    )
    campus_issue = Issue(
        title="Main Canteen Water Cooler",
        description="Not cooling",
        scope="CAMPUS_WIDE",
        academic_department_id=department.id,
        service_trade="PLUMBING",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="Amenities Block",
        sla_deadline=now + timedelta(hours=24),
    )
    db.add_all([cse_dept_issue, cse_faculty_issue, me_dept_issue, me_faculty_issue, campus_issue])
    db.commit()
    for iss in [cse_dept_issue, cse_faculty_issue, me_dept_issue, me_faculty_issue, campus_issue]:
        db.refresh(iss)

    # Student in CSE sees only CSE DEPARTMENT_ONLY + CAMPUS_WIDE
    s_titles = {i["title"] for i in client.get("/api/v1/issues?scope_view=ALL", headers=_auth_header(student_a)).json()}
    assert s_titles == {"CSE Classroom Fan", "Main Canteen Water Cooler"}

    # Student blocked from direct GET on confidential faculty issue
    direct_fac = client.get(f"/api/v1/issues/{cse_faculty_issue.id}", headers=_auth_header(student_a))
    assert direct_fac.status_code == 403
    assert "confidential faculty room issue" in direct_fac.json()["detail"]

    # Nonexistent issue -> 404
    assert client.get("/api/v1/issues/99999", headers=_auth_header(student_a)).status_code == 404

    # CSE teacher sees CSE dept + CSE faculty + CAMPUS_WIDE (never ME dept or ME faculty)
    t_titles = {i["title"] for i in client.get("/api/v1/issues?scope_view=ALL", headers=_auth_header(teacher_same_dept)).json()}
    assert t_titles == {"CSE Classroom Fan", "CSE Faculty Room Printer", "Main Canteen Water Cooler"}

    # ME teacher querying FACULTY_ROOM sees only ME faculty issue
    me_fac_titles = {i["title"] for i in client.get("/api/v1/issues?scope_view=FACULTY_ROOM", headers=_auth_header(teacher_other_dept)).json()}
    assert me_fac_titles == {"ME Faculty Cabin Door"}


def test_issue_upvote_toggle_duplicate_prevention_and_not_found(
    client, db, department, student_a, student_b, teacher_same_dept
):
    """Repeated upvote by same user toggles off instead of double-counting; distinct users sum cleanly."""
    issue = Issue(
        title="Corridor Lighting Fault",
        description="Dark corridor",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="ELECTRICAL",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="A-2nd Floor",
        sla_deadline=datetime.utcnow() + timedelta(hours=12),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)

    # First vote by student_b -> count=1
    r1 = client.post(f"/api/v1/issues/{issue.id}/upvote", headers=_auth_header(student_b))
    assert r1.status_code == 200
    assert r1.json() == {"issue_id": issue.id, "upvotes_count": 1, "upvoted": True}

    detail = client.get(f"/api/v1/issues/{issue.id}", headers=_auth_header(student_b)).json()
    assert detail["user_has_upvoted"] is True

    # Duplicate click by student_b toggles off -> count=0
    r2 = client.post(f"/api/v1/issues/{issue.id}/upvote", headers=_auth_header(student_b))
    assert r2.status_code == 200
    assert r2.json() == {"issue_id": issue.id, "upvotes_count": 0, "upvoted": False}
    assert db.query(Upvote).filter(Upvote.issue_id == issue.id).count() == 0

    # Two distinct voters -> count=2
    client.post(f"/api/v1/issues/{issue.id}/upvote", headers=_auth_header(student_b))
    r3 = client.post(f"/api/v1/issues/{issue.id}/upvote", headers=_auth_header(teacher_same_dept))
    assert r3.status_code == 200
    assert r3.json()["upvotes_count"] == 2
    assert db.query(Upvote).filter(Upvote.issue_id == issue.id).count() == 2

    # Missing issue -> 404
    missing = client.post("/api/v1/issues/99999/upvote", headers=_auth_header(student_a))
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Issue not found"
