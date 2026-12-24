"""
Phase 9 Security Hardening Regression Tests:
Cross-Department Issue Creation Scope on POST /api/v1/issues.

Verifies:
- STUDENT, TEACHER, and HOD cannot create DEPARTMENT_ONLY or FACULTY_ROOM issues in another department (403)
- Same-department creation works cleanly (200)
- CAMPUS_WIDE issue creation across a central/other department ID remains allowed (200)
- ADMIN, SUPERVISOR, TECHNICIAN, and users without department assignment retain legitimate workflows
"""

import pytest

from app.models.department import Department
from app.models.issue import Issue
from tests.conftest import _auth_header, _make_user


def _issue_payload(*, dept_id, scope="DEPARTMENT_ONLY", title="Cross-Dept Test Issue"):
    return {
        "title": title,
        "description": "Testing issue creation department boundaries",
        "scope": scope,
        "academic_department_id": dept_id,
        "service_trade": "IT",
        "priority": "MEDIUM",
        "location_room_or_block": "Block B, Room 101",
    }


def test_student_blocked_from_creating_department_only_issue_in_other_dept(
    client, db, department_b, student_a
):
    """CSE student must receive HTTP 403 when creating a DEPARTMENT_ONLY issue under ME."""
    resp = client.post(
        "/api/v1/issues",
        json=_issue_payload(dept_id=department_b.id, scope="DEPARTMENT_ONLY"),
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 403
    assert db.query(Issue).count() == 0


@pytest.mark.parametrize("scope", ["DEPARTMENT_ONLY", "FACULTY_ROOM"])
def test_teacher_and_hod_blocked_from_creating_scoped_issue_in_other_dept(
    client, db, department_b, teacher_same_dept, hod_user, scope
):
    """CSE teacher and CSE HOD must receive 403 for DEPARTMENT_ONLY and FACULTY_ROOM issues under ME."""
    for actor in (teacher_same_dept, hod_user):
        resp = client.post(
            "/api/v1/issues",
            json=_issue_payload(dept_id=department_b.id, scope=scope),
            headers=_auth_header(actor),
        )
        assert resp.status_code == 403
    assert db.query(Issue).count() == 0


def test_same_department_issue_creation_succeeds(
    client, db, department, student_a, teacher_same_dept, hod_user
):
    """STUDENT, TEACHER, and HOD can create issues for their own department."""
    assert client.post(
        "/api/v1/issues",
        json=_issue_payload(dept_id=department.id, scope="DEPARTMENT_ONLY", title="CSE Student Issue"),
        headers=_auth_header(student_a),
    ).status_code == 200

    for faculty in (teacher_same_dept, hod_user):
        assert client.post(
            "/api/v1/issues",
            json=_issue_payload(dept_id=department.id, scope="DEPARTMENT_ONLY", title=f"{faculty.role} Dept"),
            headers=_auth_header(faculty),
        ).status_code == 200
        assert client.post(
            "/api/v1/issues",
            json=_issue_payload(dept_id=department.id, scope="FACULTY_ROOM", title=f"{faculty.role} Faculty"),
            headers=_auth_header(faculty),
        ).status_code == 200

    assert db.query(Issue).count() == 5


def test_campus_wide_issue_creation_remains_permitted_for_all_roles(
    client, db, department, department_b, student_a, teacher_same_dept, hod_user
):
    """CAMPUS_WIDE issues remain allowed for CENTRAL or own dept, but blocked for another academic dept."""
    central_dept = Department(
        name="Central Campus & Shared Amenities",
        code="CENTRAL",
        building_name="University Central Campus",
    )
    db.add(central_dept)
    db.commit()
    db.refresh(central_dept)

    for actor in (student_a, teacher_same_dept, hod_user):
        ok_central = client.post(
            "/api/v1/issues",
            json=_issue_payload(
                dept_id=central_dept.id,
                scope="CAMPUS_WIDE",
                title=f"Central Campus Issue by {actor.role}",
            ),
            headers=_auth_header(actor),
        )
        assert ok_central.status_code == 200
        assert ok_central.json()["scope"] == "CAMPUS_WIDE"

        ok_own = client.post(
            "/api/v1/issues",
            json=_issue_payload(
                dept_id=department.id,
                scope="CAMPUS_WIDE",
                title=f"Own Dept Campus Issue by {actor.role}",
            ),
            headers=_auth_header(actor),
        )
        assert ok_own.status_code == 200

        blocked_other = client.post(
            "/api/v1/issues",
            json=_issue_payload(
                dept_id=department_b.id,
                scope="CAMPUS_WIDE",
                title=f"Other Dept Campus Issue by {actor.role}",
            ),
            headers=_auth_header(actor),
        )
        assert blocked_other.status_code == 403
    assert db.query(Issue).count() == 6


def test_admin_supervisor_technician_and_unassigned_dept_users_preserved(
    client, db, department_b, admin_user, supervisor_user, technician_user
):
    """ADMIN, SUPERVISOR, TECHNICIAN, and users without a department retain creation access."""
    for staff in (admin_user, supervisor_user, technician_user):
        resp = client.post(
            "/api/v1/issues",
            json=_issue_payload(
                dept_id=department_b.id,
                scope="DEPARTMENT_ONLY",
                title=f"Staff Issue by {staff.role}",
            ),
            headers=_auth_header(staff),
        )
        assert resp.status_code == 200

    # ADMIN can also create FACULTY_ROOM across departments
    admin_fac = client.post(
        "/api/v1/issues",
        json=_issue_payload(dept_id=department_b.id, scope="FACULTY_ROOM", title="Admin ME Faculty"),
        headers=_auth_header(admin_user),
    )
    assert admin_fac.status_code == 200

    # User registered without academic_department_id cannot create DEPARTMENT_ONLY in arbitrary dept
    unassigned_student = _make_user(
        db,
        full_name="Unassigned Dept Student",
        email="nodept@campus.edu",
        role="STUDENT",
        dept_id=None,
    )
    blocked = client.post(
        "/api/v1/issues",
        json=_issue_payload(dept_id=department_b.id, scope="DEPARTMENT_ONLY", title="No-Dept Student Issue"),
        headers=_auth_header(unassigned_student),
    )
    assert blocked.status_code == 403


def test_existing_validations_still_enforced(client, department, student_a):
    """Invalid department ID returns 400 and student FACULTY_ROOM returns 403."""
    bad_dept = client.post(
        "/api/v1/issues",
        json=_issue_payload(dept_id=99999, scope="DEPARTMENT_ONLY"),
        headers=_auth_header(student_a),
    )
    assert bad_dept.status_code == 400

    student_fac = client.post(
        "/api/v1/issues",
        json=_issue_payload(dept_id=department.id, scope="FACULTY_ROOM"),
        headers=_auth_header(student_a),
    )
    assert student_fac.status_code == 403
