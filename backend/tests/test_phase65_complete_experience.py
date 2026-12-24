"""
Phase 65 Tests:
- User profile view/edit (strictly blocks role/department/email privilege escalation)
- Secure password change validation & verification
- Global issue search (title, desc, ID/#TICKET-ID, dept, location, status) respecting RBAC & faculty privacy
- Combined filters (status, priority, dept, category, date range, assigned tech) & sorting
- Scope-aware announcement listing & edit/delete authorization
- CSV (formula-injection safe) & multi-page PDF exports respecting permissions and empty sets
"""

import csv
import io
from datetime import datetime, timedelta

from app.models.interactions import BroadcastNotice
from app.models.issue import Issue
from app.models.user import User
from app.services.auth_service import hash_password
from tests.conftest import _auth_header


def test_profile_update_and_privilege_escalation_blocked(client, db, student_a, department):
    # GET /me includes academic_department_name
    me = client.get("/api/v1/auth/me", headers=_auth_header(student_a))
    assert me.status_code == 200
    assert me.json()["academic_department_name"] == department.name
    assert "hashed_password" not in me.json()

    # Valid self-service update
    upd = client.patch(
        "/api/v1/auth/me",
        json={"full_name": "Updated Student Name", "designation": "B.Tech 4th Year", "phone_number": "9876543210"},
        headers=_auth_header(student_a),
    )
    assert upd.status_code == 200
    body = upd.json()
    assert body["full_name"] == "Updated Student Name"
    assert body["designation"] == "B.Tech 4th Year"
    assert body["phone_number"] == "9876543210"
    assert body["role"] == "STUDENT"
    assert body["academic_department_id"] == department.id

    # Forbidden fields (role, department, email) must fail with 422
    for forbidden in (
        {"role": "ADMIN"},
        {"academic_department_id": 999},
        {"email": "hacked@campus.edu"},
        {"trade_specialty": "IT"},
    ):
        r = client.patch("/api/v1/auth/me", json=forbidden, headers=_auth_header(student_a))
        assert r.status_code == 422

    # Change password validation
    wrong = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "wrongpassword", "new_password": "newstrongpassword1"},
        headers=_auth_header(student_a),
    )
    assert wrong.status_code == 400

    same = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "password123", "new_password": "password123"},
        headers=_auth_header(student_a),
    )
    assert same.status_code == 400

    ok = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "password123", "new_password": "newstrongpassword1"},
        headers=_auth_header(student_a),
    )
    assert ok.status_code == 200

    # New password works; old password fails
    assert client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "password123"},
    ).status_code == 401
    assert client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "newstrongpassword1"},
    ).status_code == 200


