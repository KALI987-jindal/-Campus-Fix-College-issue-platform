"""
Automatic SLA breach evaluation service and process-local background monitor.

Periodically scans unresolved issues whose naive-UTC `sla_deadline` has passed
and sets `is_sla_breached = True` idempotently without modifying unrelated issue fields.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from typing import Callable, Optional
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..config import get_sla_poll_interval_seconds, is_sla_monitor_enabled
from ..database import SessionLocal
from ..models.issue import Issue
from .observability_service import log_security_event

logger = logging.getLogger(__name__)

# Completed/verified statuses must never be newly marked SLA-breached by background polling.
SLA_EXCLUDED_STATUSES = frozenset({"RESOLVED", "CLOSED"})


@dataclass(frozen=True)
class SlaEvaluationResult:
    """Summary of a single SLA breach evaluation pass."""

    checked_count: int = 0
    updated_count: int = 0
    failed_count: int = 0
    updated_issue_ids: list[int] = field(default_factory=list)
    failed_issue_ids: list[int] = field(default_factory=list)


def _utc_now_naive() -> datetime:
    """Return current UTC timestamp as naive datetime matching Issue.sla_deadline storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _normalize_utc_naive(dt: Optional[datetime]) -> datetime:
    if dt is None:
        return _utc_now_naive()
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _mark_single_issue_breached(db: Session, issue_id: int, eval_now: datetime) -> bool:
    """Re-check eligibility and mark one issue breached in its own transaction."""
    issue = db.query(Issue).filter(Issue.id == issue_id).first()
    if not issue:
        return False
    if issue.is_sla_breached:
        return False
    if issue.status in SLA_EXCLUDED_STATUSES:
        return False
    if issue.sla_deadline is None or issue.sla_deadline >= eval_now:
        return False

    issue.is_sla_breached = True
    db.commit()
    return True


def evaluate_overdue_sla_breaches(
    session_factory: Optional[Callable[[], Session]] = None,
    *,
    now: Optional[datetime] = None,
    issue_updater: Callable[[Session, int, datetime], bool] = _mark_single_issue_breached,
) -> SlaEvaluationResult:
    """
    Evaluate all eligible overdue issues using an independent DB session.

    Each candidate issue is committed individually so an error on one record is
    logged and isolated without preventing other overdue issues from updating.
    """
    eval_now = _normalize_utc_naive(now)
    updated_ids: list[int] = []
    failed_ids: list[int] = []
    checked_count = 0

    factory = session_factory or SessionLocal
    db = factory()
    try:
        candidate_rows = (
            db.query(Issue.id)
            .filter(
                or_(Issue.is_sla_breached == False, Issue.is_sla_breached.is_(None)),
                Issue.sla_deadline.is_not(None),
                Issue.sla_deadline < eval_now,
                ~Issue.status.in_(SLA_EXCLUDED_STATUSES),
            )
            .order_by(Issue.id.asc())
            .all()
        )
        candidate_ids = [row[0] for row in candidate_rows]
        checked_count = len(candidate_ids)

        for issue_id in candidate_ids:
            try:
                if issue_updater(db, issue_id, eval_now):
                    updated_ids.append(issue_id)
            except Exception:
                db.rollback()
                failed_ids.append(issue_id)
                logger.exception(
                    "Failed to update SLA breach state for issue id=%s", issue_id
                )
    finally:
        db.close()

    if updated_ids or failed_ids:
        log_security_event(
            "sla.breaches_evaluated",
            outcome="partial_failure" if failed_ids else "success",
            checked_count=checked_count,
            updated_count=len(updated_ids),
            failed_count=len(failed_ids),
            level=logging.WARNING if failed_ids else logging.INFO,
        )

    return SlaEvaluationResult(
        checked_count=checked_count,
        updated_count=len(updated_ids),
        failed_count=len(failed_ids),
        updated_issue_ids=updated_ids,
        failed_issue_ids=failed_ids,
    )


_sla_task: Optional[asyncio.Task] = None
_sla_stop_event: Optional[asyncio.Event] = None


def is_sla_worker_running() -> bool:
    """Return True if the process-local SLA background task is currently active."""
    return _sla_task is not None and not _sla_task.done()


async def _sla_monitor_loop(
    stop_event: asyncio.Event,
    *,
    poll_interval_seconds: float,
    session_factory: Callable[[], Session],
    evaluator: Callable[..., SlaEvaluationResult],
) -> None:
    """Run periodic non-blocking SLA breach checks until shutdown is signaled."""
    while not stop_event.is_set():
        try:
            result = await asyncio.to_thread(evaluator, session_factory)
            if result.updated_count > 0 or result.failed_count > 0:
                logger.info(
                    "SLA monitor pass complete: checked=%s updated=%s failed=%s",
                    result.checked_count,
                    result.updated_count,
                    result.failed_count,
                )
        except Exception:
            logger.exception("Unhandled error during background SLA evaluation pass")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_interval_seconds)
            break
        except asyncio.TimeoutError:
            continue


async def start_sla_worker(
    *,
    poll_interval_seconds: Optional[float] = None,
    session_factory: Optional[Callable[[], Session]] = None,
    evaluator: Callable[..., SlaEvaluationResult] = evaluate_overdue_sla_breaches,
    force: bool = False,
) -> Optional[asyncio.Task]:
    """
    Start the in-process SLA monitor task once per application process.
    Skips startup when disabled via configuration (default under pytest unless opted in).
    """
    global _sla_task, _sla_stop_event

    if not force and not is_sla_monitor_enabled():
        return None

    if _sla_task is not None and not _sla_task.done():
        return _sla_task

    interval = (
        poll_interval_seconds
        if poll_interval_seconds is not None and poll_interval_seconds > 0
        else get_sla_poll_interval_seconds()
    )
    factory = session_factory or SessionLocal
    _sla_stop_event = asyncio.Event()
    _sla_task = asyncio.create_task(
        _sla_monitor_loop(
            _sla_stop_event,
            poll_interval_seconds=interval,
            session_factory=factory,
            evaluator=evaluator,
        ),
        name="campusfix-sla-breach-worker",
    )
    return _sla_task


async def stop_sla_worker(timeout_seconds: float = 5.0) -> None:
    """Signal the process-local SLA monitor to stop and await clean task shutdown."""
    global _sla_task, _sla_stop_event

    task = _sla_task
    stop_event = _sla_stop_event
    if stop_event is not None:
        stop_event.set()

    if task is not None:
        try:
            await asyncio.wait_for(task, timeout=timeout_seconds)
        except asyncio.TimeoutError:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        except asyncio.CancelledError:
            pass
        finally:
            _sla_task = None
            _sla_stop_event = None
    else:
        _sla_task = None
        _sla_stop_event = None
