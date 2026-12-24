"""
Phase 32 Regression Tests:
Technician Proof Upload Authorization Hardening & Strict photo_type Validation
on POST /api/v1/staff/issues/{issue_id}/proof.
"""

from datetime import datetime, timedelta
import io
import pytest

from app import config as app_config
from app import main as app_main
from app.models.interactions import ProofPhoto
from app.models.issue import Issue
from app.schemas.issue import validate_proof_photo_type
from tests.conftest import _auth_header, _make_user

VALID_PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


def _make_issue(
    db,
    *,
    dept_id,
    reporter_id,
    trade="PLUMBING",
    status="SUBMITTED",
    scope="DEPARTMENT_ONLY",
    tech_id=None,
    is_faculty_private=False,
):
    issue = Issue(
        title=f"Phase32 {trade} Issue ({status})",
        description="Test issue for proof authorization hardening",
        scope=scope,
        academic_department_id=dept_id,
        service_trade=trade,
        priority="HIGH",
        status=status,
        reported_by_user_id=reporter_id,
        assigned_technician_id=tech_id,
        is_faculty_private=is_faculty_private,
        location_room_or_block="Block A, Room 204",
        sla_deadline=datetime.utcnow() + timedelta(hours=12),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


@pytest.fixture()
def tech_electrician(db, department):
    return _make_user(
        db,
        full_name="Tech Electrician",
        email="phase32_elec@campus.edu",
        role="TECHNICIAN",
        dept_id=department.id,
        trade="ELECTRICAL",
    )


# ── 1 & 9. Assigned vs Unassigned Matching-Trade Technician ──────────────────

def test_assigned_technician_with_matching_trade_can_upload_proof_using_temp_upload_dir(
    client, db, monkeypatch, tmp_path, department, student_a, technician_user
):
    """Assigned matching-trade technician uploads a real temp file and resolves ticket via /proof."""
    monkeypatch.setattr(app_config, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(app_main, "UPLOAD_DIR", tmp_path)

    issue = _make_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        trade="PLUMBING",
        status="IN_PROGRESS",
        tech_id=technician_user.id,
    )

    up_resp = client.post(
        "/api/v1/uploads",
        files={"file": ("fix.png", io.BytesIO(VALID_PNG_BYTES), "image/png")},
        headers=_auth_header(technician_user),
    )
    assert up_resp.status_code == 200
    uploaded_url = up_resp.json()["url"]

    proof_resp = client.post(
        f"/api/v1/staff/issues/{issue.id}/proof",
        data={"photo_url": uploaded_url, "photo_type": "AFTER_FIX", "resolution_note": "Pipe sealed"},
        headers=_auth_header(technician_user),
    )
    assert proof_resp.status_code == 200
    assert proof_resp.json()["status"] == "RESOLVED"
    db.refresh(issue)
    assert issue.status == "RESOLVED"
    assert issue.resolution_proof_url == uploaded_url


def test_unassigned_technician_with_matching_trade_gets_403_and_cannot_resolve_submitted_issue(
    client, db, department, student_a, technician_user
):
    """Matching-trade technician MUST NOT resolve an unassigned/SUBMITTED issue via /proof."""
    submitted_plumbing = _make_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        trade="PLUMBING",
        status="SUBMITTED",
        tech_id=None,
    )

    resp = client.post(
        f"/api/v1/staff/issues/{submitted_plumbing.id}/proof",
        data={"photo_url": "/uploads/bypass_attempt.png", "resolution_note": "Self-claimed via proof"},
        headers=_auth_header(technician_user),
    )
    assert resp.status_code == 403
    db.refresh(submitted_plumbing)
    assert submitted_plumbing.status == "SUBMITTED"
    assert submitted_plumbing.resolution_proof_url is None
    assert db.query(ProofPhoto).filter(ProofPhoto.issue_id == submitted_plumbing.id).count() == 0


# ── 3 & 4. Wrong Trade (Even When Assigned) & Out-of-Scope Issues ────────────

def test_assigned_technician_with_wrong_trade_is_rejected(
    client, db, department, student_a, tech_electrician
):
    """An assigned technician whose trade_specialty differs from issue.service_trade receives 403."""
    mismatched_issue = _make_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        trade="PLUMBING",
        status="IN_PROGRESS",
        tech_id=tech_electrician.id,
    )

    resp = client.post(
        f"/api/v1/staff/issues/{mismatched_issue.id}/proof",
        data={"photo_url": "/uploads/wrong_trade.png", "resolution_note": "Wrong specialty"},
        headers=_auth_header(tech_electrician),
    )
    assert resp.status_code == 403
    db.refresh(mismatched_issue)
    assert mismatched_issue.status == "IN_PROGRESS"
    assert mismatched_issue.resolution_proof_url is None


