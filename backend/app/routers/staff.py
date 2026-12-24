from datetime import datetime
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Form
from sqlalchemy.orm import Session
from sqlalchemy import or_, and_

from ..database import get_db
from ..models.issue import Issue
from ..models.user import User
from ..models.interactions import ProofPhoto, Comment
from ..schemas.issue import (
    IssueStatusUpdate,
    IssueAssign,
    IssueOut,
    validate_proof_photo_type,
    validate_upload_image_url,
)
from ..schemas.auth import UserOut
from ..services.auth_service import get_current_user, require_roles
from ..services.rate_limit_service import staff_mutation_rate_limit, upload_rate_limit
from ..services.scoping_service import apply_scoping_filter
from pathlib import Path
from ..services.upload_service import ensure_upload_reference_allowed, link_upload_record_to_issue
from ..services.observability_service import log_security_event
from .issues import enrich_issue_out

router = APIRouter(prefix="/api/v1/staff", tags=["Supervisor & Ground Staff Operations"])

@router.get("/technicians", response_model=List[UserOut])
def list_technicians(
    trade: Optional[str] = None,
    current_user: User = Depends(require_roles("SUPERVISOR", "ADMIN", "HOD")),
    db: Session = Depends(get_db)
):
    """List available ground technicians (Plumbers, Carpenters, Electricians, IT, Sweepers)."""
    query = db.query(User).filter(User.role == "TECHNICIAN")
    if trade:
        query = query.filter(User.trade_specialty == trade.upper())
    return query.all()

@router.get("/my-tasks", response_model=List[IssueOut])
def get_my_tasks(
    current_user: User = Depends(require_roles("TECHNICIAN", "SUPERVISOR", "ADMIN")),
    db: Session = Depends(get_db)
):
    """
    Ultra-simple mobile task list for ground staff.
    Returns tasks assigned to this technician or within their trade specialty.
    """
    if current_user.role == "TECHNICIAN":
        tech_trade = current_user.trade_specialty.strip().upper() if current_user.trade_specialty else ""
        if tech_trade:
            task_scope = or_(
                Issue.assigned_technician_id == current_user.id,
                and_(Issue.service_trade == tech_trade, Issue.status == "SUBMITTED")
            )
        else:
            task_scope = (Issue.assigned_technician_id == current_user.id)

        issues = db.query(Issue).filter(
            task_scope,
            Issue.status.in_(["SUBMITTED", "ASSIGNED", "IN_PROGRESS"])
        ).order_by(Issue.priority == "LECTURE_CRITICAL", Issue.created_at).all()
    else:
        # Supervisors see all active tickets needing attention
        issues = db.query(Issue).filter(
            Issue.status.in_(["SUBMITTED", "ASSIGNED", "IN_PROGRESS"])
        ).order_by(Issue.priority == "LECTURE_CRITICAL", Issue.created_at).all()

    return [enrich_issue_out(i, current_user.id, viewer_role=current_user.role) for i in issues]

def _get_staff_managed_issue(db: Session, issue_id: int, current_user: User) -> Issue:
    """Return an issue if it exists and respects HOD department/campus scoping."""
    issue = db.query(Issue).filter(Issue.id == issue_id).first()
    if not issue:
        raise HTTPException(status_code=404, detail="Issue not found")

    if current_user.role == "HOD":
        scoped_issue = (
            apply_scoping_filter(db.query(Issue).filter(Issue.id == issue_id), current_user, scope_view="ALL")
            .first()
        )
        if not scoped_issue:
            raise HTTPException(
                status_code=403,
                detail="Not authorised: HOD can only manage issues within their own department or campus-wide scope."
            )

    return issue

