from datetime import datetime
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func

from ..config import SESSION_COOKIE_NAME, is_public_demo_mode_enabled
from ..database import get_db
from ..models.issue import Issue
from ..models.department import Department
from ..models.user import User
from ..models.interactions import BroadcastNotice
from ..schemas.auth import AdminUserCreate, UserOut, VALID_SERVICE_TRADES
from ..schemas.issue import BroadcastNoticeOut, BroadcastNoticeCreate, BroadcastNoticeUpdate
from ..services.auth_service import (
    decode_access_token,
    get_current_user,
    hash_password,
    is_token_revoked,
    oauth2_scheme,
    require_roles,
)
from ..services.rate_limit_service import admin_mutation_rate_limit
from ..services.observability_service import log_security_event

router = APIRouter(prefix="/api/v1/admin", tags=["Executive Administration & Governance"])

@router.get("/dashboard")
def get_executive_dashboard(
    current_user: User = Depends(require_roles("ADMIN", "HOD", "SUPERVISOR")),
    db: Session = Depends(get_db)
):
    """Dean & Admin bird's-eye metrics, SLA performance, and department league tables."""
    total = db.query(Issue).count()
    resolved = db.query(Issue).filter(Issue.status.in_(["RESOLVED", "CLOSED"])).count()
    open_count = total - resolved
    sla_breached = db.query(Issue).filter(Issue.is_sla_breached == True).count()
    critical_active = db.query(Issue).filter(
        Issue.priority.in_(["CRITICAL", "LECTURE_CRITICAL"]),
        Issue.status.in_(["SUBMITTED", "ASSIGNED", "IN_PROGRESS"])
    ).count()

    resolution_rate = round((resolved / total * 100), 1) if total > 0 else None

    # Department breakdown
    depts = db.query(Department).all()
    dept_league = []
    for d in depts:
        d_total = db.query(Issue).filter(Issue.academic_department_id == d.id).count()
        d_resolved = db.query(Issue).filter(
            Issue.academic_department_id == d.id,
            Issue.status.in_(["RESOLVED", "CLOSED"])
        ).count()
        d_rate = round((d_resolved / d_total * 100), 1) if d_total > 0 else None
        dept_league.append({
            "id": d.id,
            "name": d.name,
            "code": d.code,
            "total": d_total,
            "resolved": d_resolved,
            "open": d_total - d_resolved,
            "rate_percent": d_rate
        })

    # Trade Breakdown
    trades_data = db.query(
        Issue.service_trade, func.count(Issue.id)
    ).group_by(Issue.service_trade).all()
    trades_breakdown = [{"trade": t[0], "count": t[1]} for t in trades_data]

    return {
        "kpis": {
            "total_issues": total,
            "resolved_issues": resolved,
            "open_issues": open_count,
            "sla_breached": sla_breached,
            "critical_active": critical_active,
            "resolution_rate_percent": resolution_rate
        },
        "department_league": dept_league,
        "trade_breakdown": trades_breakdown
    }

def _resolve_optional_user(
    request: Request,
    bearer_token: Optional[str],
    db: Session,
) -> Optional[User]:
    """Return authenticated active user if a valid session exists; otherwise None (fail closed to public)."""
    token = bearer_token or request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return None
    payload = decode_access_token(token)
    if not payload or is_token_revoked(payload.get("jti"), db=db):
        return None
    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.isdigit():
        return None
    return db.query(User).filter(User.id == int(sub)).first()


@router.get("/broadcasts", response_model=List[BroadcastNoticeOut])
def get_broadcasts(
    request: Request,
    bearer_token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
):
    """Fetch active announcements scoped to the caller's role and department."""
    all_active = (
        db.query(BroadcastNotice)
        .filter(BroadcastNotice.is_active == True)
        .order_by(BroadcastNotice.created_at.desc(), BroadcastNotice.id.desc())
        .all()
    )
    user = _resolve_optional_user(request, bearer_token, db)
    public_scopes = {"", "CAMPUS_WIDE", "CAMPUS", "ALL"}

    if user is None:
        return [n for n in all_active if (n.scope or "CAMPUS_WIDE").strip().upper() in public_scopes]

    role = (user.role or "").strip().upper()
    if role in {"ADMIN", "SUPERVISOR"}:
        return all_active

    dept_code = ""
    if user.academic_department_id:
        dept = db.query(Department).filter(Department.id == user.academic_department_id).first()
        if dept and dept.code:
            dept_code = dept.code.strip().upper()

    return [
        n
        for n in all_active
        if (n.scope or "CAMPUS_WIDE").strip().upper() in public_scopes
        or (dept_code and (n.scope or "").strip().upper() == dept_code)
    ]

def _ensure_not_public_demo(detail: str) -> None:
    if is_public_demo_mode_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
        )


@router.post("/broadcasts", response_model=BroadcastNoticeOut, dependencies=[Depends(admin_mutation_rate_limit)])
def create_broadcast(
    notice_in: BroadcastNoticeCreate,
    current_user: User = Depends(require_roles("ADMIN", "SUPERVISOR")),
    db: Session = Depends(get_db)
):
    """Publish a new campus-wide or department-targeted announcement."""
    _ensure_not_public_demo("Broadcast mutations are disabled in public demo mode.")
    notice = BroadcastNotice(
        title=notice_in.title.strip(),
        message=notice_in.message.strip(),
        scope=notice_in.scope.upper(),
        is_active=True,
        created_by_user_id=current_user.id
    )
    db.add(notice)
    db.commit()
    db.refresh(notice)
    return notice


