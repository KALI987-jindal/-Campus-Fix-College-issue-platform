import re
from datetime import datetime
from typing import Dict, List, Optional, Set, Tuple

from sqlalchemy import desc
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models.department import Department
from ..models.interactions import BroadcastNotice, Comment, Notification
from ..models.issue import Issue
from ..models.user import User
from .scoping_service import apply_scoping_filter

STAFF_NOTE_ROLES = {"TEACHER", "HOD", "TECHNICIAN", "SUPERVISOR", "ADMIN"}
VALID_ROLES = {"STUDENT", "TEACHER", "HOD", "SUPERVISOR", "TECHNICIAN", "ADMIN"}
NOTIFICATION_ID_RE = re.compile(r"^[a-z0-9][a-z0-9:_-]{0,119}$")


def reset_read_state_for_tests() -> None:
    """Deprecated no-op retained for backward compatibility; read state is now stored in SQLite/DB."""
    return None


def _truncate_text(value: Optional[str], max_len: int = 150) -> str:
    text = " ".join((value or "").split())
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def _is_broadcast_relevant(notice: BroadcastNotice, user: User, user_dept_code: str) -> bool:
    role = (user.role or "").strip().upper()
    scope = (notice.scope or "CAMPUS_WIDE").strip().upper()
    if role in {"ADMIN", "SUPERVISOR"}:
        return True
    if scope in {"", "CAMPUS_WIDE", "CAMPUS", "ALL"}:
        return True
    return bool(user_dept_code and scope == user_dept_code)


def _issue_matches_role_relevance(issue: Issue, user: User) -> Tuple[bool, str]:
    """
    Determine whether an already-scoped issue produces lifecycle notifications for the user.
    Caller MUST pass issues obtained via apply_scoping_filter().
    """
    role = (user.role or "").strip().upper()
    uid = user.id
    dept_id = user.academic_department_id

    if role == "STUDENT":
        if issue.reported_by_user_id == uid:
            return True, "own_issue"
        return False, ""

    if role == "TEACHER":
        if issue.reported_by_user_id == uid:
            return True, "own_issue"
        if dept_id is not None and issue.academic_department_id == dept_id:
            return True, "department_issue"
        if issue.priority == "LECTURE_CRITICAL":
            return True, "lecture_disruption"
        return False, ""

    if role == "HOD":
        if issue.priority in {"LECTURE_CRITICAL", "CRITICAL"}:
            return True, "escalation"
        if issue.is_sla_breached or issue.status == "REOPENED":
            return True, "escalation"
        if dept_id is not None and issue.academic_department_id == dept_id:
            return True, "department_issue"
        if issue.scope == "CAMPUS_WIDE" and issue.status in {"SUBMITTED", "RESOLVED"}:
            return True, "campus_update"
        return False, ""

    if role == "SUPERVISOR":
        return True, "operations"

    if role == "TECHNICIAN":
        if issue.assigned_technician_id == uid:
            return True, "assigned_task"
        trade = (user.trade_specialty or "").strip().upper()
        if trade and issue.service_trade == trade and issue.status == "SUBMITTED" and not issue.assigned_technician_id:
            return True, "trade_queue"
        return False, ""

    if role == "ADMIN":
        return True, "admin_alert"

    return False, ""


def _build_candidate(
    notif_key: str,
    category: str,
    title: str,
    message: str,
    created_at: Optional[datetime],
    issue_id: Optional[int] = None,
    issue_status: Optional[str] = None,
    issue_priority: Optional[str] = None,
    severity: str = "info",
    actor_name: Optional[str] = None,
    actor_role: Optional[str] = None,
) -> dict:
    ts = created_at or datetime.utcnow()
    return {
        "id": notif_key,
        "category": category,
        "title": _truncate_text(title, 160),
        "message": _truncate_text(message, 150),
        "severity": severity,
        "issue_id": issue_id,
        "issue_status": issue_status,
        "issue_priority": issue_priority,
        "actor_name": actor_name[:120] if actor_name else None,
        "actor_role": actor_role[:30] if actor_role else None,
        "created_at": ts,
    }


