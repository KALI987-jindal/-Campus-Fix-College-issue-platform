from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..models.user import User
from ..services.auth_service import get_current_user
from ..services.notification_service import (
    get_notifications_payload,
    mark_all_notifications_read,
    mark_notification_read,
)
from ..services.rate_limit_service import notification_rate_limit

router = APIRouter(prefix="/api/v1/notifications", tags=["Notifications"])


class NotificationOut(BaseModel):
    id: str
    category: str
    title: str
    message: str
    severity: str
    issue_id: Optional[int] = None
    issue_status: Optional[str] = None
    issue_priority: Optional[str] = None
    actor_name: Optional[str] = None
    actor_role: Optional[str] = None
    created_at: datetime
    is_read: bool


class NotificationListOut(BaseModel):
    notifications: List[NotificationOut]
    unread_count: int
    total_count: int
    persistence_mode: str


@router.get("", response_model=NotificationListOut)
def list_notifications(
    limit: int = Query(25, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Fetch real, role-scoped notifications derived from accessible issues, comments, and broadcasts."""
    return get_notifications_payload(db, current_user, limit=limit)


@router.post("/{notification_id}/read", dependencies=[Depends(notification_rate_limit)])
def read_single_notification(
    notification_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mark one accessible notification as read for the authenticated user."""
    try:
        return mark_notification_read(db, current_user, notification_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/read-all", dependencies=[Depends(notification_rate_limit)])
def read_all_notifications(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mark all currently accessible notifications as read for the authenticated user."""
    return mark_all_notifications_read(db, current_user)
