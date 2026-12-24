from datetime import datetime, timedelta

import pytest

from app.models.department import Department
from app.models.interactions import BroadcastNotice, Comment
from app.models.issue import Issue
from app.models.user import User
from app.services.auth_service import hash_password
from app.services.notification_service import reset_read_state_for_tests
from tests.conftest import _auth_header


@pytest.fixture(autouse=True)
def _clear_notification_reads():
    reset_read_state_for_tests()
    yield
    reset_read_state_for_tests()


@pytest.fixture
def phase63_actors(
    db,
    department,
    department_b,
    student_a,
    student_b,
    teacher_same_dept,
    hod_user,
    supervisor_user,
    admin_user,
    technician_user,
):
    def _mk_user(name, email, role, dept_id=None, trade=None):
        u = User(
            full_name=name,
            email=email,
            hashed_password=hash_password("pw12345678"),
            role=role,
            academic_department_id=dept_id,
            trade_specialty=trade,
        )
        db.add(u)
        db.commit()
        db.refresh(u)
        return u

    tech_b = _mk_user("Tech Elec", "techelec.p63@college.edu", "TECHNICIAN", trade="ELECTRICAL")
    tech_null = _mk_user("Tech Null", "technull.p63@college.edu", "TECHNICIAN", trade=None)
    student_other_dept = _mk_user("Student Other Dept", "studb.p63@college.edu", "STUDENT", dept_id=department_b.id)

    return {
        "dept_a": department,
        "dept_b": department_b,
        "student_a": student_a,
        "student_b": student_other_dept,
        "teacher": teacher_same_dept,
        "hod": hod_user,
        "supervisor": supervisor_user,
        "admin": admin_user,
        "tech_a": technician_user,  # PLUMBING
        "tech_b": tech_b,           # ELECTRICAL
        "tech_null": tech_null,
    }