def _collect_scoped_candidates(db: Session, current_user: User) -> List[dict]:
    """
    Derive strictly role-scoped, deduplicated notification candidates from existing
    issues, comments, and broadcast_notices tables.
    """
    role = (current_user.role or "").strip().upper()
    if role not in VALID_ROLES:
        return []

    can_view_staff_notes = role in STAFF_NOTE_ROLES
    candidates: List[dict] = []
    seen_keys: Set[str] = set()
    proof_notified_issues: Set[int] = set()

    def _add(item: dict) -> None:
        key = item["id"]
        if key in seen_keys:
            return
        seen_keys.add(key)
        candidates.append(item)

    user_dept_code = ""
    if current_user.academic_department_id:
        dept = db.query(Department).filter(Department.id == current_user.academic_department_id).first()
        if dept and dept.code:
            user_dept_code = dept.code.strip().upper()

    # 1. Scoped issues (apply_scoping_filter is the hard security boundary)
    scoped_query = apply_scoping_filter(db.query(Issue), current_user, scope_view="ALL")
    if role == "STUDENT":
        scoped_query = scoped_query.filter(
            Issue.scope != "FACULTY_ROOM",
            Issue.is_faculty_private == False,
        )
    issues = scoped_query.order_by(desc(Issue.created_at)).limit(120).all()

    issue_map: Dict[int, Issue] = {}
    for issue in issues:
        relevant, context = _issue_matches_role_relevance(issue, current_user)
        if not relevant:
            continue
        issue_map[issue.id] = issue
        issue_ref = f"#{issue.id} {issue.title}"
        created_ts = issue.created_at or datetime.utcnow()

        # New complaint / lecture disruption / escalation alert
        if role == "SUPERVISOR" and issue.status == "SUBMITTED":
            _add(
                _build_candidate(
                    f"issue-submitted:{issue.id}",
                    "new_issue",
                    "New complaint awaiting dispatch",
                    f"{issue_ref} • {issue.location_room_or_block} ({issue.service_trade})",
                    created_ts,
                    issue_id=issue.id,
                    issue_status=issue.status,
                    issue_priority=issue.priority,
                    severity="critical" if issue.priority in {"LECTURE_CRITICAL", "CRITICAL"} else "info",
                )
            )
        elif role == "TECHNICIAN" and context == "trade_queue":
            _add(
                _build_candidate(
                    f"issue-queue:{issue.id}",
                    "new_issue",
                    "Unassigned task in your trade",
                    f"{issue_ref} • {issue.location_room_or_block}",
                    created_ts,
                    issue_id=issue.id,
                    issue_status=issue.status,
                    issue_priority=issue.priority,
                    severity="warning" if issue.priority in {"LECTURE_CRITICAL", "CRITICAL", "HIGH"} else "info",
                )
            )
        elif role in {"TEACHER", "HOD", "ADMIN"} and issue.reported_by_user_id != current_user.id:
            if issue.priority == "LECTURE_CRITICAL" and issue.status != "CLOSED":
                _add(
                    _build_candidate(
                        f"issue-critical:{issue.id}",
                        "escalation",
                        "Lecture-critical disruption (15m SLA)",
                        f"{issue_ref} • {issue.location_room_or_block}",
                        created_ts,
                        issue_id=issue.id,
                        issue_status=issue.status,
                        issue_priority=issue.priority,
                        severity="critical",
                    )
                )
            elif role in {"HOD", "ADMIN"} and (issue.priority == "CRITICAL" or issue.status == "SUBMITTED"):
                _add(
                    _build_candidate(
                        f"issue-submitted:{issue.id}",
                        "new_issue",
                        "New department issue" if role == "HOD" else "New institutional issue",
                        f"{issue_ref} • {issue.location_room_or_block}",
                        created_ts,
                        issue_id=issue.id,
                        issue_status=issue.status,
                        issue_priority=issue.priority,
                        severity="warning" if issue.priority == "CRITICAL" else "info",
                    )
                )
        elif role == "STUDENT" and issue.reported_by_user_id == current_user.id and issue.status == "SUBMITTED":
            _add(
                _build_candidate(
                    f"issue-submitted:{issue.id}",
                    "new_issue",
                    "Complaint submitted",
                    f"{issue_ref} received and queued for review.",
                    created_ts,
                    issue_id=issue.id,
                    issue_status=issue.status,
                    issue_priority=issue.priority,
                    severity="info",
                )
            )

        # Assignment notification (derived from Issue fields — never reads staff-only comment text!)
        if issue.assigned_technician_id and issue.status in {"ASSIGNED", "IN_PROGRESS", "RESOLVED", "CLOSED", "REOPENED"}:
            if role == "TECHNICIAN" and issue.assigned_technician_id == current_user.id:
                tech_title = "New work assignment" if issue.status == "ASSIGNED" else "Assigned task update"
                _add(
                    _build_candidate(
                        f"issue-assigned:{issue.id}:{issue.assigned_technician_id}",
                        "assignment",
                        tech_title,
                        f"{issue_ref} • {issue.location_room_or_block} ({issue.status})",
                        created_ts,
                        issue_id=issue.id,
                        issue_status=issue.status,
                        issue_priority=issue.priority,
                        severity="warning" if issue.priority == "LECTURE_CRITICAL" else "info",
                    )
                )
            elif role in {"STUDENT", "TEACHER", "HOD"} and (issue.reported_by_user_id == current_user.id or role == "HOD"):
                tech_name = issue.assigned_technician.full_name if issue.assigned_technician else "a technician"
                _add(
                    _build_candidate(
                        f"issue-assigned:{issue.id}:{issue.assigned_technician_id}",
                        "assignment",
                        "Technician assigned",
                        f"{issue_ref} was assigned to {tech_name}.",
                        created_ts,
                        issue_id=issue.id,
                        issue_status=issue.status,
                        issue_priority=issue.priority,
                        severity="info",
                    )
                )

        # SLA breach alerts
        if issue.is_sla_breached and issue.status not in {"RESOLVED", "CLOSED"}:
            if role in {"HOD", "SUPERVISOR", "ADMIN"} or (
                role == "TECHNICIAN" and issue.assigned_technician_id == current_user.id
            ):
                _add(
                    _build_candidate(
                        f"issue-sla:{issue.id}",
                        "sla_breach",
                        "SLA window breached",
                        f"{issue_ref} is overdue ({issue.status}). Immediate follow-up needed.",
                        issue.sla_deadline or created_ts,
                        issue_id=issue.id,
                        issue_status=issue.status,
                        issue_priority=issue.priority,
                        severity="critical",
                    )
                )

        # Resolved / proof uploaded / verification reminder (single canonical notification per issue)
        if issue.status == "RESOLVED":
            resolved_ts = issue.resolved_at or created_ts
            has_proof = bool(issue.resolution_proof_url)
            if has_proof:
                proof_notified_issues.add(issue.id)

            can_verify = (
                issue.reported_by_user_id == current_user.id
                or (
                    role in {"TEACHER", "HOD"}
                    and current_user.academic_department_id is not None
                    and current_user.academic_department_id == issue.academic_department_id
                )
                or role in {"ADMIN", "SUPERVISOR"}
            )
            if can_verify and role in {"STUDENT", "TEACHER", "HOD"}:
                detail = (
                    f"{issue_ref} • Resolution proof uploaded. Please verify and close or reopen."
                    if has_proof
                    else f"{issue_ref} has been marked resolved. Please verify and close or reopen."
                )
                _add(
                    _build_candidate(
                        f"issue-verify:{issue.id}",
                        "verification",
                        "Verification requested",
                        detail,
                        resolved_ts,
                        issue_id=issue.id,
                        issue_status=issue.status,
                        issue_priority=issue.priority,
                        severity="success",
                    )
                )
            else:
                _add(
                    _build_candidate(
                        f"issue-resolved:{issue.id}",
                        "proof" if has_proof else "resolved",
                        "Proof uploaded & resolved" if has_proof else "Issue resolved",
                        f"{issue_ref} • {issue.resolution_note or 'Awaiting verification.'}",
                        resolved_ts,
                        issue_id=issue.id,
                        issue_status=issue.status,
                        issue_priority=issue.priority,
                        severity="success",
                    )
                )

        # Closed & verified
        if issue.status == "CLOSED":
            closed_ts = issue.closed_at or issue.resolved_at or created_ts
            rating_suffix = f" (Rated {issue.star_rating}/5)" if issue.star_rating else ""
            if issue.resolution_proof_url:
                proof_notified_issues.add(issue.id)
            _add(
                _build_candidate(
                    f"issue-closed:{issue.id}",
                    "closed",
                    "Issue verified & closed",
                    f"{issue_ref}{rating_suffix}",
                    closed_ts,
                    issue_id=issue.id,
                    issue_status=issue.status,
                    issue_priority=issue.priority,
                    severity="success",
                )
            )

        # Reopened
        if issue.status == "REOPENED":
            _add(
                _build_candidate(
                    f"issue-reopened:{issue.id}",
                    "reopened",
                    "Issue reopened",
                    f"{issue_ref} requires follow-up work.",
                    issue.resolved_at or created_ts,
                    issue_id=issue.id,
                    issue_status=issue.status,
                    issue_priority=issue.priority,
                    severity="warning",
                )
            )

    # 2. Recent comments & activity logs on relevant scoped issues
    if issue_map:
        comment_query = db.query(Comment).filter(
            Comment.issue_id.in_(list(issue_map.keys())),
            Comment.user_id != current_user.id,
        )
        if not can_view_staff_notes:
            comment_query = comment_query.filter(Comment.is_staff_only_note == False)
        recent_comments = comment_query.order_by(desc(Comment.created_at), desc(Comment.id)).limit(80).all()

        for c in recent_comments:
            issue = issue_map.get(c.issue_id)
            if not issue:
                continue
            author_name = c.user.full_name if c.user else "User"
            author_role = c.user.role if c.user else "STUDENT"
            msg = c.message or ""
            upper_msg = msg.upper()

            # Deduplicate proof-upload auto-log comments against canonical issue proof/resolved/closed notification
            if upper_msg.startswith("[REPAIRED & RESOLVED]"):
                if issue.id in proof_notified_issues:
                    continue
                proof_notified_issues.add(issue.id)
                category, title, severity = "proof", "Resolution proof uploaded", "success"
                clean_msg = re.sub(r"\s*\(/uploads/[^)]+\)", "", msg).strip()
                notif_key = f"issue-proof:{issue.id}"
                display_msg = f"#{issue.id} {issue.title} • {clean_msg}"
            elif upper_msg.startswith("[REOPENED"):
                category, title, severity = "reopened", "Issue reopened by user", "warning"
                notif_key = f"comment:{c.id}"
                display_msg = f"#{issue.id} {issue.title}: {msg}"
            elif upper_msg.startswith("[IN_PROGRESS]"):
                category, title, severity = "status", "Work started on issue", "info"
                notif_key = f"comment:{c.id}"
                display_msg = f"#{issue.id} {issue.title}: {msg}"
            elif upper_msg.startswith("[ASSIGNMENT]"):
                category, title, severity = "assignment", "Assignment update", "info"
                notif_key = f"comment:{c.id}"
                display_msg = f"#{issue.id} {issue.title}: {msg}"
            elif upper_msg.startswith("[RESOLVED]"):
                category, title, severity = "resolved", "Issue status set to RESOLVED", "success"
                notif_key = f"comment:{c.id}"
                display_msg = f"#{issue.id} {issue.title}: {msg}"
            else:
                category, title, severity = "comment", f"New comment from {author_name}", "info"
                notif_key = f"comment:{c.id}"
                display_msg = f"#{issue.id} {issue.title}: {msg}"

            _add(
                _build_candidate(
                    notif_key,
                    category,
                    title,
                    display_msg,
                    c.created_at,
                    issue_id=issue.id,
                    issue_status=issue.status,
                    issue_priority=issue.priority,
                    severity=severity,
                    actor_name=author_name,
                    actor_role=author_role,
                )
            )

    # 3. Active broadcasts / announcements
    notices = (
        db.query(BroadcastNotice)
        .filter(BroadcastNotice.is_active == True)
        .order_by(desc(BroadcastNotice.created_at), desc(BroadcastNotice.id))
        .limit(10)
        .all()
    )
    for notice in notices:
        if not _is_broadcast_relevant(notice, current_user, user_dept_code):
            continue
        _add(
            _build_candidate(
                f"broadcast:{notice.id}",
                "broadcast",
                notice.title,
                notice.message,
                notice.created_at,
                issue_id=None,
                severity="info",
            )
        )

    candidates.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
    return candidates


