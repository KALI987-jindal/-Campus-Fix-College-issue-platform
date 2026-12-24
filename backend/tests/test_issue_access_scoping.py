"""
Regression Tests for Direct Issue ID Scoping on GET /api/v1/issues/{issue_id}.

Verifies that direct issue lookup enforces the same department, faculty-privacy,
campus-wide, and staff access rules as the scoped issue feed.
"""

from datetime import datetime, timedelta
import pytest

from app.models.issue import Issue
from tests.conftest import _auth_header, _make_user


@pytest.fixture()
def scoped_issues(db, department, department_b, student_a, teacher_same_dept, teacher_other_dept):
    """Seed issues across two departments, CAMPUS_WIDE, and FACULTY_ROOM scopes."""
    now = datetime.utcnow()
    cse_dept = Issue(
        title="CSE Department Projector",
        description="Projector flickering in CSE",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="IT",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="Block A, Room 101",
        sla_deadline=now + timedelta(hours=24),
    )
    cse_faculty = Issue(
        title="CSE Faculty Cabin AC",
        description="Confidential faculty room leak",
        scope="FACULTY_ROOM",
        academic_department_id=department.id,
        service_trade="ELECTRICAL",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=teacher_same_dept.id,
        is_faculty_private=True,
        location_room_or_block="Block A, Cabin 202",
        sla_deadline=now + timedelta(hours=12),
    )
    me_dept = Issue(
        title="ME Workshop Compressor",
        description="Compressor fault in ME",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department_b.id,
        service_trade="GENERAL",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=teacher_other_dept.id,
        location_room_or_block="Block B, Workshop 1",
        sla_deadline=now + timedelta(hours=12),
    )
    me_faculty = Issue(
        title="ME Faculty Lounge Printer",
        description="Confidential ME faculty issue",
        scope="FACULTY_ROOM",
        academic_department_id=department_b.id,
        service_trade="IT",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=teacher_other_dept.id,
        is_faculty_private=True,
        location_room_or_block="Block B, Cabin 304",
        sla_deadline=now + timedelta(hours=24),
    )
    campus_wide = Issue(
        title="Central Library Water Cooler",
        description="Low water pressure in library",
        scope="CAMPUS_WIDE",
        academic_department_id=department.id,
        service_trade="PLUMBING",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="Central Library",
        sla_deadline=now + timedelta(hours=24),
    )
    private_flag_only = Issue(
        title="Marked Private Faculty Note",
        description="Flagged is_faculty_private=True",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="GENERAL",
        priority="LOW",
        status="SUBMITTED",
        reported_by_user_id=teacher_same_dept.id,
        is_faculty_private=True,
        location_room_or_block="Block A, Cabin 105",
        sla_deadline=now + timedelta(hours=72),
    )

    all_issues = [cse_dept, cse_faculty, me_dept, me_faculty, campus_wide, private_flag_only]
    db.add_all(all_issues)
    db.commit()
    for iss in all_issues:
        db.refresh(iss)

    return {
        "cse_dept": cse_dept,
        "cse_faculty": cse_faculty,
        "me_dept": me_dept,
        "me_faculty": me_faculty,
        "campus_wide": campus_wide,
        "private_flag_only": private_flag_only,
    }


