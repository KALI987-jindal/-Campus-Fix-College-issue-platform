"""
Phase 2 Security Hardening Regression Tests.

Covers:
1. Issue interactions (POST /upvote and POST /comments) scoping parity
2. Unknown/unexpected role fail-closed behavior in scoping_service.py
3. Malformed/non-integer JWT `sub` claims returning 401 instead of unhandled 500
"""

from datetime import datetime, timedelta
import pytest

from app.models.issue import Issue
from app.models.interactions import Upvote, Comment
from app.services.auth_service import create_access_token
from tests.conftest import _auth_header, _make_user


@pytest.fixture()
def multi_scope_issues(db, department, department_b, student_a, teacher_same_dept, teacher_other_dept):
    """Seed issues across departments, CAMPUS_WIDE, FACULTY_ROOM, and is_faculty_private."""
    now = datetime.utcnow()
    cse_dept = Issue(
        title="CSE Dept Network",
        description="Switch port down",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="IT",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="Block A, Lab 1",
        sla_deadline=now + timedelta(hours=24),
    )
    cse_faculty = Issue(
        title="CSE Faculty AC",
        description="Faculty room leak",
        scope="FACULTY_ROOM",
        academic_department_id=department.id,
        service_trade="ELECTRICAL",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=teacher_same_dept.id,
        is_faculty_private=True,
        location_room_or_block="Cabin A-201",
        sla_deadline=now + timedelta(hours=12),
    )
    me_dept = Issue(
        title="ME Dept Lathe",
        description="Motor fault",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department_b.id,
        service_trade="GENERAL",
        priority="HIGH",
        status="SUBMITTED",
        reported_by_user_id=teacher_other_dept.id,
        location_room_or_block="Block B, Bay 2",
        sla_deadline=now + timedelta(hours=12),
    )
    me_faculty = Issue(
        title="ME Faculty Cabin",
        description="Door latch broken",
        scope="FACULTY_ROOM",
        academic_department_id=department_b.id,
        service_trade="CIVIL_CARPENTRY",
        priority="MEDIUM",
        status="SUBMITTED",
        reported_by_user_id=teacher_other_dept.id,
        is_faculty_private=True,
        location_room_or_block="Cabin B-104",
        sla_deadline=now + timedelta(hours=24),
    )
    campus_wide = Issue(
        title="Campus Fountain Tap",
        description="Leaking valve",
        scope="CAMPUS_WIDE",
        academic_department_id=department.id,
        service_trade="PLUMBING",
        priority="LOW",
        status="SUBMITTED",
        reported_by_user_id=student_a.id,
        location_room_or_block="Central Lawn",
        sla_deadline=now + timedelta(hours=72),
    )
    issues = [cse_dept, cse_faculty, me_dept, me_faculty, campus_wide]
    db.add_all(issues)
    db.commit()
    for iss in issues:
        db.refresh(iss)

    return {
        "cse_dept": cse_dept,
        "cse_faculty": cse_faculty,
        "me_dept": me_dept,
        "me_faculty": me_faculty,
        "campus_wide": campus_wide,
    }


# ── 1. Issue Interactions (Upvote & Comment) Scoping Tests ────────────────────

def test_upvote_enforces_department_faculty_and_trade_scoping(
    client, db, student_a, student_b, teacher_same_dept, hod_user, technician_user, multi_scope_issues
):
    """Users cannot upvote issues outside their permitted department, faculty-privacy, or trade scope."""
    # Unauthorized upvotes -> 403
    assert client.post(
        f"/api/v1/issues/{multi_scope_issues['me_dept'].id}/upvote",
        headers=_auth_header(student_a),
    ).status_code == 403

    fac_resp = client.post(
        f"/api/v1/issues/{multi_scope_issues['cse_faculty'].id}/upvote",
        headers=_auth_header(student_a),
    )
    assert fac_resp.status_code == 403
    assert "confidential faculty room issue" in fac_resp.json()["detail"]

    for actor in (teacher_same_dept, hod_user):
        for key in ("me_dept", "me_faculty"):
            assert client.post(
                f"/api/v1/issues/{multi_scope_issues[key].id}/upvote",
                headers=_auth_header(actor),
            ).status_code == 403

    assert client.post(
        f"/api/v1/issues/{multi_scope_issues['cse_dept'].id}/upvote",
        headers=_auth_header(technician_user),
    ).status_code == 403

    assert db.query(Upvote).count() == 0

    # Legitimate upvotes -> 200
    assert client.post(
        f"/api/v1/issues/{multi_scope_issues['cse_dept'].id}/upvote",
        headers=_auth_header(student_b),
    ).status_code == 200
    assert client.post(
        f"/api/v1/issues/{multi_scope_issues['campus_wide'].id}/upvote",
        headers=_auth_header(student_a),
    ).status_code == 200
    assert client.post(
        f"/api/v1/issues/{multi_scope_issues['cse_faculty'].id}/upvote",
        headers=_auth_header(teacher_same_dept),
    ).status_code == 200