def sync_user_notifications(db: Session, current_user: User) -> List[dict]:
    """
    Idempotently persist strictly role-scoped notifications into the `notifications` table
    and return the live authorized list hydrated with durable read/unread state.

    Existing records are never duplicated (enforced by uq_notification_recipient_key + savepoint)
    and existing read receipts (`is_read=True`, `read_at`) are never overwritten.
    """
    candidates = _collect_scoped_candidates(db, current_user)
    if not candidates:
        return []

    candidate_keys = [item["id"] for item in candidates]
    existing_rows = (
        db.query(Notification)
        .filter(
            Notification.recipient_user_id == current_user.id,
            Notification.notification_key.in_(candidate_keys),
        )
        .all()
    )
    existing_by_key: Dict[str, Notification] = {row.notification_key: row for row in existing_rows}

    inserted_any = False
    for item in candidates:
        key = item["id"]
        if key in existing_by_key:
            continue
        row = Notification(
            notification_key=key,
            recipient_user_id=current_user.id,
            category=item["category"],
            title=item["title"],
            message=item["message"],
            severity=item["severity"],
            issue_id=item["issue_id"],
            actor_name=item["actor_name"],
            actor_role=item["actor_role"],
            is_read=False,
            read_at=None,
            created_at=item["created_at"],
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
            existing_by_key[key] = row
            inserted_any = True
        except IntegrityError:
            # Concurrent request already inserted (recipient_user_id, notification_key)
            refetched = (
                db.query(Notification)
                .filter(
                    Notification.recipient_user_id == current_user.id,
                    Notification.notification_key == key,
                )
                .first()
            )
            if refetched is not None:
                existing_by_key[key] = refetched

    if inserted_any:
        db.commit()

    hydrated: List[dict] = []
    for item in candidates:
        row = existing_by_key.get(item["id"])
        hydrated.append(
            {
                "id": item["id"],
                "category": row.category if row else item["category"],
                "title": item["title"],
                "message": item["message"],
                "severity": item["severity"],
                "issue_id": item["issue_id"],
                "issue_status": item["issue_status"],
                "issue_priority": item["issue_priority"],
                "actor_name": item["actor_name"],
                "actor_role": item["actor_role"],
                "created_at": row.created_at if row else item["created_at"],
                "is_read": bool(row.is_read) if row else False,
            }
        )

    hydrated.sort(key=lambda entry: (entry["created_at"], entry["id"]), reverse=True)
    return hydrated


def get_notifications_payload(db: Session, current_user: User, limit: int = 25) -> dict:
    all_items = sync_user_notifications(db, current_user)
    unread_count = sum(1 for item in all_items if not item["is_read"])
    limited = all_items[:limit]
    return {
        "notifications": limited,
        "unread_count": unread_count,
        "total_count": len(all_items),
        "persistence_mode": "database",
    }


def mark_notification_read(db: Session, current_user: User, notification_id: str) -> dict:
    clean_id = (notification_id or "").strip()
    if not NOTIFICATION_ID_RE.match(clean_id):
        raise ValueError("Invalid notification identifier")

    all_items = sync_user_notifications(db, current_user)
    allowed_ids = {item["id"] for item in all_items}
    if clean_id not in allowed_ids:
        raise LookupError("Notification not found")

    row = (
        db.query(Notification)
        .filter(
            Notification.recipient_user_id == current_user.id,
            Notification.notification_key == clean_id,
        )
        .first()
    )
    if row is None:
        raise LookupError("Notification not found")

    if not row.is_read:
        row.is_read = True
        row.read_at = datetime.utcnow()
        db.commit()

    unread_after = sum(1 for item in all_items if not item["is_read"] and item["id"] != clean_id)
    return {
        "notification_id": clean_id,
        "is_read": True,
        "unread_count": unread_after,
    }


def mark_all_notifications_read(db: Session, current_user: User) -> dict:
    all_items = sync_user_notifications(db, current_user)
    unread_keys = [item["id"] for item in all_items if not item["is_read"]]
    marked_count = 0
    if unread_keys:
        now = datetime.utcnow()
        marked_count = (
            db.query(Notification)
            .filter(
                Notification.recipient_user_id == current_user.id,
                Notification.notification_key.in_(unread_keys),
                Notification.is_read == False,
            )
            .update({"is_read": True, "read_at": now}, synchronize_session=False)
        )
        db.commit()

    return {
        "marked_count": marked_count,
        "unread_count": 0,
    }
