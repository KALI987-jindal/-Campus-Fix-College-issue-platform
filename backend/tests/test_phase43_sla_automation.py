"""
Phase 43 Regression & Automation Tests:
Background SLA Breach Evaluation, Lifecycle Management, Fault Isolation,
Session Cleanup, and API/Dashboard Response Compatibility.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import time
import pytest
from fastapi.testclient import TestClient

from app import config as app_config
from app.models.issue import Issue
from app.services import sla_service
from app.services.sla_service import (
    _mark_single_issue_breached,
    evaluate_overdue_sla_breaches,
    is_sla_worker_running,
    start_sla_worker,
    stop_sla_worker,
)
from tests.conftest import TestSession, _auth_header


def _now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _create_issue(
    db,
    *,
    dept_id: int,
    reporter_id: int,
    title: str,
    status: str = "SUBMITTED",
    priority: str = "MEDIUM",
    trade: str = "IT",
    tech_id: int | None = None,
    sla_deadline: datetime | None = None,
    is_sla_breached: bool = False,
) -> Issue:
    issue = Issue(
        title=title,
        description=f"Details for {title}",
        scope="DEPARTMENT_ONLY",
        academic_department_id=dept_id,
        service_trade=trade,
        priority=priority,
        status=status,
        reported_by_user_id=reporter_id,
        assigned_technician_id=tech_id,
        location_room_or_block="Block A, Lab 101",
        sla_deadline=sla_deadline,
        is_sla_breached=is_sla_breached,
        upvotes_count=3,
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


def test_overdue_eligible_issue_marked_breached_without_mutating_other_fields(
    db, department, student_a
):
    """Overdue unresolved issues transition to is_sla_breached=True cleanly."""
    now = _now_naive_utc()
    original_deadline = now - timedelta(minutes=20)
    overdue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Overdue Projector",
        status="SUBMITTED",
        priority="LECTURE_CRITICAL",
        sla_deadline=original_deadline,
    )

    result = evaluate_overdue_sla_breaches(TestSession, now=now)
    assert result.checked_count == 1
    assert result.updated_count == 1
    assert result.failed_count == 0
    assert result.updated_issue_ids == [overdue.id]

    db.expire_all()
    refreshed = db.query(Issue).filter(Issue.id == overdue.id).first()
    assert refreshed.is_sla_breached is True
    assert refreshed.status == "SUBMITTED"
    assert refreshed.priority == "LECTURE_CRITICAL"
    assert refreshed.sla_deadline == original_deadline
    assert refreshed.resolved_at is None
    assert refreshed.closed_at is None
    assert refreshed.upvotes_count == 3


def test_non_overdue_and_null_deadline_issues_remain_unchanged(db, department, student_a):
    """Issues whose SLA deadline is in the future or None stay unbreached."""
    now = _now_naive_utc()
    future_issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Future SLA",
        sla_deadline=now + timedelta(hours=4),
    )
    boundary_issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Exact Boundary SLA",
        sla_deadline=now,
    )
    no_deadline_issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Missing SLA Deadline",
        sla_deadline=None,
    )

    result = evaluate_overdue_sla_breaches(TestSession, now=now)
    assert result.checked_count == 0
    assert result.updated_count == 0

    db.expire_all()
    for iss in (future_issue, boundary_issue, no_deadline_issue):
        assert db.query(Issue).filter(Issue.id == iss.id).first().is_sla_breached is False


@pytest.mark.parametrize("excluded_status", ["RESOLVED", "CLOSED"])
def test_resolved_and_closed_issues_are_never_marked_breached(
    db, department, student_a, excluded_status
):
    """Terminal statuses RESOLVED and CLOSED are excluded even when sla_deadline is past."""
    now = _now_naive_utc()
    terminal_issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title=f"Terminal {excluded_status}",
        status=excluded_status,
        sla_deadline=now - timedelta(hours=5),
    )

    result = evaluate_overdue_sla_breaches(TestSession, now=now)
    assert result.checked_count == 0
    assert result.updated_count == 0

    db.expire_all()
    assert db.query(Issue).filter(Issue.id == terminal_issue.id).first().is_sla_breached is False


def test_multiple_eligible_statuses_idempotency_and_api_compatibility(
    client, db, department, student_a, teacher_same_dept, technician_user, admin_user
):
    """
    Multiple overdue issues across SUBMITTED/ASSIGNED/IN_PROGRESS/REOPENED are processed
    idempotently, and Student/Teacher/Technician/Admin endpoints reflect is_sla_breached=True.
    """
    now = _now_naive_utc()
    overdue_submitted = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Submitted Overdue",
        status="SUBMITTED",
        trade="PLUMBING",
        sla_deadline=now - timedelta(minutes=10),
    )
    overdue_assigned = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=teacher_same_dept.id,
        title="Assigned Overdue",
        status="ASSIGNED",
        trade="PLUMBING",
        tech_id=technician_user.id,
        sla_deadline=now - timedelta(hours=1),
    )
    overdue_in_progress = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="In Progress Overdue",
        status="IN_PROGRESS",
        trade="PLUMBING",
        tech_id=technician_user.id,
        sla_deadline=now - timedelta(hours=2),
    )
    overdue_reopened = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Reopened Overdue",
        status="REOPENED",
        trade="IT",
        sla_deadline=now - timedelta(minutes=30),
    )

    first_pass = evaluate_overdue_sla_breaches(TestSession, now=now)
    assert first_pass.checked_count == 4
    assert first_pass.updated_count == 4
    assert first_pass.failed_count == 0
    assert set(first_pass.updated_issue_ids) == {
        overdue_submitted.id,
        overdue_assigned.id,
        overdue_in_progress.id,
        overdue_reopened.id,
    }

    # Repeated run must be completely idempotent
    second_pass = evaluate_overdue_sla_breaches(TestSession, now=now + timedelta(minutes=5))
    assert second_pass.checked_count == 0
    assert second_pass.updated_count == 0
    assert second_pass.failed_count == 0

    # Expire the shared test fixture identity map so API calls read the newly committed state
    db.expire_all()

    # Verify Student feed & detail
    feed_resp = client.get("/api/v1/issues", headers=_auth_header(student_a))
    assert feed_resp.status_code == 200
    assert all(item["is_sla_breached"] is True for item in feed_resp.json())

    detail_resp = client.get(f"/api/v1/issues/{overdue_submitted.id}", headers=_auth_header(student_a))
    assert detail_resp.status_code == 200
    assert detail_resp.json()["is_sla_breached"] is True

    # Verify Teacher/HOD department stats
    dept_stats = client.get(
        f"/api/v1/departments/{department.id}/stats",
        headers=_auth_header(teacher_same_dept),
    )
    assert dept_stats.status_code == 200
    assert dept_stats.json()["sla_breached_count"] == 4

    # Verify Technician workboard tasks
    tech_tasks = client.get("/api/v1/staff/my-tasks", headers=_auth_header(technician_user))
    assert tech_tasks.status_code == 200
    task_map = {t["id"]: t for t in tech_tasks.json()}
    assert task_map[overdue_assigned.id]["is_sla_breached"] is True
    assert task_map[overdue_in_progress.id]["is_sla_breached"] is True

    # Verify Admin dashboard KPI
    admin_dash = client.get("/api/v1/admin/dashboard", headers=_auth_header(admin_user))
    assert admin_dash.status_code == 200
    assert admin_dash.json()["kpis"]["sla_breached"] == 4


def test_background_session_is_always_closed(db, department, student_a):
    """Independent DB session created by session_factory must close on both success and failure."""
    now = _now_naive_utc()
    _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Session Close Check",
        sla_deadline=now - timedelta(minutes=5),
    )

    events = {"opened": 0, "closed": 0}

    class _TrackedSession:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def close(self):
            events["closed"] += 1
            return self._inner.close()

    def tracked_factory():
        events["opened"] += 1
        return _TrackedSession(TestSession())

    ok_res = evaluate_overdue_sla_breaches(tracked_factory, now=now)
    assert ok_res.updated_count == 1
    assert events == {"opened": 1, "closed": 1}

    # Even when a query raises partway through, the session must close
    def failing_updater(_sess, _issue_id, _eval_now):
        raise RuntimeError("Simulated per-record DB failure")

    _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Session Close Failure Check",
        sla_deadline=now - timedelta(minutes=5),
    )
    err_res = evaluate_overdue_sla_breaches(tracked_factory, now=now, issue_updater=failing_updater)
    assert err_res.failed_count == 1
    assert events == {"opened": 2, "closed": 2}


def test_single_record_failure_is_logged_and_other_records_still_succeed(
    db, department, student_a, caplog, monkeypatch
):
    """An exception on one issue logs loudly without blocking remaining eligible issues."""
    # Prior Alembic migration tests invoke logging.config.fileConfig(..., disable_existing_loggers=True);
    # ensure the module logger remains enabled for strict log capture verification.
    monkeypatch.setattr(sla_service.logger, "disabled", False)
    caplog.set_level(logging.ERROR, logger=sla_service.logger.name)
    now = _now_naive_utc()
    failing_issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Corrupt Record",
        sla_deadline=now - timedelta(hours=1),
    )
    healthy_issue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Healthy Overdue Record",
        sla_deadline=now - timedelta(hours=1),
    )

    def flaky_updater(session, issue_id, eval_now):
        if issue_id == failing_issue.id:
            raise RuntimeError("Injected single-record failure")
        return _mark_single_issue_breached(session, issue_id, eval_now)

    result = evaluate_overdue_sla_breaches(TestSession, now=now, issue_updater=flaky_updater)
    assert result.checked_count == 2
    assert result.updated_count == 1
    assert result.failed_count == 1
    assert result.updated_issue_ids == [healthy_issue.id]
    assert result.failed_issue_ids == [failing_issue.id]
    assert f"id={failing_issue.id}" in caplog.text
    assert "Injected single-record failure" in caplog.text

    db.expire_all()
    assert db.query(Issue).filter(Issue.id == failing_issue.id).first().is_sla_breached is False
    assert db.query(Issue).filter(Issue.id == healthy_issue.id).first().is_sla_breached is True


def test_worker_lifecycle_starts_avoids_duplicates_and_shuts_down_cleanly(
    db, department, student_a, monkeypatch
):
    """
    Worker starts only once per process, updates overdue issues without blocking APIs,
    and stops cleanly on shutdown.
    """
    now = _now_naive_utc()
    overdue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Lifecycle Overdue Issue",
        sla_deadline=now - timedelta(minutes=15),
    )

    async def _run_lifecycle_check():
        t1 = await start_sla_worker(
            poll_interval_seconds=0.05,
            session_factory=TestSession,
            force=True,
        )
        t2 = await start_sla_worker(
            poll_interval_seconds=0.05,
            session_factory=TestSession,
            force=True,
        )
        assert t1 is not None
        assert t1 is t2  # No duplicate tasks in the same process
        assert is_sla_worker_running() is True

        # Yield briefly so the background pass completes in its worker thread
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            await asyncio.sleep(0.03)
            with TestSession() as check_db:
                row = check_db.query(Issue).filter(Issue.id == overdue.id).first()
                if row and row.is_sla_breached:
                    break

        await stop_sla_worker(timeout_seconds=2.0)
        assert is_sla_worker_running() is False

    asyncio.run(_run_lifecycle_check())
    db.expire_all()
    assert db.query(Issue).filter(Issue.id == overdue.id).first().is_sla_breached is True


def test_app_lifespan_starts_worker_only_when_enabled_and_stays_off_by_default_in_tests(
    client, db, department, student_a, monkeypatch
):
    """
    Under pytest, default TestClient(app) does not spawn background SLA workers;
    explicit opt-in starts and cleanly stops it via FastAPI lifespan.
    """
    # 1. Default pytest TestClient: disabled
    assert app_config.is_sla_monitor_enabled() is False
    assert is_sla_worker_running() is False

    # 2. Explicit opt-in via SLA_MONITOR_ENABLED + FastAPI lifespan
    from app.database import get_db
    from app.main import app

    now = _now_naive_utc()
    overdue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Lifespan Opt-In Issue",
        sla_deadline=now - timedelta(minutes=5),
    )

    monkeypatch.setenv("SLA_MONITOR_ENABLED", "true")
    monkeypatch.setenv("SLA_POLL_INTERVAL_SECONDS", "0.05")
    monkeypatch.setattr(sla_service, "SessionLocal", TestSession)
    app.dependency_overrides[get_db] = lambda: db
    assert app_config.is_sla_monitor_enabled() is True

    try:
        with TestClient(app) as tc:
            assert is_sla_worker_running() is True
            resp = tc.get("/api/v1/health")
            assert resp.status_code == 200
            assert resp.json()["sla_breached_updated_count"] == 0

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                with TestSession() as check_db:
                    row = check_db.query(Issue).filter(Issue.id == overdue.id).first()
                    if row and row.is_sla_breached:
                        break
                time.sleep(0.03)
    finally:
        app.dependency_overrides.clear()

    # Exiting lifespan must stop the worker cleanly
    assert is_sla_worker_running() is False
    db.expire_all()
    assert db.query(Issue).filter(Issue.id == overdue.id).first().is_sla_breached is True
