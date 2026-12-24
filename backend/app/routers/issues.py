import re
from datetime import datetime, timedelta
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile, File
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from sqlalchemy import asc, case, desc, func, or_

from ..database import get_db
from ..models.issue import Issue
from ..models.user import User
from ..models.department import Department
from ..models.interactions import Upvote, Comment, ProofPhoto
from ..schemas.issue import (
    IssueCreate, IssueOut, IssueVerify,
    CommentCreate, CommentOut
)
from ..services.auth_service import get_current_user
from ..services.export_service import generate_issues_csv, generate_issues_pdf
from ..services.rate_limit_service import (
    comment_rate_limit,
    issue_create_rate_limit,
    issue_verify_rate_limit,
    upvote_rate_limit,
)
from ..services.scoping_service import apply_scoping_filter
from ..services.upload_service import ensure_upload_reference_allowed, link_upload_record_to_issue
from ..services.observability_service import log_security_event

router = APIRouter(prefix="/api/v1/issues", tags=["Issues & Feeds"])

def calculate_sla_deadline(priority: str) -> datetime:
    now = datetime.utcnow()
    p = priority.upper()
    if p == "LECTURE_CRITICAL":
        return now + timedelta(minutes=15)
    elif p == "CRITICAL":
        return now + timedelta(hours=2)
    elif p == "HIGH":
        return now + timedelta(hours=12)
    elif p == "MEDIUM":
        return now + timedelta(hours=24)
    else:  # LOW
        return now + timedelta(hours=72)

STAFF_NOTE_ROLES = {"TEACHER", "HOD", "TECHNICIAN", "SUPERVISOR", "ADMIN"}

def enrich_issue_out(
    issue: Issue,
    current_user_id: Optional[int] = None,
    viewer_role: Optional[str] = None
) -> dict:
    has_upvoted = False
    if current_user_id and issue.upvotes:
        has_upvoted = any(u.user_id == current_user_id for u in issue.upvotes)

    reporter_name = "Anonymous Student" if issue.is_anonymous else (issue.reported_by.full_name if issue.reported_by else "Unknown")
    reporter_role = issue.reported_by.role if issue.reported_by else "STUDENT"

    can_view_staff_notes = viewer_role in STAFF_NOTE_ROLES
    comments_out = []
    if issue.comments:
        ordered_comments = sorted(
            issue.comments,
            key=lambda c: (c.created_at or datetime.min, c.id or 0),
        )
        for c in ordered_comments:
            if c.is_staff_only_note and not can_view_staff_notes:
                continue
            comments_out.append({
                "id": c.id,
                "user_id": c.user_id,
                "user_name": c.user.full_name if c.user else "User",
                "user_role": c.user.role if c.user else "STUDENT",
                "message": c.message,
                "is_staff_only_note": c.is_staff_only_note,
                "created_at": c.created_at
            })

    proofs_out = []
    if issue.proof_photos:
        for p in issue.proof_photos:
            proofs_out.append({
                "id": p.id,
                "photo_url": p.photo_url,
                "photo_type": p.photo_type,
                "uploaded_by_user_id": p.uploaded_by_user_id,
                "uploaded_at": p.uploaded_at
            })

    return {
        "id": issue.id,
        "title": issue.title,
        "description": issue.description,
        "scope": issue.scope,
        "academic_department_id": issue.academic_department_id,
        "academic_department_name": issue.academic_department.name if issue.academic_department else None,
        "service_trade": issue.service_trade,
        "priority": issue.priority,
        "status": issue.status,
        "reported_by_user_id": issue.reported_by_user_id,
        "reported_by_name": reporter_name,
        "reported_by_role": reporter_role,
        "assigned_technician_id": issue.assigned_technician_id,
        "assigned_technician_name": issue.assigned_technician.full_name if issue.assigned_technician else None,
        "supervisor_id": issue.supervisor_id,
        "location_room_or_block": issue.location_room_or_block,
        "teacher_availability_slot": issue.teacher_availability_slot,
        "image_url": issue.image_url,
        "resolution_proof_url": issue.resolution_proof_url,
        "resolution_note": issue.resolution_note,
        "upvotes_count": issue.upvotes_count,
        "is_anonymous": issue.is_anonymous,
        "is_faculty_private": issue.is_faculty_private,
        "sla_deadline": issue.sla_deadline,
        "is_sla_breached": issue.is_sla_breached,
        "star_rating": issue.star_rating,
        "feedback_comment": issue.feedback_comment,
        "created_at": issue.created_at,
        "resolved_at": issue.resolved_at,
        "closed_at": issue.closed_at,
        "user_has_upvoted": has_upvoted,
        "comments": comments_out,
        "proof_photos": proofs_out
    }

