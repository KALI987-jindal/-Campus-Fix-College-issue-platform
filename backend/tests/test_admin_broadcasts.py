"""
Unit & Integration Tests for CampusFix Admin Broadcasts (/api/v1/admin/broadcasts).

Covers:
- Fetching active broadcasts (ordering, exclusion of dismissed/inactive notices)
- Creating broadcasts (ADMIN & SUPERVISOR allowed; HOD/TEACHER/STUDENT/TECHNICIAN blocked with 403; 401 unauth)
- Dismissing broadcasts (ADMIN-only soft delete; SUPERVISOR/HOD/other roles blocked with 403; 404 missing)
"""

from datetime import datetime, timedelta
from app.models.interactions import BroadcastNotice
from tests.conftest import _auth_header


def test_get_broadcasts_returns_only_active_notices_newest_first(client, db, admin_user):
    """GET /api/v1/admin/broadcasts returns active notices ordered newest-first and omits inactive."""
    now = datetime.utcnow()
    older = BroadcastNotice(
        title="Older Active Notice",
        message="Scheduled maintenance",
        scope="CAMPUS_WIDE",
        is_active=True,
        created_by_user_id=admin_user.id,
        created_at=now - timedelta(hours=5),
    )
    newer = BroadcastNotice(
        title="Newer Active Notice",
        message="Urgent water shutdown",
        scope="CAMPUS_WIDE",
        is_active=True,
        created_by_user_id=admin_user.id,
        created_at=now - timedelta(hours=1),
    )
    inactive = BroadcastNotice(
        title="Dismissed Notice",
        message="Old resolved outage",
        scope="CAMPUS_WIDE",
        is_active=False,
        created_by_user_id=admin_user.id,
        created_at=now,
    )
    db.add_all([older, newer, inactive])
    db.commit()

    resp = client.get("/api/v1/admin/broadcasts")
    assert resp.status_code == 200
    notices = resp.json()
    assert [n["title"] for n in notices] == ["Newer Active Notice", "Older Active Notice"]


def test_create_broadcast_role_permissions_and_persistence(
    client, db, student_a, teacher_same_dept, hod_user, technician_user, supervisor_user, admin_user
):
    """Only ADMIN and SUPERVISOR can publish broadcasts; unauthenticated returns 401 and others 403."""
    payload = {
        "title": "  Power Substation Maintenance  ",
        "message": "  Backup generator active from 2 PM to 4 PM.  ",
        "scope": "eng",
    }

    assert client.post("/api/v1/admin/broadcasts", json=payload).status_code == 401

    for unauthorized in [student_a, teacher_same_dept, hod_user, technician_user]:
        resp = client.post(
            "/api/v1/admin/broadcasts", json=payload, headers=_auth_header(unauthorized)
        )
        assert resp.status_code == 403

    # SUPERVISOR allowed
    sup_resp = client.post(
        "/api/v1/admin/broadcasts", json=payload, headers=_auth_header(supervisor_user)
    )
    assert sup_resp.status_code == 200
    sup_data = sup_resp.json()
    assert sup_data["title"] == "Power Substation Maintenance"
    assert sup_data["message"] == "Backup generator active from 2 PM to 4 PM."
    assert sup_data["scope"] == "ENG"
    assert sup_data["is_active"] is True

    # ADMIN allowed
    admin_resp = client.post(
        "/api/v1/admin/broadcasts",
        json={"title": "Network Upgrade", "message": "Core switch reboot tonight"},
        headers=_auth_header(admin_user),
    )
    assert admin_resp.status_code == 200
    assert admin_resp.json()["scope"] == "CAMPUS_WIDE"
    assert db.query(BroadcastNotice).count() == 2


def test_create_broadcast_validation_error(client, admin_user):
    """Missing required title or message returns HTTP 422."""
    resp = client.post(
        "/api/v1/admin/broadcasts",
        json={"scope": "CAMPUS_WIDE"},
        headers=_auth_header(admin_user),
    )
    assert resp.status_code == 422


def test_dismiss_broadcast_admin_only_soft_delete_and_not_found(
    client, db, admin_user, supervisor_user, hod_user, student_a, teacher_same_dept, technician_user
):
    """Only ADMIN can dismiss a broadcast (soft delete); non-admins get 403 and missing ID gets 404."""
    notice = BroadcastNotice(
        title="Temporary Water Shutdown",
        message="Block A water tank cleaning",
        scope="ENG",
        is_active=True,
        created_by_user_id=admin_user.id,
    )
    db.add(notice)
    db.commit()
    db.refresh(notice)

    assert client.delete(f"/api/v1/admin/broadcasts/{notice.id}").status_code == 401

    for non_admin in [supervisor_user, hod_user, teacher_same_dept, student_a, technician_user]:
        resp = client.delete(
            f"/api/v1/admin/broadcasts/{notice.id}",
            headers=_auth_header(non_admin),
        )
        assert resp.status_code == 403

    # Nonexistent ID -> 404
    missing = client.delete("/api/v1/admin/broadcasts/99999", headers=_auth_header(admin_user))
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Notice not found"

    # ADMIN dismisses -> soft delete (is_active=False) and excluded from active list
    ok = client.delete(f"/api/v1/admin/broadcasts/{notice.id}", headers=_auth_header(admin_user))
    assert ok.status_code == 200
    assert ok.json() == {"message": "Notice dismissed"}

    db.refresh(notice)
    assert notice.is_active is False
    assert client.get("/api/v1/admin/broadcasts").json() == []
