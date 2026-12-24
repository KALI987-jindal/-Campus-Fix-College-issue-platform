"""
Phase 42 Regression & Hardening Tests:
Pydantic Request Schema Validation across Issue, Suggestion, Broadcast,
Department, Comment, Verification, Assignment, and Auth schemas.
"""

from datetime import datetime, timedelta
import pytest
from pydantic import ValidationError

from app.models.issue import Issue
from app.models.suggestion import Suggestion
from app.schemas.department import DepartmentCreate
from tests.conftest import _auth_header


def _seed_issue(db, *, reporter_id, dept_id, status="SUBMITTED", tech_id=None, trade="PLUMBING"):
    issue = Issue(
        title="Phase 42 Sample Issue",
        description="Initial seeded issue for validation tests",
        scope="DEPARTMENT_ONLY",
        academic_department_id=dept_id,
        service_trade=trade,
        priority="MEDIUM",
        status=status,
        reported_by_user_id=reporter_id,
        assigned_technician_id=tech_id,
        resolution_proof_url="/uploads/proof_ok.png" if status == "RESOLVED" else None,
        location_room_or_block="Block A, Room 101",
        sla_deadline=datetime.utcnow() + timedelta(hours=24),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


# ── 1. IssueCreate ───────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "field,bad_value",
    [
        ("title", ""),
        ("title", "   "),
        ("title", "T" * 151),
        ("description", ""),
        ("description", "   \n\t "),
        ("description", "D" * 5001),
        ("location_room_or_block", ""),
        ("location_room_or_block", "   "),
        ("location_room_or_block", "L" * 121),
        ("teacher_availability_slot", "S" * 101),
        ("scope", "GLOBAL"),
        ("scope", ""),
        ("service_trade", "ROCKET_SCIENCE"),
        ("service_trade", "   "),
        ("priority", "MEGA_URGENT"),
        ("priority", ""),
        ("academic_department_id", 0),
        ("academic_department_id", -3),
        ("academic_department_id", True),
        ("academic_department_id", False),
    ],
)
def test_issue_create_rejects_invalid_fields(client, student_a, department, field, bad_value):
    """IssueCreate must reject blank/overlong text, non-positive/bool IDs, and invalid enums with 422."""
    payload = {
        "title": "Valid Title",
        "description": "Valid description text",
        "scope": "DEPARTMENT_ONLY",
        "academic_department_id": department.id,
        "service_trade": "IT",
        "priority": "MEDIUM",
        "location_room_or_block": "Room 101",
    }
    payload[field] = bad_value
    resp = client.post("/api/v1/issues", json=payload, headers=_auth_header(student_a))
    assert resp.status_code == 422


def test_issue_create_rejects_extra_fields_and_preserves_valid_optional_blank_slot(
    client, student_a, teacher_same_dept, department
):
    """IssueCreate rejects unexpected keys while normalizing valid inputs and blank optional slots."""
    extra_resp = client.post(
        "/api/v1/issues",
        json={
            "title": "Valid Title",
            "description": "Valid description",
            "academic_department_id": department.id,
            "location_room_or_block": "Room 102",
            "unexpected_extra": "boom",
        },
        headers=_auth_header(student_a),
    )
    assert extra_resp.status_code == 422

    # Teacher submitting FACULTY_ROOM with blank availability slot (matches teacher.js behavior)
    ok_resp = client.post(
        "/api/v1/issues",
        json={
            "title": "  Faculty AC Issue  ",
            "description": "  Not cooling properly  ",
            "scope": "faculty_room",
            "academic_department_id": department.id,
            "service_trade": "electrical",
            "priority": "lecture_critical",
            "location_room_or_block": "  Cabin F-12  ",
            "teacher_availability_slot": "   ",
        },
        headers=_auth_header(teacher_same_dept),
    )
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["title"] == "Faculty AC Issue"
    assert body["scope"] == "FACULTY_ROOM"
    assert body["service_trade"] == "ELECTRICAL"
    assert body["priority"] == "LECTURE_CRITICAL"
    assert body["teacher_availability_slot"] is None


# ── 2. SuggestionCreate & SuggestionStatusUpdate ─────────────────────────────