def _parse_iso_date(raw_date: Optional[str], end_of_day: bool = False) -> Optional[datetime]:
    if not raw_date or not raw_date.strip():
        return None
    try:
        parsed = datetime.strptime(raw_date.strip(), "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Dates must use YYYY-MM-DD format")
    if end_of_day:
        return parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
    return parsed


def _parse_issue_id_query(raw_q: str) -> Optional[int]:
    cleaned = raw_q.strip().upper()
    m = re.match(r"^(?:#?\s*TICKET[-\s]*)?#?(\d+)$", cleaned)
    if not m:
        return None
    try:
        val = int(m.group(1))
        return val if val > 0 else None
    except ValueError:
        return None


def _query_filtered_issues(
    db: Session,
    current_user: User,
    scope_view: str = "ALL",
    status: Optional[str] = None,
    service_trade: Optional[str] = None,
    priority: Optional[str] = None,
    department_id: Optional[int] = None,
    q: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    assigned_technician_id: Optional[int] = None,
    sort: str = "default",
) -> List[Issue]:
    """
    Single authorized query pipeline shared by issue feeds, global search, and CSV/PDF exports.
    Always enforces apply_scoping_filter and explicit student faculty-privacy exclusion first.
    """
    base_query = db.query(Issue).outerjoin(Department, Issue.academic_department_id == Department.id)
    filtered_query = apply_scoping_filter(base_query, current_user, scope_view=(scope_view or "ALL").upper())
    if current_user.role == "STUDENT":
        filtered_query = filtered_query.filter(
            Issue.scope != "FACULTY_ROOM",
            Issue.is_faculty_private == False,
        )

    if status:
        filtered_query = filtered_query.filter(Issue.status == status.strip().upper())
    if service_trade:
        filtered_query = filtered_query.filter(Issue.service_trade == service_trade.strip().upper())
    if priority:
        filtered_query = filtered_query.filter(Issue.priority == priority.strip().upper())
    if department_id is not None:
        filtered_query = filtered_query.filter(Issue.academic_department_id == department_id)

    if assigned_technician_id is not None:
        role = (current_user.role or "").strip().upper()
        if role in {"ADMIN", "SUPERVISOR", "HOD"} or (
            role == "TECHNICIAN" and assigned_technician_id == current_user.id
        ):
            filtered_query = filtered_query.filter(Issue.assigned_technician_id == assigned_technician_id)
        else:
            raise HTTPException(
                status_code=403,
                detail="Not authorised to filter by assigned technician",
            )

    dt_from = _parse_iso_date(date_from, end_of_day=False)
    dt_to = _parse_iso_date(date_to, end_of_day=True)
    if dt_from and dt_to and dt_from > dt_to:
        raise HTTPException(status_code=400, detail="date_from must be on or before date_to")
    if dt_from:
        filtered_query = filtered_query.filter(Issue.created_at >= dt_from)
    if dt_to:
        filtered_query = filtered_query.filter(Issue.created_at <= dt_to)

    if q and q.strip():
        needle = q.strip()[:120]
        like_term = f"%{needle}%"
        search_clauses = [
            Issue.title.ilike(like_term),
            Issue.description.ilike(like_term),
            Issue.location_room_or_block.ilike(like_term),
            Issue.status.ilike(like_term),
            Department.name.ilike(like_term),
            Department.code.ilike(like_term),
        ]
        exact_id = _parse_issue_id_query(needle)
        if exact_id is not None:
            search_clauses.append(Issue.id == exact_id)
        filtered_query = filtered_query.filter(or_(*search_clauses))

    sort_key = (sort or "default").strip().lower()
    if sort_key == "newest":
        return filtered_query.order_by(desc(Issue.created_at), desc(Issue.id)).all()
    if sort_key == "oldest":
        return filtered_query.order_by(asc(Issue.created_at), asc(Issue.id)).all()
    if sort_key == "priority":
        priority_rank = case(
            (Issue.priority == "LECTURE_CRITICAL", 5),
            (Issue.priority == "CRITICAL", 4),
            (Issue.priority == "HIGH", 3),
            (Issue.priority == "MEDIUM", 2),
            (Issue.priority == "LOW", 1),
            else_=0,
        )
        return filtered_query.order_by(desc(priority_rank), desc(Issue.created_at), desc(Issue.id)).all()
    if sort_key == "updated":
        updated_expr = func.coalesce(Issue.closed_at, Issue.resolved_at, Issue.created_at)
        return filtered_query.order_by(desc(updated_expr), desc(Issue.id)).all()

    return filtered_query.order_by(
        desc(Issue.priority == "LECTURE_CRITICAL"),
        desc(Issue.upvotes_count),
        desc(Issue.created_at),
    ).all()