def test_comment_enforces_department_faculty_and_trade_scoping(
    client, db, student_a, student_b, teacher_same_dept, hod_user, technician_user, admin_user, multi_scope_issues
):
    """Users cannot comment on issues outside their permitted department, faculty-privacy, or trade scope."""
    payload = {"message": "Unauthorized comment attempt", "is_staff_only_note": False}

    assert client.post(
        f"/api/v1/issues/{multi_scope_issues['me_dept'].id}/comments",
        json=payload,
        headers=_auth_header(student_a),
    ).status_code == 403

    fac_resp = client.post(
        f"/api/v1/issues/{multi_scope_issues['cse_faculty'].id}/comments",
        json=payload,
        headers=_auth_header(student_a),
    )
    assert fac_resp.status_code == 403
    assert "confidential faculty room issue" in fac_resp.json()["detail"]

    for actor in (teacher_same_dept, hod_user):
        for key in ("me_dept", "me_faculty"):
            assert client.post(
                f"/api/v1/issues/{multi_scope_issues[key].id}/comments",
                json=payload,
                headers=_auth_header(actor),
            ).status_code == 403

    assert client.post(
        f"/api/v1/issues/{multi_scope_issues['cse_dept'].id}/comments",
        json=payload,
        headers=_auth_header(technician_user),
    ).status_code == 403

    assert db.query(Comment).count() == 0

    # Legitimate comments -> 200
    assert client.post(
        f"/api/v1/issues/{multi_scope_issues['cse_dept'].id}/comments",
        json={"message": "Same dept student update", "is_staff_only_note": False},
        headers=_auth_header(student_b),
    ).status_code == 200
    assert client.post(
        f"/api/v1/issues/{multi_scope_issues['cse_faculty'].id}/comments",
        json={"message": "Faculty follow-up", "is_staff_only_note": False},
        headers=_auth_header(teacher_same_dept),
    ).status_code == 200
    assert client.post(
        f"/api/v1/issues/{multi_scope_issues['me_faculty'].id}/comments",
        json={"message": "Admin note", "is_staff_only_note": True},
        headers=_auth_header(admin_user),
    ).status_code == 200


# ── 2. Unknown Role Fail-Closed Scoping Tests ─────────────────────────────────

def test_unknown_role_cannot_bypass_issue_feed_or_direct_access(
    client, db, department, multi_scope_issues
):
    """An unexpected or unknown user role must fail closed on feeds, details, and interactions."""
    unknown_user = _make_user(
        db,
        full_name="Unexpected Role User",
        email="guest@campus.edu",
        role="GUEST",
        dept_id=department.id,
    )

    feed_resp = client.get("/api/v1/issues?scope_view=ALL", headers=_auth_header(unknown_user))
    assert feed_resp.status_code == 200
    assert feed_resp.json() == []

    for key in ("cse_dept", "cse_faculty", "campus_wide"):
        issue_id = multi_scope_issues[key].id
        assert client.get(f"/api/v1/issues/{issue_id}", headers=_auth_header(unknown_user)).status_code == 403
        assert client.post(f"/api/v1/issues/{issue_id}/upvote", headers=_auth_header(unknown_user)).status_code == 403
        assert client.post(
            f"/api/v1/issues/{issue_id}/comments",
            json={"message": "Bypass attempt"},
            headers=_auth_header(unknown_user),
        ).status_code == 403


def test_all_six_valid_roles_preserve_feed_access(
    client, student_a, teacher_same_dept, hod_user, technician_user, supervisor_user, admin_user, multi_scope_issues
):
    """All six legitimate roles retain their exact scoped feed results."""
    assert {i["title"] for i in client.get("/api/v1/issues?scope_view=ALL", headers=_auth_header(student_a)).json()} == {
        "CSE Dept Network",
        "Campus Fountain Tap",
    }
    for fac in (teacher_same_dept, hod_user):
        assert {i["title"] for i in client.get("/api/v1/issues?scope_view=ALL", headers=_auth_header(fac)).json()} == {
            "CSE Dept Network",
            "CSE Faculty AC",
            "Campus Fountain Tap",
        }
    assert {i["title"] for i in client.get("/api/v1/issues?scope_view=ALL", headers=_auth_header(technician_user)).json()} == {
        "Campus Fountain Tap",
    }
    for elevated in (supervisor_user, admin_user):
        assert len(client.get("/api/v1/issues?scope_view=ALL", headers=_auth_header(elevated)).json()) == 5


# ── 3. Malformed JWT `sub` Claim Tests ────────────────────────────────────────

@pytest.mark.parametrize("bad_sub", ["not-an-int", "", "1.5", True, ["1"]])
def test_malformed_jwt_sub_claim_returns_401(client, student_a, bad_sub):
    """Validly signed JWTs with non-integer or malformed sub claims must return HTTP 401."""
    token = create_access_token({"sub": bad_sub, "role": "STUDENT"})
    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Could not validate credentials or session expired"
    assert resp.headers.get("www-authenticate") == "Bearer"