def test_global_search_filters_sorting_and_privacy(
    client, db, department, department_b, student_a, teacher_same_dept, technician_user, supervisor_user, admin_user
):
    now = datetime.utcnow()
    pub_old = Issue(
        title="Broken Hostel Fan",
        description="Ceiling fan rattling loudly",
        scope="CAMPUS_WIDE",
        academic_department_id=department.id,
        service_trade="ELECTRICAL",
        priority="LOW",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="Hostel B 101",
        created_at=now - timedelta(days=5),
        sla_deadline=now + timedelta(hours=48),
    )
    dept_issue = Issue(
        title="Lab Projector Lamp",
        description="Projector dead in morning class",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="IT",
        priority="LECTURE_CRITICAL",
        status="ASSIGNED",
        reported_by_user_id=student_a.id,
        assigned_technician_id=technician_user.id,
        location_room_or_block="Block A 204",
        created_at=now - timedelta(days=1),
        sla_deadline=now + timedelta(minutes=15),
    )
    priv_teacher = Issue(
        title="SECRET_FACULTY_AC_UNIT",
        description="Confidential quarters repair",
        scope="FACULTY_ROOM",
        academic_department_id=department.id,
        service_trade="ELECTRICAL",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=teacher_same_dept.id,
        is_faculty_private=True,
        location_room_or_block="Faculty Qtr 4",
        created_at=now,
        sla_deadline=now + timedelta(hours=12),
    )
    other_dept_user = User(
        full_name="Other Stud",
        email="otherstud.p65@campus.edu",
        hashed_password=hash_password("password123"),
        role="STUDENT",
        academic_department_id=department_b.id,
    )
    db.add(other_dept_user)
    db.commit()
    db.refresh(other_dept_user)
    dept_b_issue = Issue(
        title="SECRET_DENT_CHAIR",
        description="Department B clinic equipment",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department_b.id,
        service_trade="CLINICAL_EQUIPMENT",
        priority="CRITICAL",
        status="IN_PROGRESS",
        reported_by_user_id=other_dept_user.id,
        location_room_or_block="Dental Wing 9",
        created_at=now - timedelta(hours=2),
        sla_deadline=now + timedelta(hours=2),
    )
    db.add_all([pub_old, dept_issue, priv_teacher, dept_b_issue])
    db.commit()
    for x in (pub_old, dept_issue, priv_teacher, dept_b_issue):
        db.refresh(x)

    # Student search NEVER leaks private faculty or other department issues
    s_priv = client.get("/api/v1/issues?q=SECRET_FACULTY_AC_UNIT", headers=_auth_header(student_a))
    assert s_priv.status_code == 200
    assert s_priv.json() == []

    s_other = client.get("/api/v1/issues?q=SECRET_DENT_CHAIR", headers=_auth_header(student_a))
    assert s_other.status_code == 200
    assert s_other.json() == []

    # Search by #TICKET-ID works
    s_id = client.get(f"/api/v1/issues?q=%23TICKET-{dept_issue.id}", headers=_auth_header(student_a))
    assert s_id.status_code == 200
    assert [i["id"] for i in s_id.json()] == [dept_issue.id]

    # Search by location + status + priority filter together
    s_combo = client.get(
        "/api/v1/issues?q=Block+A&status=ASSIGNED&priority=LECTURE_CRITICAL&service_trade=IT",
        headers=_auth_header(student_a),
    )
    assert s_combo.status_code == 200
    assert [i["id"] for i in s_combo.json()] == [dept_issue.id]

    # Student cannot probe assigned_technician_id filter
    assert client.get(
        f"/api/v1/issues?assigned_technician_id={technician_user.id}",
        headers=_auth_header(student_a),
    ).status_code == 403

    # Supervisor can filter by technician & date range & sorting
    sup_tech = client.get(
        f"/api/v1/issues?assigned_technician_id={technician_user.id}",
        headers=_auth_header(supervisor_user),
    )
    assert sup_tech.status_code == 200
    assert [i["id"] for i in sup_tech.json()] == [dept_issue.id]

    oldest = client.get("/api/v1/issues?sort=oldest", headers=_auth_header(admin_user)).json()
    assert oldest[0]["id"] == pub_old.id

    prio = client.get("/api/v1/issues?sort=priority", headers=_auth_header(admin_user)).json()
    assert prio[0]["priority"] == "LECTURE_CRITICAL"

    today_str = now.strftime("%Y-%m-%d")
    by_date = client.get(
        f"/api/v1/issues?date_from={today_str}&date_to={today_str}",
        headers=_auth_header(admin_user),
    ).json()
    assert priv_teacher.id in {i["id"] for i in by_date}
    assert pub_old.id not in {i["id"] for i in by_date}


def test_announcements_scoping_and_edit_permissions(
    client, db, department, department_b, student_a, teacher_same_dept, supervisor_user, admin_user
):
    c_notice = BroadcastNotice(
        title="Campus Notice", message="Open to all", scope="CAMPUS_WIDE",
        is_active=True, created_by_user_id=admin_user.id,
    )
    dept_a_notice = BroadcastNotice(
        title="Dept A Only", message="Eng alert", scope=department.code,
        is_active=True, created_by_user_id=admin_user.id,
    )
    dept_b_notice = BroadcastNotice(
        title="Dept B Only", message="Dental alert", scope=department_b.code,
        is_active=True, created_by_user_id=admin_user.id,
    )
    db.add_all([c_notice, dept_a_notice, dept_b_notice])
    db.commit()
    db.refresh(dept_a_notice)

    stu_titles = {n["title"] for n in client.get("/api/v1/admin/broadcasts", headers=_auth_header(student_a)).json()}
    assert stu_titles == {"Campus Notice", "Dept A Only"}

    adm_titles = {n["title"] for n in client.get("/api/v1/admin/broadcasts", headers=_auth_header(admin_user)).json()}
    assert adm_titles == {"Campus Notice", "Dept A Only", "Dept B Only"}

    # Student & Teacher cannot edit
    assert client.put(
        f"/api/v1/admin/broadcasts/{dept_a_notice.id}",
        json={"title": "Hacked"},
        headers=_auth_header(student_a),
    ).status_code == 403
    assert client.put(
        f"/api/v1/admin/broadcasts/{dept_a_notice.id}",
        json={"title": "Hacked"},
        headers=_auth_header(teacher_same_dept),
    ).status_code == 403

    # Supervisor can edit
    upd = client.put(
        f"/api/v1/admin/broadcasts/{dept_a_notice.id}",
        json={"title": "Updated Dept A Alert"},
        headers=_auth_header(supervisor_user),
    )
    assert upd.status_code == 200
    assert upd.json()["title"] == "Updated Dept A Alert"


