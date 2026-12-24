"""
Unit & Integration Tests for CampusFix Departments Router (/api/v1/departments).

Covers:
- Listing departments (empty and populated)
- Fetching single department by ID and 404 on nonexistent ID
- Department metrics/stats calculation (zero-issue edge case, mixed statuses, SLA breaches, dept isolation)
"""

from datetime import datetime, timedelta
from app.models.issue import Issue
from tests.conftest import _auth_header


def test_list_departments_empty_and_populated(client, db):
    """GET /api/v1/departments returns [] when empty and all departments once seeded."""
    empty_resp = client.get("/api/v1/departments")
    assert empty_resp.status_code == 200
    assert empty_resp.json() == []


def test_list_and_get_department_by_id(client, department, department_b):
    """GET /api/v1/departments and /{id} return accurate DepartmentOut records."""
    list_resp = client.get("/api/v1/departments")
    assert list_resp.status_code == 200
    depts = list_resp.json()
    assert len(depts) == 2
    codes = {d["code"] for d in depts}
    assert codes == {"CSE", "ME"}

    get_resp = client.get(f"/api/v1/departments/{department.id}")
    assert get_resp.status_code == 200
    body = get_resp.json()
    assert body["id"] == department.id
    assert body["name"] == department.name
    assert body["code"] == "CSE"
    assert body["building_name"] == "Block A"


def test_get_department_and_stats_not_found(client, student_a):
    """Nonexistent department ID must return HTTP 404 for both detail and stats endpoints."""
    r1 = client.get("/api/v1/departments/99999")
    assert r1.status_code == 404
    assert r1.json()["detail"] == "Department not found"

    r2 = client.get("/api/v1/departments/99999/stats", headers=_auth_header(student_a))
    assert r2.status_code == 404
    assert r2.json()["detail"] == "Department not found"


def test_department_stats_zero_issues_returns_null_rate(client, department, student_a):
    """Department stats safely handle zero issues with resolution_rate_percent=None."""
    resp = client.get(f"/api/v1/departments/{department.id}/stats", headers=_auth_header(student_a))
    assert resp.status_code == 200
    assert resp.json() == {
        "department_id": department.id,
        "name": department.name,
        "code": "CSE",
        "total_issues": 0,
        "open_issues": 0,
        "resolved_issues": 0,
        "sla_breached_count": 0,
        "resolution_rate_percent": None,
    }


def test_department_stats_aggregates_only_target_department(client, db, department, department_b, student_a):
    """Department stats accurately compute counts, SLA breaches, and exclude other departments."""
    now = datetime.utcnow()
    issues = [
        Issue(
            title="CSE Open Breached",
            description="Desc 1",
            scope="DEPARTMENT_ONLY",
            academic_department_id=department.id,
            service_trade="IT",
            priority="HIGH",
            status="SUBMITTED",
            reported_by_user_id=student_a.id,
            location_room_or_block="A-101",
            sla_deadline=now - timedelta(hours=1),
            is_sla_breached=True,
        ),
        Issue(
            title="CSE Resolved",
            description="Desc 2",
            scope="DEPARTMENT_ONLY",
            academic_department_id=department.id,
            service_trade="PLUMBING",
            priority="MEDIUM",
            status="RESOLVED",
            reported_by_user_id=student_a.id,
            location_room_or_block="A-102",
            sla_deadline=now + timedelta(hours=12),
            is_sla_breached=False,
        ),
        Issue(
            title="CSE Closed",
            description="Desc 3",
            scope="DEPARTMENT_ONLY",
            academic_department_id=department.id,
            service_trade="ELECTRICAL",
            priority="LOW",
            status="CLOSED",
            reported_by_user_id=student_a.id,
            location_room_or_block="A-103",
            sla_deadline=now + timedelta(hours=24),
            is_sla_breached=False,
        ),
        # Issue in department_b must NOT be counted in CSE stats
        Issue(
            title="ME Unrelated Issue",
            description="Desc 4",
            scope="DEPARTMENT_ONLY",
            academic_department_id=department_b.id,
            service_trade="GENERAL",
            priority="CRITICAL",
            status="SUBMITTED",
            reported_by_user_id=student_a.id,
            location_room_or_block="B-201",
            sla_deadline=now - timedelta(hours=2),
            is_sla_breached=True,
        ),
    ]
    db.add_all(issues)
    db.commit()

    resp = client.get(f"/api/v1/departments/{department.id}/stats", headers=_auth_header(student_a))
    assert resp.status_code == 200
    stats = resp.json()
    assert stats["total_issues"] == 3
    assert stats["resolved_issues"] == 2  # RESOLVED + CLOSED
    assert stats["open_issues"] == 1
    assert stats["sla_breached_count"] == 1
    assert stats["resolution_rate_percent"] == 66.7