def test_technician_cannot_upload_proof_for_out_of_scope_or_other_tech_issue(
    client, db, department, department_b, student_a, teacher_other_dept, technician_user, tech_electrician
):
    """Technician is blocked (403) on other-trade faculty issues and other-technician assignments."""
    faculty_it = _make_issue(
        db,
        dept_id=department_b.id,
        reporter_id=teacher_other_dept.id,
        trade="IT",
        status="SUBMITTED",
        scope="FACULTY_ROOM",
        tech_id=None,
        is_faculty_private=True,
    )
    other_tech_plumbing = _make_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        trade="PLUMBING",
        status="IN_PROGRESS",
        tech_id=tech_electrician.id,
    )

    for target in (faculty_it, other_tech_plumbing):
        resp = client.post(
            f"/api/v1/staff/issues/{target.id}/proof",
            data={"photo_url": "/uploads/out_of_scope.png", "resolution_note": "Unauthorized"},
            headers=_auth_header(technician_user),
        )
        assert resp.status_code == 403
        db.refresh(target)
        assert target.resolution_proof_url is None


# ── 5. Supervisor / Admin Permissions Unchanged ──────────────────────────────

def test_supervisor_and_admin_can_still_submit_proof_when_authorized(
    client, db, department, student_a, supervisor_user, admin_user
):
    """Supervisor and Admin retain existing proof submission capability."""
    issue_sup = _make_issue(
        db, dept_id=department.id, reporter_id=student_a.id, trade="PLUMBING", status="SUBMITTED"
    )
    issue_adm = _make_issue(
        db, dept_id=department.id, reporter_id=student_a.id, trade="IT", status="ASSIGNED"
    )

    r_sup = client.post(
        f"/api/v1/staff/issues/{issue_sup.id}/proof",
        data={"photo_url": "/uploads/sup_proof.png", "photo_type": "AFTER_FIX", "resolution_note": "Sup fix"},
        headers=_auth_header(supervisor_user),
    )
    assert r_sup.status_code == 200
    assert r_sup.json()["status"] == "RESOLVED"

    r_adm = client.post(
        f"/api/v1/staff/issues/{issue_adm.id}/proof",
        data={"photo_url": "/uploads/adm_proof.png", "photo_type": "BEFORE_WORK", "resolution_note": "Admin doc"},
        headers=_auth_header(admin_user),
    )
    assert r_adm.status_code == 200
    assert r_adm.json()["status"] == "RESOLVED"


# ── 6, 7, 8. Strict photo_type Validation & Normalization ────────────────────

@pytest.mark.parametrize(
    "raw_type,expected_stored",
    [
        ("BEFORE_WORK", "BEFORE_WORK"),
        ("AFTER_FIX", "AFTER_FIX"),
        ("  before_work ", "BEFORE_WORK"),
        (" after_fix\t", "AFTER_FIX"),
    ],
)
def test_valid_photo_types_accepted_and_normalized(
    client, db, department, student_a, technician_user, raw_type, expected_stored
):
    """BEFORE_WORK and AFTER_FIX (with case/whitespace normalization) are accepted."""
    issue = _make_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        trade="PLUMBING",
        status="IN_PROGRESS",
        tech_id=technician_user.id,
    )

    resp = client.post(
        f"/api/v1/staff/issues/{issue.id}/proof",
        data={"photo_url": "/uploads/normalized_proof.png", "photo_type": raw_type, "resolution_note": "Done"},
        headers=_auth_header(technician_user),
    )
    assert resp.status_code == 200
    photo = db.query(ProofPhoto).filter(ProofPhoto.issue_id == issue.id).first()
    assert photo is not None
    assert photo.photo_type == expected_stored


@pytest.mark.parametrize(
    "invalid_type",
    ["", "   ", "BEFORE", "AFTER", "DURING_WORK", "NULL", "NONE", "12345", "<script>"],
)
def test_invalid_photo_type_returns_422_without_mutating_issue(
    client, db, department, student_a, technician_user, invalid_type
):
    """Invalid photo_type values must be rejected with HTTP 422 and leave issue unchanged."""
    issue = _make_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        trade="PLUMBING",
        status="IN_PROGRESS",
        tech_id=technician_user.id,
    )

    resp = client.post(
        f"/api/v1/staff/issues/{issue.id}/proof",
        data={"photo_url": "/uploads/rejected_type.png", "photo_type": invalid_type, "resolution_note": "Bad type"},
        headers=_auth_header(technician_user),
    )
    assert resp.status_code == 422
    db.refresh(issue)
    assert issue.status == "IN_PROGRESS"
    assert issue.resolution_proof_url is None
    assert db.query(ProofPhoto).filter(ProofPhoto.issue_id == issue.id).count() == 0


def test_photo_type_validator_rejects_null_and_non_string_types():
    """Validator helper rejects None, non-string types, and empty strings cleanly."""
    for bad in (None, 123, True, [], {}, "", "   "):
        with pytest.raises(ValueError):
            validate_proof_photo_type(bad)