def _mk_issue(
    db,
    title,
    dept_id,
    reporter_id,
    scope="DEPARTMENT_ONLY",
    trade="PLUMBING",
    priority="MEDIUM",
    status="SUBMITTED",
    assigned_id=None,
    is_private=False,
    is_sla_breached=False,
    proof_url=None,
):
    issue = Issue(
        title=title,
        description=f"Description for {title}",
        scope=scope,
        academic_department_id=dept_id,
        service_trade=trade,
        priority=priority,
        status=status,
        reported_by_user_id=reporter_id,
        assigned_technician_id=assigned_id,
        location_room_or_block="Room 101",
        is_faculty_private=is_private,
        is_sla_breached=is_sla_breached,
        resolution_proof_url=proof_url,
        sla_deadline=datetime.utcnow() - timedelta(hours=1) if is_sla_breached else datetime.utcnow() + timedelta(hours=12),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


def test_notifications_require_authentication(client):
    assert client.get("/api/v1/notifications").status_code == 401
    assert client.post("/api/v1/notifications/broadcast:1/read").status_code == 401
    assert client.post("/api/v1/notifications/read-all").status_code == 401


def test_notification_generation_unread_counts_and_mark_read(client, db, phase63_actors):
    a = phase63_actors
    issue = _mk_issue(
        db, "Pipe Burst", a["dept_a"].id, a["student_a"].id,
        status="RESOLVED", assigned_id=a["tech_a"].id, proof_url="/uploads/proof1.png",
    )
    # Staff-only note must NOT leak to student notifications
    db.add(Comment(
        issue_id=issue.id, user_id=a["supervisor"].id,
        message="SECRET_STAFF_NOTE_XYZ", is_staff_only_note=True,
    ))
    # Public comment from teacher SHOULD notify student
    db.add(Comment(
        issue_id=issue.id, user_id=a["teacher"].id,
        message="Technician checked the valve.", is_staff_only_note=False,
    ))
    # Campus-wide broadcast & unrelated dept broadcast
    bc_campus = BroadcastNotice(
        title="Campus Water Shutdown", message="No water 2pm-4pm", scope="CAMPUS_WIDE",
        is_active=True, created_by_user_id=a["admin"].id,
    )
    bc_dent = BroadcastNotice(
        title="Dental Wing Only", message="Clinic maintenance", scope=a["dept_b"].code,
        is_active=True, created_by_user_id=a["admin"].id,
    )
    db.add_all([bc_campus, bc_dent])
    db.commit()

    res = client.get("/api/v1/notifications", headers=_auth_header(a["student_a"]))
    assert res.status_code == 200
    body = res.json()
    ids = {n["id"] for n in body["notifications"]}
    all_text = " ".join(f"{n['title']} {n['message']}" for n in body["notifications"])

    assert body["unread_count"] == len(body["notifications"]) > 0
    assert f"issue-verify:{issue.id}" in ids
    assert f"issue-assigned:{issue.id}:{a['tech_a'].id}" in ids
    assert f"broadcast:{bc_campus.id}" in ids
    assert f"broadcast:{bc_dent.id}" not in ids
    assert "SECRET_STAFF_NOTE_XYZ" not in all_text
    assert "Technician checked the valve." in all_text

    # Mark single notification read
    target_id = f"issue-verify:{issue.id}"
    r_one = client.post(f"/api/v1/notifications/{target_id}/read", headers=_auth_header(a["student_a"]))
    assert r_one.status_code == 200
    assert r_one.json()["is_read"] is True
    assert r_one.json()["unread_count"] == body["unread_count"] - 1

    # Invalid ID format -> 400
    assert client.post("/api/v1/notifications/bad%20id!/read", headers=_auth_header(a["student_a"])).status_code == 400

    # Mark all read
    r_all = client.post("/api/v1/notifications/read-all", headers=_auth_header(a["student_a"]))
    assert r_all.status_code == 200
    assert r_all.json()["unread_count"] == 0

    after = client.get("/api/v1/notifications", headers=_auth_header(a["student_a"])).json()
    assert after["unread_count"] == 0
    assert all(n["is_read"] for n in after["notifications"])


def test_role_based_notification_scoping_and_privacy(client, db, phase63_actors):
    a = phase63_actors
    priv_issue = _mk_issue(
        db, "Private HOD Office AC", a["dept_a"].id, a["teacher"].id,
        scope="FACULTY_ROOM", trade="ELECTRICAL", priority="HIGH", is_private=True,
    )
    dept_b_issue = _mk_issue(
        db, "Dental Chair Leak", a["dept_b"].id, a["student_b"].id,
        scope="DEPARTMENT_ONLY", trade="PLUMBING", priority="CRITICAL", status="SUBMITTED", is_sla_breached=True,
    )
    lec_issue = _mk_issue(
        db, "Projector Blown", a["dept_a"].id, a["teacher"].id,
        scope="DEPARTMENT_ONLY", trade="ELECTRICAL", priority="LECTURE_CRITICAL", status="SUBMITTED",
    )
    assigned_tech_a = _mk_issue(
        db, "Washroom Sink", a["dept_a"].id, a["student_a"].id,
        scope="DEPARTMENT_ONLY", trade="PLUMBING", status="ASSIGNED", assigned_id=a["tech_a"].id,
    )

    def _get_notifs(user):
        r = client.get("/api/v1/notifications", headers=_auth_header(user))
        assert r.status_code == 200
        return r.json()["notifications"]

    # Student A cannot see private faculty issue, dept B issue, or mark them read
    stu_a_notifs = _get_notifs(a["student_a"])
    stu_a_issue_ids = {n["issue_id"] for n in stu_a_notifs if n["issue_id"]}
    assert priv_issue.id not in stu_a_issue_ids
    assert dept_b_issue.id not in stu_a_issue_ids
    assert client.post(
        f"/api/v1/notifications/issue-submitted:{priv_issue.id}/read",
        headers=_auth_header(a["student_a"]),
    ).status_code == 404

    # HOD sees own dept escalation & private office, NOT dept B
    hod_ids = {n["issue_id"] for n in _get_notifs(a["hod"]) if n["issue_id"]}
    assert priv_issue.id in hod_ids
    assert lec_issue.id in hod_ids
    assert dept_b_issue.id not in hod_ids

    # Supervisor sees SLA breach & new complaints across campus
    sup_cats = {(n["issue_id"], n["category"]) for n in _get_notifs(a["supervisor"])}
    assert (dept_b_issue.id, "sla_breach") in sup_cats
    assert (lec_issue.id, "new_issue") in sup_cats

    # Tech A (PLUMBING) sees assigned sink + unassigned PLUMBING, NOT ELECTRICAL
    tech_a_ids = {n["issue_id"] for n in _get_notifs(a["tech_a"]) if n["issue_id"]}
    assert assigned_tech_a.id in tech_a_ids
    assert lec_issue.id not in tech_a_ids

    # Tech with NULL trade sees NO unassigned trade issues
    assert _get_notifs(a["tech_null"]) == []

    # Admin sees institution-wide critical & SLA alerts
    adm_ids = {n["issue_id"] for n in _get_notifs(a["admin"]) if n["issue_id"]}
    assert dept_b_issue.id in adm_ids
    assert lec_issue.id in adm_ids


def test_comments_endpoint_chronological_validation_and_authorization(client, db, phase63_actors):
    a = phase63_actors
    issue = _mk_issue(db, "Lab Fan", a["dept_a"].id, a["student_a"].id, scope="DEPARTMENT_ONLY", trade="ELECTRICAL")
    priv_issue = _mk_issue(
        db, "Faculty Lounge Lock", a["dept_a"].id, a["teacher"].id,
        scope="FACULTY_ROOM", trade="CIVIL_CARPENTRY", is_private=True,
    )

    # Empty / whitespace comment rejected
    assert client.post(
        f"/api/v1/issues/{issue.id}/comments",
        json={"message": "   "},
        headers=_auth_header(a["student_a"]),
    ).status_code == 422

    # Student cannot create staff-only note
    assert client.post(
        f"/api/v1/issues/{issue.id}/comments",
        json={"message": "Trying internal note", "is_staff_only_note": True},
        headers=_auth_header(a["student_a"]),
    ).status_code == 403

    # Cross-dept student cannot view or comment
    assert client.get(f"/api/v1/issues/{issue.id}/comments", headers=_auth_header(a["student_b"])).status_code == 403
    assert client.post(
        f"/api/v1/issues/{issue.id}/comments",
        json={"message": "Unauthorized"},
        headers=_auth_header(a["student_b"]),
    ).status_code == 403

    # Student cannot view or comment on faculty-private issue
    assert client.get(f"/api/v1/issues/{priv_issue.id}/comments", headers=_auth_header(a["student_a"])).status_code == 403
    assert client.post(
        f"/api/v1/issues/{priv_issue.id}/comments",
        json={"message": "Spying"},
        headers=_auth_header(a["student_a"]),
    ).status_code == 403

    # Chronological ordering & staff-note hiding
    c1 = Comment(issue_id=issue.id, user_id=a["student_a"].id, message="First message", created_at=datetime(2026, 1, 1, 9, 0, 0))
    c2 = Comment(issue_id=issue.id, user_id=a["teacher"].id, message="Internal note", is_staff_only_note=True, created_at=datetime(2026, 1, 1, 10, 0, 0))
    c3 = Comment(issue_id=issue.id, user_id=a["supervisor"].id, message="Third public reply", created_at=datetime(2026, 1, 1, 11, 0, 0))
    db.add_all([c3, c1, c2])  # deliberately insert out of order
    db.commit()

    stu_comments = client.get(f"/api/v1/issues/{issue.id}/comments", headers=_auth_header(a["student_a"])).json()
    assert [c["message"] for c in stu_comments] == ["First message", "Third public reply"]

    staff_comments = client.get(f"/api/v1/issues/{issue.id}/comments", headers=_auth_header(a["teacher"])).json()
    assert [c["message"] for c in staff_comments] == ["First message", "Internal note", "Third public reply"]
    assert staff_comments[1]["user_role"] == "TEACHER"
    assert staff_comments[1]["is_staff_only_note"] is True