@pytest.mark.parametrize(
    "field,bad_value",
    [
        ("title", ""),
        ("title", "   "),
        ("title", "A" * 151),
        ("description", ""),
        ("description", "  \t "),
        ("description", "B" * 5001),
        ("category", "INVALID_CATEGORY"),
        ("category", "<script>alert(1)</script>"),
        ("category", ""),
    ],
)
def test_suggestion_create_rejects_invalid_fields(client, student_a, field, bad_value):
    """SuggestionCreate must reject blank/overlong text and unrecognized categories with 422."""
    payload = {
        "title": "Valid Suggestion",
        "description": "Detailed beneficial proposal",
        "category": "GENERAL",
    }
    payload[field] = bad_value
    resp = client.post("/api/v1/suggestions", json=payload, headers=_auth_header(student_a))
    assert resp.status_code == 422


@pytest.mark.parametrize(
    "category",
    [
        "ACADEMIC",
        "ACADEMICS",
        "INFRASTRUCTURE",
        "CANTEEN",
        "CANTEEN_FOOD",
        "HOSTEL",
        "TRANSIT",
        "SPORTS",
        "SPORTS_RECREATION",
        "GENERAL",
        "academics",
    ],
)
def test_suggestion_create_accepts_all_frontend_and_backend_categories(client, student_a, category):
    """Both frontend <select> categories and canonical backend categories are accepted and uppercased."""
    resp = client.post(
        "/api/v1/suggestions",
        json={
            "title": f"Idea for {category}",
            "description": "Helpful campus improvement",
            "category": category,
        },
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 200
    assert resp.json()["category"] == category.strip().upper()


def test_suggestion_create_rejects_extra_fields(client, student_a):
    """SuggestionCreate rejects unexpected fields."""
    resp = client.post(
        "/api/v1/suggestions",
        json={
            "title": "Add Water Coolers",
            "description": "Second floor hallway",
            "category": "INFRASTRUCTURE",
            "upvotes_count": 999,
        },
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 422


@pytest.mark.parametrize("bad_status", ["", "   ", "APPROVED", "BOGUS", "CLOSED", "DELETED"])
def test_suggestion_status_update_rejects_invalid_status(client, db, admin_user, student_a, bad_status):
    """SuggestionStatusUpdate rejects unrecognized status strings without mutating the record."""
    sugg = Suggestion(
        title="Improve Seating",
        description="More benches needed",
        category="INFRASTRUCTURE",
        submitted_by_user_id=student_a.id,
        status="UNDER_REVIEW",
    )
    db.add(sugg)
    db.commit()
    db.refresh(sugg)

    resp = client.put(
        f"/api/v1/suggestions/{sugg.id}/status",
        json={"status": bad_status, "admin_response": "Note"},
        headers=_auth_header(admin_user),
    )
    assert resp.status_code == 422
    db.refresh(sugg)
    assert sugg.status == "UNDER_REVIEW"


def test_suggestion_status_update_valid_bounds_and_extra_fields(client, db, admin_user, student_a):
    """SuggestionStatusUpdate enforces max response length & extra=forbid while allowing blank optional response."""
    sugg = Suggestion(
        title="Bike Racks",
        description="Covered racks at north gate",
        category="TRANSIT",
        submitted_by_user_id=student_a.id,
        status="UNDER_REVIEW",
    )
    db.add(sugg)
    db.commit()
    db.refresh(sugg)

    assert (
        client.put(
            f"/api/v1/suggestions/{sugg.id}/status",
            json={"status": "ACCEPTED", "admin_response": "X" * 2001},
            headers=_auth_header(admin_user),
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/suggestions/{sugg.id}/status",
            json={"status": "ACCEPTED", "extra_key": 1},
            headers=_auth_header(admin_user),
        ).status_code
        == 422
    )

    ok_resp = client.put(
        f"/api/v1/suggestions/{sugg.id}/status",
        json={"status": "in_progress", "admin_response": "   "},
        headers=_auth_header(admin_user),
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == "IN_PROGRESS"
    assert ok_resp.json()["admin_response"] is None


# ── 3. BroadcastNoticeCreate ─────────────────────────────────────────────────

@pytest.mark.parametrize(
    "payload",
    [
        {"title": "", "message": "Body", "scope": "CAMPUS_WIDE"},
        {"title": "   ", "message": "Body", "scope": "CAMPUS_WIDE"},
        {"title": "T" * 151, "message": "Body", "scope": "CAMPUS_WIDE"},
        {"title": "Title", "message": "", "scope": "CAMPUS_WIDE"},
        {"title": "Title", "message": "   ", "scope": "CAMPUS_WIDE"},
        {"title": "Title", "message": "M" * 5001, "scope": "CAMPUS_WIDE"},
        {"title": "Title", "message": "Body", "scope": ""},
        {"title": "Title", "message": "Body", "scope": "X"},
        {"title": "Title", "message": "Body", "scope": "BAD SCOPE!"},
        {"title": "Title", "message": "Body", "scope": "S" * 51},
        {"title": "Title", "message": "Body", "scope": "CAMPUS_WIDE", "is_active": False},
    ],
)
def test_broadcast_create_rejects_invalid_and_extra_fields(client, admin_user, payload):
    """BroadcastNoticeCreate rejects blank/overlong fields, invalid scopes, and extra keys."""
    resp = client.post("/api/v1/admin/broadcasts", json=payload, headers=_auth_header(admin_user))
    assert resp.status_code == 422


def test_broadcast_create_accepts_campus_wide_and_dept_codes(client, admin_user):
    """BroadcastNoticeCreate normalizes valid scopes cleanly."""
    r1 = client.post(
        "/api/v1/admin/broadcasts",
        json={"title": "  Campus Drill  ", "message": "  Safety drill at 4 PM.  ", "scope": "eng"},
        headers=_auth_header(admin_user),
    )
    assert r1.status_code == 200
    assert r1.json()["title"] == "Campus Drill"
    assert r1.json()["scope"] == "ENG"


# ── 4. CommentCreate, IssueAssign, IssueStatusUpdate, IssueVerify ────────────

def test_comment_create_validation(client, db, student_a, department):
    """CommentCreate rejects empty/whitespace, >2000 chars, and extra keys."""
    issue = _seed_issue(db, reporter_id=student_a.id, dept_id=department.id)
    for bad in ({"message": ""}, {"message": "   "}, {"message": "M" * 2001}, {"message": "Hi", "extra": 1}):
        resp = client.post(f"/api/v1/issues/{issue.id}/comments", json=bad, headers=_auth_header(student_a))
        assert resp.status_code == 422

    ok = client.post(
        f"/api/v1/issues/{issue.id}/comments",
        json={"message": "  Following up on this  "},
        headers=_auth_header(student_a),
    )
    assert ok.status_code == 200
    assert ok.json()["message"] == "Following up on this"


@pytest.mark.parametrize(
    "payload",
    [
        {"assigned_technician_id": 0},
        {"assigned_technician_id": -2},
        {"assigned_technician_id": True},
        {"assigned_technician_id": False},
        {"assigned_technician_id": 1, "extra_field": "x"},
    ],
)
def test_issue_assign_rejects_non_positive_bool_and_extra_fields(
    client, db, admin_user, student_a, department, payload
):
    """IssueAssign rejects non-positive IDs, booleans, and unexpected extra fields."""
    issue = _seed_issue(db, reporter_id=student_a.id, dept_id=department.id)
    resp = client.put(
        f"/api/v1/staff/issues/{issue.id}/assign",
        json=payload,
        headers=_auth_header(admin_user),
    )
    assert resp.status_code == 422


def test_issue_status_update_rejects_overlong_note_and_extra_fields(
    client, db, technician_user, student_a, department
):
    """IssueStatusUpdate enforces note max length and extra=forbid while preserving None/blank notes."""
    issue = _seed_issue(
        db, reporter_id=student_a.id, dept_id=department.id, status="ASSIGNED", tech_id=technician_user.id
    )
    assert (
        client.put(
            f"/api/v1/staff/issues/{issue.id}/status",
            json={"status": "IN_PROGRESS", "resolution_note": "N" * 2001},
            headers=_auth_header(technician_user),
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/staff/issues/{issue.id}/status",
            json={"status": "IN_PROGRESS", "unexpected": True},
            headers=_auth_header(technician_user),
        ).status_code
        == 422
    )
    ok = client.put(
        f"/api/v1/staff/issues/{issue.id}/status",
        json={"status": "IN_PROGRESS", "resolution_note": "   "},
        headers=_auth_header(technician_user),
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "IN_PROGRESS"


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "REJECT"},
        {"action": "CLOSE"},
        {"action": ""},
        {"action": "ACCEPT", "star_rating": True},
        {"action": "ACCEPT", "star_rating": False},
        {"action": "ACCEPT", "feedback_comment": "F" * 2001},
        {"action": "ACCEPT", "unexpected": "x"},
    ],
)
def test_issue_verify_rejects_invalid_action_bool_rating_and_extra_fields(
    client, db, student_a, department, payload
):
    """IssueVerify rejects invalid actions, boolean ratings, >2000 feedback, and extra fields."""
    issue = _seed_issue(db, reporter_id=student_a.id, dept_id=department.id, status="RESOLVED")
    resp = client.post(
        f"/api/v1/issues/{issue.id}/verify",
        json=payload,
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 422


def test_issue_verify_accepts_blank_optional_feedback(client, db, student_a, department):
    """Frontend verifyIssue sends empty feedback_comment when left blank; must succeed cleanly."""
    issue = _seed_issue(db, reporter_id=student_a.id, dept_id=department.id, status="RESOLVED")
    resp = client.post(
        f"/api/v1/issues/{issue.id}/verify",
        json={"action": "accept", "star_rating": 5, "feedback_comment": ""},
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "CLOSED"


# ── 5. DepartmentCreate & Auth Request Schemas ───────────────────────────────

def test_department_create_validation_and_normalization():
    """DepartmentCreate enforces lengths, non-empty strings, uppercased code, and extra=forbid."""
    ok = DepartmentCreate(
        name="  Computer Science  ",
        code=" cse ",
        building_name="  Block A  ",
        description="   ",
    )
    assert ok.name == "Computer Science"
    assert ok.code == "CSE"
    assert ok.building_name == "Block A"
    assert ok.description is None

    for bad_kwargs in [
        {"name": "   ", "code": "CSE", "building_name": "Block A"},
        {"name": "N" * 101, "code": "CSE", "building_name": "Block A"},
        {"name": "CS", "code": "C" * 21, "building_name": "Block A"},
        {"name": "CS", "code": "CSE", "building_name": "B" * 101},
        {"name": "CS", "code": "CSE", "building_name": "Block A", "description": "D" * 256},
        {"name": "CS", "code": "CSE", "building_name": "Block A", "extra": 1},
    ]:
        with pytest.raises(ValidationError):
            DepartmentCreate(**bad_kwargs)


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "", "password": "college123"},
        {"email": "   ", "password": "college123"},
        {"email": "a" * 245 + "@campus.edu", "password": "college123"},
        {"email": "stud_a@campus.edu", "password": ""},
        {"email": "stud_a@campus.edu", "password": "p" * 257},
        {"email": "stud_a@campus.edu", "password": "college123", "extra": "bad"},
    ],
)
def test_user_login_rejects_blank_overlong_and_extra_fields(client, student_a, payload):
    """UserLogin bounds length, rejects blank/overlong inputs, and forbids extra fields."""
    resp = client.post("/api/v1/auth/login", json=payload)
    assert resp.status_code == 422


def test_register_and_admin_provision_reject_extra_fields(client, admin_user, department):
    """UserRegister and AdminUserCreate reject unexpected extra JSON keys with 422."""
    reg_resp = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Student Valid",
            "email": "valid.extra@campus.edu",
            "password": "StrongPassword123",
            "role": "STUDENT",
            "academic_department_id": department.id,
            "is_superuser": True,
        },
    )
    assert reg_resp.status_code == 422

    admin_resp = client.post(
        "/api/v1/admin/users",
        json={
            "full_name": "Staff Valid",
            "email": "staff.extra@campus.edu",
            "password": "StrongPassword123",
            "role": "SUPERVISOR",
            "unexpected_flag": True,
        },
        headers=_auth_header(admin_user),
    )
    assert admin_resp.status_code == 422