def test_student_blocked_from_other_department_issue_by_id(client, student_a, scoped_issues):
    """CSE student must receive 403 when querying an ME DEPARTMENT_ONLY issue by ID."""
    resp = client.get(
        f"/api/v1/issues/{scoped_issues['me_dept'].id}",
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 403


def test_student_blocked_from_faculty_room_and_private_flagged_issues_by_id(
    client, student_a, scoped_issues
):
    """Students must receive 403 for FACULTY_ROOM and is_faculty_private=True issues in any dept."""
    for key in ("cse_faculty", "me_faculty", "private_flag_only"):
        resp = client.get(
            f"/api/v1/issues/{scoped_issues[key].id}",
            headers=_auth_header(student_a),
        )
        assert resp.status_code == 403
        assert "confidential faculty room issue" in resp.json()["detail"]


def test_teacher_and_hod_blocked_from_other_department_issues_by_id(
    client, teacher_same_dept, hod_user, scoped_issues
):
    """CSE teacher and CSE HOD must receive 403 for ME DEPARTMENT_ONLY and ME FACULTY_ROOM issues."""
    for actor in (teacher_same_dept, hod_user):
        for key in ("me_dept", "me_faculty"):
            resp = client.get(
                f"/api/v1/issues/{scoped_issues[key].id}",
                headers=_auth_header(actor),
            )
            assert resp.status_code == 403


def test_technician_trade_scoping_on_direct_issue_lookup(
    client, db, department, technician_user, scoped_issues
):
    """Plumbing technician sees plumbing/assigned tickets, but gets 403 for unassigned IT ticket."""
    # Allowed: PLUMBING trade match
    ok = client.get(
        f"/api/v1/issues/{scoped_issues['campus_wide'].id}",
        headers=_auth_header(technician_user),
    )
    assert ok.status_code == 200

    # Blocked: unassigned IT issue outside PLUMBING specialty
    blocked = client.get(
        f"/api/v1/issues/{scoped_issues['cse_dept'].id}",
        headers=_auth_header(technician_user),
    )
    assert blocked.status_code == 403

    # Allowed if explicitly assigned to this technician regardless of trade
    assigned_it = Issue(
        title="Assigned Cross-Trade Task",
        description="Assigned specifically to technician_user",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="IT",
        priority="MEDIUM",
        status="ASSIGNED",
        reported_by_user_id=scoped_issues["cse_dept"].reported_by_user_id,
        assigned_technician_id=technician_user.id,
        location_room_or_block="Block A",
        sla_deadline=datetime.utcnow() + timedelta(hours=24),
    )
    db.add(assigned_it)
    db.commit()
    db.refresh(assigned_it)

    assigned_resp = client.get(
        f"/api/v1/issues/{assigned_it.id}",
        headers=_auth_header(technician_user),
    )
    assert assigned_resp.status_code == 200


def test_legitimate_same_dept_campus_wide_and_staff_access_succeeds(
    client, db, department_b, student_a, student_b, teacher_same_dept, hod_user, supervisor_user, admin_user, scoped_issues
):
    """Authorized users retain HTTP 200 access to own-dept, CAMPUS_WIDE, and admin/supervisor issues."""
    # Same-dept students see own-dept & campus-wide issues
    for student in (student_a, student_b):
        for key in ("cse_dept", "campus_wide"):
            assert (
                client.get(
                    f"/api/v1/issues/{scoped_issues[key].id}",
                    headers=_auth_header(student),
                ).status_code
                == 200
            )

    # Same-dept teacher & HOD see own-dept, own-faculty, and campus-wide issues
    for faculty in (teacher_same_dept, hod_user):
        for key in ("cse_dept", "cse_faculty", "campus_wide"):
            assert (
                client.get(
                    f"/api/v1/issues/{scoped_issues[key].id}",
                    headers=_auth_header(faculty),
                ).status_code
                == 200
            )

    # Admin and Supervisor see all issues across all departments & scopes
    for staff in (admin_user, supervisor_user):
        for key in ("cse_dept", "cse_faculty", "me_dept", "me_faculty", "campus_wide"):
            assert (
                client.get(
                    f"/api/v1/issues/{scoped_issues[key].id}",
                    headers=_auth_header(staff),
                ).status_code
                == 200
            )

    # ME student sees ME dept issue and campus-wide, not CSE dept
    me_student = _make_user(
        db,
        full_name="ME Student",
        email="stud_me@campus.edu",
        role="STUDENT",
        dept_id=department_b.id,
    )
    assert (
        client.get(
            f"/api/v1/issues/{scoped_issues['me_dept'].id}",
            headers=_auth_header(me_student),
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/issues/{scoped_issues['cse_dept'].id}",
            headers=_auth_header(me_student),
        ).status_code
        == 403
    )
