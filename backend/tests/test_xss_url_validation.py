"""
Phase 7 Security Hardening Regression Tests:
Server-side URL validation for IssueCreate.image_url, PUT /status resolution_proof_url,
and POST /proof photo_url to block XSS/script/external URLs.
"""

from datetime import datetime, timedelta
import pytest

from app.models.issue import Issue
from tests.conftest import _auth_header


@pytest.fixture()
def assigned_issue(db, department, student_a, technician_user):
    issue = Issue(
        title="Broken Lab Sink",
        description="Pipe leak under sink",
        scope="DEPARTMENT_ONLY",
        academic_department_id=department.id,
        service_trade="PLUMBING",
        priority="HIGH",
        status="IN_PROGRESS",
        reported_by_user_id=student_a.id,
        assigned_technician_id=technician_user.id,
        location_room_or_block="Block A, Lab 102",
        sla_deadline=datetime.utcnow() + timedelta(hours=12),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


MALICIOUS_URLS = [
    "javascript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "https://evil.example.com/payload.png",
    "http://evil.example.com/payload.jpg",
    "//evil.example.com/payload.png",
    '/uploads/ok.png" onclick="alert(1)',
    "/uploads/../secret.png",
    "/uploads/xss.svg",
    "/uploads/page.html",
]


@pytest.mark.parametrize("bad_url", MALICIOUS_URLS)
def test_issue_create_rejects_invalid_image_url(client, student_a, department, bad_url):
    """IssueCreate.image_url must reject javascript:, data:, external, and malformed URLs."""
    resp = client.post(
        "/api/v1/issues",
        json={
            "title": "Issue With Malicious Image URL",
            "description": "Testing image_url validation",
            "scope": "DEPARTMENT_ONLY",
            "academic_department_id": department.id,
            "service_trade": "PLUMBING",
            "priority": "MEDIUM",
            "location_room_or_block": "Room 101",
            "image_url": bad_url,
        },
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 422


@pytest.mark.parametrize("bad_url", MALICIOUS_URLS)
def test_update_status_rejects_invalid_resolution_proof_url(
    client, db, technician_user, assigned_issue, bad_url
):
    """PUT /staff/issues/{id}/status must reject invalid resolution_proof_url with 422."""
    resp = client.put(
        f"/api/v1/staff/issues/{assigned_issue.id}/status",
        json={
            "status": "RESOLVED",
            "resolution_note": "Completed",
            "resolution_proof_url": bad_url,
        },
        headers=_auth_header(technician_user),
    )
    assert resp.status_code == 422
    db.refresh(assigned_issue)
    assert assigned_issue.status == "IN_PROGRESS"


@pytest.mark.parametrize("bad_url", MALICIOUS_URLS)
def test_upload_proof_rejects_invalid_photo_url(
    client, db, technician_user, assigned_issue, bad_url
):
    """POST /staff/issues/{id}/proof must reject malicious or non-/uploads/ photo_url."""
    resp = client.post(
        f"/api/v1/staff/issues/{assigned_issue.id}/proof",
        data={
            "photo_url": bad_url,
            "resolution_note": "Attempted URL injection",
        },
        headers=_auth_header(technician_user),
    )
    assert resp.status_code in (400, 422)
    db.refresh(assigned_issue)
    assert assigned_issue.status == "IN_PROGRESS"


def test_valid_upload_urls_accepted_across_endpoints(
    client, db, department, student_a, technician_user, assigned_issue
):
    """Legitimate /uploads/<filename>.(jpg|jpeg|png|webp) URLs continue working across all endpoints."""
    create_resp = client.post(
        "/api/v1/issues",
        json={
            "title": "Valid Attachment Issue",
            "description": "Has valid uploaded photo",
            "scope": "DEPARTMENT_ONLY",
            "academic_department_id": department.id,
            "service_trade": "PLUMBING",
            "priority": "MEDIUM",
            "location_room_or_block": "Room 103",
            "image_url": "/uploads/303ecc9ed44f42c4980e90d33b613bd9.png",
        },
        headers=_auth_header(student_a),
    )
    assert create_resp.status_code == 200
    assert create_resp.json()["image_url"] == "/uploads/303ecc9ed44f42c4980e90d33b613bd9.png"

    proof_resp = client.post(
        f"/api/v1/staff/issues/{assigned_issue.id}/proof",
        data={
            "photo_url": "/uploads/f3af4bd06d19444bb60fb9ddf4b155ec.webp",
            "resolution_note": "Replaced valve cleanly",
        },
        headers=_auth_header(technician_user),
    )
    assert proof_resp.status_code == 200
    assert proof_resp.json()["status"] == "RESOLVED"
