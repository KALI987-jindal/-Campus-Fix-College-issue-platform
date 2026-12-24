from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List
from ..database import get_db
from ..models.department import Department
from ..models.issue import Issue
from ..models.user import User
from ..schemas.department import DepartmentOut
from ..services.auth_service import get_current_user
from ..services.scoping_service import apply_scoping_filter

router = APIRouter(prefix="/api/v1/departments", tags=["Departments"])

@router.get("", response_model=List[DepartmentOut])
def list_departments(db: Session = Depends(get_db)):
    """List all registered academic departments and central campus facilities."""
    return db.query(Department).all()

@router.get("/{department_id}", response_model=DepartmentOut)
def get_department(department_id: int, db: Session = Depends(get_db)):
    dept = db.query(Department).filter(Department.id == department_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="Department not found")
    return dept

@router.get("/{department_id}/stats")
def get_department_stats(
    department_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Returns scoped department-level metrics for authenticated, authorized department members or admin/supervisor."""
    dept = db.query(Department).filter(Department.id == department_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="Department not found")

    if current_user.role not in {"ADMIN", "SUPERVISOR"}:
        if (
            current_user.academic_department_id is None
            or current_user.academic_department_id != department_id
        ):
            raise HTTPException(
                status_code=403,
                detail="Not authorised: department statistics are restricted to your own department.",
            )

    dept_query = db.query(Issue).filter(Issue.academic_department_id == department_id)
    scoped_query = apply_scoping_filter(dept_query, current_user, scope_view="ALL")

    total = scoped_query.count()
    resolved = scoped_query.filter(Issue.status.in_(["RESOLVED", "CLOSED"])).count()
    open_issues = total - resolved
    sla_breached = scoped_query.filter(Issue.is_sla_breached == True).count()

    resolution_rate = round((resolved / total * 100), 1) if total > 0 else None

    return {
        "department_id": dept.id,
        "name": dept.name,
        "code": dept.code,
        "total_issues": total,
        "open_issues": open_issues,
        "resolved_issues": resolved,
        "sla_breached_count": sla_breached,
        "resolution_rate_percent": resolution_rate
    }