def test_csv_and_pdf_exports_respect_permissions_formula_safety_and_pagination(
    client, db, department, student_a, teacher_same_dept, admin_user
):
    now = datetime.utcnow()
    # Formula-injection title + private faculty ticket
    formula_issue = Issue(
        title="=CMD|' /C calc'!A0",
        description="Safe export check",
        scope="CAMPUS_WIDE",
        academic_department_id=department.id,
        service_trade="IT",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="Room 1",
        created_at=now,
        sla_deadline=now + timedelta(hours=12),
    )
    priv_issue = Issue(
        title="PRIVATE_FACULTY_EXPORT_TEST",
        description="Must not appear in student export",
        scope="FACULTY_ROOM",
        academic_department_id=department.id,
        service_trade="ELECTRICAL",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=teacher_same_dept.id,
        is_faculty_private=True,
        location_room_or_block="Faculty Lounge",
        created_at=now,
        sla_deadline=now + timedelta(hours=12),
    )
    db.add_all([formula_issue, priv_issue])
    db.commit()

    # Unauthenticated blocked
    assert client.get("/api/v1/issues/export/csv").status_code == 401
    assert client.get("/api/v1/issues/export/pdf").status_code == 401

    # Student CSV excludes private issue and escapes formula injection
    r_csv = client.get("/api/v1/issues/export/csv", headers=_auth_header(student_a))
    assert r_csv.status_code == 200
    assert r_csv.headers["content-type"].startswith("text/csv")
    csv_text = r_csv.content.decode("utf-8-sig")
    assert "PRIVATE_FACULTY_EXPORT_TEST" not in csv_text
    assert "'=CMD|" in csv_text
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert rows[0][0] == "Issue ID"

    # Empty CSV still returns valid header
    empty_csv = client.get("/api/v1/issues/export/csv?q=NONEXISTENT_XYZ_999", headers=_auth_header(student_a))
    assert empty_csv.status_code == 200
    assert len(list(csv.reader(io.StringIO(empty_csv.content.decode("utf-8-sig"))))) == 1

    # Student PDF is valid PDF 1.4 and excludes private issue
    r_pdf = client.get("/api/v1/issues/export/pdf", headers=_auth_header(student_a))
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"] == "application/pdf"
    assert r_pdf.content.startswith(b"%PDF-1.4")
    assert b"PRIVATE_FACULTY_EXPORT_TEST" not in r_pdf.content
    assert b"Page 1 of 1" in r_pdf.content

    # Empty PDF renders cleanly
    empty_pdf = client.get("/api/v1/issues/export/pdf?q=NONEXISTENT_XYZ_999", headers=_auth_header(student_a))
    assert empty_pdf.status_code == 200
    assert empty_pdf.content.startswith(b"%PDF-1.4")
    assert b"No issues match" in empty_pdf.content

    # Multi-page PDF for admin with >30 issues
    for idx in range(32):
        db.add(
            Issue(
                title=f"Bulk Export Ticket {idx}",
                description="Pagination test",
                scope="CAMPUS_WIDE",
                academic_department_id=department.id,
                service_trade="GENERAL",
                priority="MEDIUM",
                status="SUBMITTED",
                reported_by_user_id=admin_user.id,
                location_room_or_block=f"Hall {idx}",
                created_at=now,
                sla_deadline=now + timedelta(hours=24),
            )
        )
    db.commit()
    bulk_pdf = client.get("/api/v1/issues/export/pdf", headers=_auth_header(admin_user))
    assert bulk_pdf.status_code == 200
    assert bulk_pdf.content.startswith(b"%PDF-1.4")
    assert b"Page 1 of 2" in bulk_pdf.content
    assert b"Page 2 of 2" in bulk_pdf.content