@router.put("/issues/{issue_id}/assign", dependencies=[Depends(staff_mutation_rate_limit)])
def assign_ticket(
    issue_id: int,
    assign_in: IssueAssign,
    current_user: User = Depends(require_roles("SUPERVISOR", "ADMIN", "HOD")),
    db: Session = Depends(get_db)
):
    """Supervisor assigns a ticket to a ground technician."""
    issue = _get_staff_managed_issue(db, issue_id, current_user)

    if issue.status in ["RESOLVED", "CLOSED"]:
        raise HTTPException(status_code=400, detail="Cannot assign a resolved or closed ticket")

    tech = db.query(User).filter(User.id == assign_in.assigned_technician_id, User.role == "TECHNICIAN").first()
    if not tech:
        raise HTTPException(status_code=400, detail="Invalid technician ID")

    issue.assigned_technician_id = tech.id
    issue.supervisor_id = current_user.id
    issue.status = "ASSIGNED"

    # Add activity log
    log = Comment(
        issue_id=issue.id,
        user_id=current_user.id,
        message=f"[ASSIGNMENT]: Supervisor {current_user.full_name} assigned task to {tech.full_name} ({tech.trade_specialty})",
        is_staff_only_note=True
    )
    db.add(log)
    db.commit()

    log_security_event(
        "issue.assigned",
        outcome="success",
        status_code=200,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
        issue_id=issue.id,
        assigned_technician_id=tech.id,
    )

    return {
        "message": f"Assigned to {tech.full_name}",
        "issue_id": issue.id,
        "status": issue.status,
        "assigned_to": tech.full_name
    }

TECHNICIAN_ALLOWED_STATUSES = {"IN_PROGRESS", "RESOLVED"}

@router.put("/issues/{issue_id}/status", dependencies=[Depends(staff_mutation_rate_limit)])
def update_status(
    issue_id: int,
    status_update: IssueStatusUpdate,
    current_user: User = Depends(require_roles("TECHNICIAN", "SUPERVISOR", "ADMIN", "HOD")),
    db: Session = Depends(get_db)
):
    """Technician or Supervisor updates issue status (e.g. IN_PROGRESS, RESOLVED)."""
    issue = _get_staff_managed_issue(db, issue_id, current_user)

    if issue.status == "CLOSED":
        raise HTTPException(status_code=400, detail="Issue is already closed and signed off")

    new_status = status_update.status.upper()

    # Rule: Starting work (transition to IN_PROGRESS)
    # 1. Ticket must be assigned to a technician
    # 2. Only the assigned technician can start work (not Supervisor, not another technician)
    if new_status == "IN_PROGRESS":
        if not issue.assigned_technician_id:
            raise HTTPException(
                status_code=400,
                detail="Cannot start work on an unassigned ticket. A technician must be assigned first."
            )
        if current_user.role != "TECHNICIAN" or current_user.id != issue.assigned_technician_id:
            raise HTTPException(
                status_code=403,
                detail="Not authorised: only the assigned technician can start work on this ticket."
            )
    elif current_user.role == "TECHNICIAN":
        # Technicians can only update statuses on tickets assigned directly to them
        if issue.assigned_technician_id and issue.assigned_technician_id != current_user.id:
            raise HTTPException(
                status_code=403,
                detail="Not authorised: this issue is assigned to a different technician."
            )
        if not issue.assigned_technician_id:
            tech_trade = current_user.trade_specialty.strip().upper() if current_user.trade_specialty else ""
            if not tech_trade or issue.service_trade != tech_trade:
                raise HTTPException(
                    status_code=403,
                    detail=f"Not authorised: issue requires trade '{issue.service_trade}', but you are registered as '{current_user.trade_specialty}'."
                )
            raise HTTPException(
                status_code=403,
                detail="Not authorised: ticket must be assigned to you before updating its status."
            )
        if new_status not in TECHNICIAN_ALLOWED_STATUSES:
            raise HTTPException(
                status_code=403,
                detail=f"Not authorised: technicians can only set status to IN_PROGRESS or RESOLVED, not '{new_status}'."
            )

    if new_status == "RESOLVED":
        proof_url = status_update.resolution_proof_url.strip() if status_update.resolution_proof_url else ""
        effective_proof = proof_url or (issue.resolution_proof_url or "").strip()
        if not effective_proof:
            raise HTTPException(
                status_code=400,
                detail="Resolution proof photo URL is required before marking an issue as RESOLVED."
            )
        issue.resolved_at = datetime.utcnow()
        if status_update.resolution_note:
            issue.resolution_note = status_update.resolution_note.strip()
        if proof_url:
            ensure_upload_reference_allowed(db, proof_url, current_user, target_issue_id=issue.id)
            issue.resolution_proof_url = proof_url
            link_upload_record_to_issue(
                db,
                proof_url,
                issue_id=issue.id,
                purpose="PROOF_AFTER_FIX",
            )

    previous_status = issue.status
    issue.status = new_status

    # Add work log comment
    note = status_update.resolution_note or f"Status changed to {new_status}"
    comment = Comment(
        issue_id=issue.id,
        user_id=current_user.id,
        message=f"[{new_status}]: {note}",
        is_staff_only_note=False
    )
    db.add(comment)
    db.commit()

    log_security_event(
        "issue.status_changed",
        outcome="success",
        status_code=200,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
        issue_id=issue.id,
        previous_status=previous_status,
        new_status=issue.status,
    )

    return {"message": f"Status updated to {new_status}", "issue_id": issue.id, "status": issue.status}