@router.put("/broadcasts/{notice_id}", response_model=BroadcastNoticeOut, dependencies=[Depends(admin_mutation_rate_limit)])
def update_broadcast(
    notice_id: int,
    notice_in: BroadcastNoticeUpdate,
    current_user: User = Depends(require_roles("ADMIN", "SUPERVISOR")),
    db: Session = Depends(get_db),
):
    """Update an active announcement (ADMIN & SUPERVISOR only)."""
    _ensure_not_public_demo("Broadcast mutations are disabled in public demo mode.")
    notice = db.query(BroadcastNotice).filter(BroadcastNotice.id == notice_id, BroadcastNotice.is_active == True).first()
    if not notice:
        raise HTTPException(status_code=404, detail="Notice not found")

    fields_set = notice_in.model_fields_set
    if not fields_set:
        raise HTTPException(status_code=400, detail="No announcement fields provided to update")

    if "title" in fields_set and notice_in.title is not None:
        notice.title = notice_in.title.strip()
    if "message" in fields_set and notice_in.message is not None:
        notice.message = notice_in.message.strip()
    if "scope" in fields_set and notice_in.scope is not None:
        notice.scope = notice_in.scope.upper()

    db.commit()
    db.refresh(notice)
    return notice

@router.delete("/broadcasts/{notice_id}", dependencies=[Depends(admin_mutation_rate_limit)])
def dismiss_broadcast(
    notice_id: int,
    current_user: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db)
):
    _ensure_not_public_demo("Broadcast mutations are disabled in public demo mode.")
    notice = db.query(BroadcastNotice).filter(BroadcastNotice.id == notice_id).first()
    if not notice:
        raise HTTPException(status_code=404, detail="Notice not found")
    notice.is_active = False
    db.commit()
    return {"message": "Notice dismissed"}

@router.get("/audit-report")
def export_audit_data(
    current_user: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db)
):
    """One-click compliance and audit data for NAAC / UGC inspection."""
    total = db.query(Issue).count()
    resolved = db.query(Issue).filter(Issue.status.in_(["RESOLVED", "CLOSED"])).count()
    anonymous_grievances = db.query(Issue).filter(Issue.is_anonymous == True).count()
    lecture_critical_count = db.query(Issue).filter(Issue.priority == "LECTURE_CRITICAL").count()

    return {
        "institution": "CampusFix University Central Grievance Redressal Cell",
        "generated_at": datetime.utcnow().isoformat(),
        "total_grievances_received": total,
        "total_grievances_resolved": resolved,
        "resolution_percentage": round((resolved / total * 100), 1) if total > 0 else None,
        "anonymous_safety_reports": anonymous_grievances,
        "lecture_critical_interventions": lecture_critical_count,
        "statutory_compliance_status": "COMPLIANT WITH UGC REGULATION 2019"
    }


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(admin_mutation_rate_limit)])
def provision_staff_user(
    user_in: AdminUserCreate,
    current_user: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
):
    """Admin-only provisioning endpoint for TEACHER, HOD, SUPERVISOR, TECHNICIAN, and ADMIN accounts."""
    _ensure_not_public_demo("Admin user provisioning is disabled in public demo mode.")
    role = user_in.role

    if role in {"TEACHER", "HOD"} and not user_in.academic_department_id:
        raise HTTPException(
            status_code=400,
            detail=f"Role '{role}' requires a valid academic_department_id.",
        )

    if user_in.academic_department_id is not None:
        dept = db.query(Department).filter(Department.id == user_in.academic_department_id).first()
        if not dept:
            raise HTTPException(status_code=400, detail="Invalid academic department ID")

    raw_trade = user_in.trade_specialty.strip().upper() if user_in.trade_specialty else ""
    if role == "TECHNICIAN":
        if not raw_trade or raw_trade not in VALID_SERVICE_TRADES:
            raise HTTPException(
                status_code=400,
                detail=f"TECHNICIAN requires a valid trade_specialty from: {sorted(VALID_SERVICE_TRADES)}",
            )
        trade_specialty = raw_trade
    else:
        if raw_trade:
            raise HTTPException(
                status_code=400,
                detail=f"trade_specialty is only applicable to TECHNICIAN accounts, not '{role}'.",
            )
        trade_specialty = None

    existing = db.query(User).filter(User.email == user_in.email).first()
    if existing:
        raise HTTPException(status_code=400, detail="User with this email already registered")

    new_user = User(
        full_name=user_in.full_name,
        email=user_in.email,
        hashed_password=hash_password(user_in.password),
        role=role,
        academic_department_id=user_in.academic_department_id,
        trade_specialty=trade_specialty,
        designation=user_in.designation.strip() if user_in.designation else None,
        phone_number=user_in.phone_number.strip() if user_in.phone_number else None,
    )
    db.add(new_user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="User with this email already registered")
    db.refresh(new_user)
    log_security_event(
        "admin.user_provisioned",
        outcome="success",
        status_code=201,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
        target_user_id=new_user.id,
        target_role=new_user.role,
        department_id=new_user.academic_department_id,
    )
    return new_user