@router.get("", response_model=List[IssueOut])
def get_scoped_issues(
    scope_view: str = Query("ALL", description="ALL, DEPARTMENT_ONLY, CAMPUS_WIDE, FACULTY_ROOM"),
    status: Optional[str] = None,
    service_trade: Optional[str] = None,
    priority: Optional[str] = None,
    department_id: Optional[int] = Query(None, gt=0),
    q: Optional[str] = Query(None, max_length=120),
    date_from: Optional[str] = Query(None, max_length=10),
    date_to: Optional[str] = Query(None, max_length=10),
    assigned_technician_id: Optional[int] = Query(None, gt=0),
    sort: str = Query("default", max_length=20),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Core scoped feed, global search, multi-filter, and sorting endpoint.
    Automatically enforces role and department boundaries.
    """
    issues = _query_filtered_issues(
        db=db,
        current_user=current_user,
        scope_view=scope_view,
        status=status,
        service_trade=service_trade,
        priority=priority,
        department_id=department_id,
        q=q,
        date_from=date_from,
        date_to=date_to,
        assigned_technician_id=assigned_technician_id,
        sort=sort,
    )
    return [enrich_issue_out(i, current_user.id, viewer_role=current_user.role) for i in issues]


def _describe_export_filters(
    scope_view: str,
    status: Optional[str],
    service_trade: Optional[str],
    priority: Optional[str],
    q: Optional[str],
) -> str:
    parts = []
    if scope_view and scope_view.upper() != "ALL":
        parts.append(f"Scope={scope_view.upper()}")
    if status:
        parts.append(f"Status={status.upper()}")
    if priority:
        parts.append(f"Priority={priority.upper()}")
    if service_trade:
        parts.append(f"Category={service_trade.upper()}")
    if q and q.strip():
        parts.append(f"Search='{q.strip()[:24]}'")
    return ", ".join(parts) if parts else "All permitted records"


@router.get("/export/csv")
def export_issues_csv(
    scope_view: str = Query("ALL"),
    status: Optional[str] = None,
    service_trade: Optional[str] = None,
    priority: Optional[str] = None,
    department_id: Optional[int] = Query(None, gt=0),
    q: Optional[str] = Query(None, max_length=120),
    date_from: Optional[str] = Query(None, max_length=10),
    date_to: Optional[str] = Query(None, max_length=10),
    assigned_technician_id: Optional[int] = Query(None, gt=0),
    sort: str = Query("newest", max_length=20),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export strictly role-scoped issues matching current filters as formula-safe CSV."""
    issues = _query_filtered_issues(
        db=db,
        current_user=current_user,
        scope_view=scope_view,
        status=status,
        service_trade=service_trade,
        priority=priority,
        department_id=department_id,
        q=q,
        date_from=date_from,
        date_to=date_to,
        assigned_technician_id=assigned_technician_id,
        sort=sort,
    )
    enriched = [enrich_issue_out(i, current_user.id, viewer_role=current_user.role) for i in issues]
    include_tech = (current_user.role or "").upper() in {"ADMIN", "SUPERVISOR", "HOD", "TEACHER", "TECHNICIAN"}
    csv_body = generate_issues_csv(enriched, include_technician_name=include_tech)
    log_security_event(
        "issues.exported",
        outcome="success",
        status_code=200,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
        format="csv",
        row_count=len(enriched),
    )
    return Response(
        content=csv_body.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="campusfix-issues-report.csv"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/export/pdf")
def export_issues_pdf(
    scope_view: str = Query("ALL"),
    status: Optional[str] = None,
    service_trade: Optional[str] = None,
    priority: Optional[str] = None,
    department_id: Optional[int] = Query(None, gt=0),
    q: Optional[str] = Query(None, max_length=120),
    date_from: Optional[str] = Query(None, max_length=10),
    date_to: Optional[str] = Query(None, max_length=10),
    assigned_technician_id: Optional[int] = Query(None, gt=0),
    sort: str = Query("newest", max_length=20),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export strictly role-scoped issues matching current filters as a multi-page PDF report."""
    issues = _query_filtered_issues(
        db=db,
        current_user=current_user,
        scope_view=scope_view,
        status=status,
        service_trade=service_trade,
        priority=priority,
        department_id=department_id,
        q=q,
        date_from=date_from,
        date_to=date_to,
        assigned_technician_id=assigned_technician_id,
        sort=sort,
    )
    enriched = [enrich_issue_out(i, current_user.id, viewer_role=current_user.role) for i in issues]
    include_tech = (current_user.role or "").upper() in {"ADMIN", "SUPERVISOR", "HOD", "TEACHER", "TECHNICIAN"}
    filter_summary = _describe_export_filters(scope_view, status, service_trade, priority, q)
    pdf_bytes = generate_issues_pdf(
        enriched,
        viewer_role=(current_user.role or "USER").upper(),
        filters_label=filter_summary,
        include_technician_name=include_tech,
    )
    log_security_event(
        "issues.exported",
        outcome="success",
        status_code=200,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
        format="pdf",
        row_count=len(enriched),
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="campusfix-issues-report.pdf"',
            "X-Content-Type-Options": "nosniff",
        },
    )

@router.post("", response_model=IssueOut, dependencies=[Depends(issue_create_rate_limit)])
def create_issue(
    issue_in: IssueCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Create a new issue.
    Supports Department-Only, Campus-Wide, and Faculty-Room scopes.
    """
    # Verify academic department
    dept = db.query(Department).filter(Department.id == issue_in.academic_department_id).first()
    if not dept:
        raise HTTPException(status_code=400, detail="Invalid academic department ID")

    # Faculty room issues can only be reported by teachers, HODs, or admin
    is_faculty_private = False
    scope = issue_in.scope.upper()
    if scope == "FACULTY_ROOM":
        if current_user.role not in ["TEACHER", "HOD", "ADMIN"]:
            raise HTTPException(
                status_code=403,
                detail="Only Teachers and Faculty members can report Faculty Room issues"
            )
        is_faculty_private = True

    # Enforce department boundaries for STUDENT, TEACHER, and HOD on creation
    if current_user.role in {"STUDENT", "TEACHER", "HOD"}:
        if scope == "CAMPUS_WIDE":
            is_central_dept = (dept.code or "").upper() == "CENTRAL"
            is_own_dept = (
                current_user.academic_department_id is not None
                and issue_in.academic_department_id == current_user.academic_department_id
            )
            if not (is_central_dept or is_own_dept):
                raise HTTPException(
                    status_code=403,
                    detail="Not authorised: campus-wide issues may only reference the central campus facility or your own academic department."
                )
        else:
            if (
                current_user.academic_department_id is None
                or issue_in.academic_department_id != current_user.academic_department_id
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Not authorised: you can only create department-scoped issues for your own academic department."
                )

    # Lecture-Critical priority can only be set by Teachers / Faculty
    priority = issue_in.priority.upper()
    if priority == "LECTURE_CRITICAL" and current_user.role not in ["TEACHER", "HOD", "ADMIN"]:
        priority = "HIGH"

    ensure_upload_reference_allowed(db, issue_in.image_url, current_user)

    new_issue = Issue(
        title=issue_in.title.strip(),
        description=issue_in.description.strip(),
        scope=scope,
        academic_department_id=issue_in.academic_department_id,
        service_trade=issue_in.service_trade.upper(),
        priority=priority,
        status="SUBMITTED",
        reported_by_user_id=current_user.id,
        location_room_or_block=issue_in.location_room_or_block.strip(),
        teacher_availability_slot=issue_in.teacher_availability_slot,
        image_url=issue_in.image_url,
        is_anonymous=issue_in.is_anonymous,
        is_faculty_private=is_faculty_private,
        sla_deadline=calculate_sla_deadline(priority),
        is_sla_breached=False,
        upvotes_count=0
    )

    db.add(new_issue)
    db.flush()
    link_upload_record_to_issue(
        db,
        issue_in.image_url,
        issue_id=new_issue.id,
        purpose="ISSUE_ATTACHMENT",
    )
    db.commit()
    db.refresh(new_issue)

    return enrich_issue_out(new_issue, current_user.id, viewer_role=current_user.role)

def _get_accessible_issue(db: Session, issue_id: int, current_user: User) -> Issue:
    """Return an issue if it exists and lies within current_user's permitted scope."""
    issue = db.query(Issue).filter(Issue.id == issue_id).first()
    if not issue:
        raise HTTPException(status_code=404, detail="Issue not found")

    # Privacy check for students: cannot view or interact with faculty room tickets
    if current_user.role == "STUDENT" and (issue.scope == "FACULTY_ROOM" or issue.is_faculty_private):
        raise HTTPException(status_code=403, detail="Access denied: confidential faculty room issue")

    # Enforce the same department/campus/trade scoping rules as the issue feed
    scoped_issue = (
        apply_scoping_filter(db.query(Issue).filter(Issue.id == issue_id), current_user, scope_view="ALL")
        .first()
    )
    if not scoped_issue:
        raise HTTPException(status_code=403, detail="Access denied: issue is outside your permitted scope")

    return scoped_issue

@router.get("/{issue_id}", response_model=IssueOut)
def get_issue(
    issue_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    issue = _get_accessible_issue(db, issue_id, current_user)
    return enrich_issue_out(issue, current_user.id, viewer_role=current_user.role)

@router.post("/{issue_id}/upvote", dependencies=[Depends(upvote_rate_limit)])
def toggle_upvote(
    issue_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    issue = _get_accessible_issue(db, issue_id, current_user)

    existing_upvote = db.query(Upvote).filter(
        Upvote.issue_id == issue_id,
        Upvote.user_id == current_user.id
    ).first()

    if existing_upvote:
        # Remove upvote
        db.delete(existing_upvote)
        issue.upvotes_count = max(0, issue.upvotes_count - 1)
        upvoted = False
    else:
        # Cast upvote
        new_upvote = Upvote(issue_id=issue_id, user_id=current_user.id)
        db.add(new_upvote)
        issue.upvotes_count += 1
        upvoted = True

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Upvote state changed concurrently; please retry",
        )
    return {"issue_id": issue.id, "upvotes_count": issue.upvotes_count, "upvoted": upvoted}

@router.get("/{issue_id}/comments", response_model=List[CommentOut])
def get_issue_comments(
    issue_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Return chronological comments for an accessible issue, respecting staff-only visibility."""
    issue = _get_accessible_issue(db, issue_id, current_user)
    can_view_staff_notes = current_user.role in STAFF_NOTE_ROLES
    ordered_comments = sorted(
        issue.comments or [],
        key=lambda c: (c.created_at or datetime.min, c.id or 0),
    )
    results = []
    for c in ordered_comments:
        if c.is_staff_only_note and not can_view_staff_notes:
            continue
        results.append({
            "id": c.id,
            "user_id": c.user_id,
            "user_name": c.user.full_name if c.user else "User",
            "user_role": c.user.role if c.user else "STUDENT",
            "message": c.message,
            "is_staff_only_note": c.is_staff_only_note,
            "created_at": c.created_at,
        })
    return results

@router.post("/{issue_id}/comments", response_model=CommentOut, dependencies=[Depends(comment_rate_limit)])
def add_comment(
    issue_id: int,
    comment_in: CommentCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    _get_accessible_issue(db, issue_id, current_user)

    if comment_in.is_staff_only_note and current_user.role not in STAFF_NOTE_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Not authorised: only faculty or staff can create staff-only notes"
        )

    new_comment = Comment(
        issue_id=issue_id,
        user_id=current_user.id,
        message=comment_in.message.strip(),
        is_staff_only_note=comment_in.is_staff_only_note
    )
    db.add(new_comment)
    db.commit()
    db.refresh(new_comment)

    return {
        "id": new_comment.id,
        "user_id": current_user.id,
        "user_name": current_user.full_name,
        "user_role": current_user.role,
        "message": new_comment.message,
        "is_staff_only_note": new_comment.is_staff_only_note,
        "created_at": new_comment.created_at
    }

@router.post("/{issue_id}/verify", dependencies=[Depends(issue_verify_rate_limit)])
def verify_resolution(
    issue_id: int,
    verify_data: IssueVerify,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Sign-off on a RESOLVED issue.  Action: ACCEPT (rate 1-5) or REOPEN.

    Authorised callers (in priority order):
      1. The original reporter of the issue (student or teacher who filed it).
      2. Any TEACHER or HOD belonging to the same academic department as the issue
         — preserves the faculty sign-off workflow (teacher.js 'Approve & Close' button).
      3. ADMIN or SUPERVISOR — administrative override / quality control.

    All other users receive HTTP 403 regardless of role.
    """
    issue = db.query(Issue).filter(Issue.id == issue_id).first()
    if not issue:
        raise HTTPException(status_code=404, detail="Issue not found")

    # ── Authorization check ──────────────────────────────────────────────────
    is_reporter = (current_user.id == issue.reported_by_user_id)
    is_dept_faculty = (
        current_user.role in ("TEACHER", "HOD")
        and current_user.academic_department_id == issue.academic_department_id
    )
    is_admin_or_supervisor = current_user.role in ("ADMIN", "SUPERVISOR")

    if not (is_reporter or is_dept_faculty or is_admin_or_supervisor):
        raise HTTPException(
            status_code=403,
            detail="Not authorised: only the issue reporter, department faculty, or an administrator may verify this issue."
        )
    # ────────────────────────────────────────────────────────────────────────

    if issue.status != "RESOLVED":
        raise HTTPException(
            status_code=400,
            detail=f"Cannot verify issue in '{issue.status}' status; issue must be RESOLVED first."
        )

    action = verify_data.action.upper()
    if action == "ACCEPT":
        issue.status = "CLOSED"
        issue.closed_at = datetime.utcnow()
        if verify_data.star_rating:
            issue.star_rating = verify_data.star_rating
        if verify_data.feedback_comment:
            issue.feedback_comment = verify_data.feedback_comment
    elif action == "REOPEN":
        issue.status = "REOPENED"
        issue.priority = "HIGH"  # Escalated upon reopening
        if verify_data.feedback_comment:
            reopen_comment = Comment(
                issue_id=issue_id,
                user_id=current_user.id,
                message=f"[REOPENED BY USER]: {verify_data.feedback_comment}"
            )
            db.add(reopen_comment)
    else:
        raise HTTPException(status_code=400, detail="Action must be ACCEPT or REOPEN")

    db.commit()
    db.refresh(issue)
    log_security_event(
        "issue.verified",
        outcome="success",
        status_code=200,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
        issue_id=issue.id,
        action=action,
        new_status=issue.status,
    )
    return {"message": f"Issue status updated to {issue.status}", "status": issue.status}