@router.post("/issues/{issue_id}/proof", dependencies=[Depends(upload_rate_limit)])
async def upload_proof(
    issue_id: int,
    request: Request,
    photo_url: str = Form(...),
    photo_type: str = Form("AFTER_FIX"),
    resolution_note: Optional[str] = Form(None),
    current_user: User = Depends(require_roles("TECHNICIAN", "SUPERVISOR", "ADMIN")),
    db: Session = Depends(get_db)
):
    """1-Click proof upload to verify completed repair and mark ticket as RESOLVED."""
    form_data = await request.form()
    effective_photo_type = form_data["photo_type"] if "photo_type" in form_data else photo_type
    try:
        clean_photo_type = validate_proof_photo_type(effective_photo_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    clean_url = photo_url.strip() if photo_url else ""
    if not clean_url:
        raise HTTPException(status_code=400, detail="Photo proof reference URL is required")
    try:
        clean_url = validate_upload_image_url(clean_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    issue = db.query(Issue).filter(Issue.id == issue_id).first()
    if not issue:
        raise HTTPException(status_code=404, detail="Issue not found")

    if issue.status == "CLOSED":
        raise HTTPException(status_code=400, detail="Issue is already closed and signed off")

    # Enforce technician assignment, trade specialty, and scoping consistently with update_status
    if current_user.role == "TECHNICIAN":
        if issue.assigned_technician_id and issue.assigned_technician_id != current_user.id:
            raise HTTPException(
                status_code=403,
                detail="Not authorised: this issue is assigned to a different technician."
            )
        tech_trade = current_user.trade_specialty.strip().upper() if current_user.trade_specialty else ""
        if not issue.assigned_technician_id:
            if not tech_trade or issue.service_trade != tech_trade:
                raise HTTPException(
                    status_code=403,
                    detail=f"Not authorised: issue requires trade '{issue.service_trade}', but you are registered as '{current_user.trade_specialty}'."
                )
            raise HTTPException(
                status_code=403,
                detail="Not authorised: ticket must be assigned to you before uploading proof."
            )
        if tech_trade and issue.service_trade != tech_trade:
            raise HTTPException(
                status_code=403,
                detail=f"Not authorised: issue requires trade '{issue.service_trade}', but you are registered as '{current_user.trade_specialty}'."
            )
        scoped_issue = (
            apply_scoping_filter(db.query(Issue).filter(Issue.id == issue_id), current_user, scope_view="ALL")
            .first()
        )
        if not scoped_issue:
            raise HTTPException(
                status_code=403,
                detail="Access denied: issue is outside your permitted scope."
            )

    ensure_upload_reference_allowed(db, clean_url, current_user, target_issue_id=issue.id)

    proof = ProofPhoto(
        issue_id=issue.id,
        photo_url=clean_url,
        photo_type=clean_photo_type,
        uploaded_by_user_id=current_user.id
    )
    db.add(proof)

    issue.resolution_proof_url = clean_url
    issue.status = "RESOLVED"
    issue.resolved_at = datetime.utcnow()
    if resolution_note:
        issue.resolution_note = resolution_note.strip()

    link_upload_record_to_issue(
        db,
        clean_url,
        issue_id=issue.id,
        purpose=f"PROOF_{clean_photo_type}",
    )

    note_text = resolution_note.strip() if resolution_note else "Work completed"
    log = Comment(
        issue_id=issue.id,
        user_id=current_user.id,
        message=f"[REPAIRED & RESOLVED]: Proof photo uploaded ({clean_url}). Note: {note_text}",
        is_staff_only_note=False
    )
    db.add(log)
    db.commit()

    log_security_event(
        "issue.proof_uploaded",
        outcome="success",
        status_code=200,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
        issue_id=issue.id,
        photo_type=clean_photo_type,
        filename=Path(clean_url).name,
    )

    return {
        "message": "Resolution proof uploaded and marked RESOLVED",
        "issue_id": issue.id,
        "proof_url": clean_url,
        "status": issue.status
    }
