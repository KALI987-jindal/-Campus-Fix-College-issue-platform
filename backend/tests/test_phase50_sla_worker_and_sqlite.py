"""
Phase 50 Regression Tests:
Dedicated Standalone SLA Worker Process, Safe FastAPI Web Lifespan Defaults,
Signal/Exception Isolation, Session Cleanup, and SQLite Concurrency Configuration.
"""

from datetime import datetime, timedelta, timezone
import logging
import signal
import threading
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app import config as app_config
from app import sla_worker
from app.database import SessionLocal, engine as app_engine
from app.models.issue import Issue
from app.services import sla_service
from app.services.observability_service import app_logger
from app.services.sla_service import evaluate_overdue_sla_breaches, is_sla_worker_running
from tests.conftest import TEST_ENGINE, TestSession


def _now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _create_issue(
    db,
    *,
    dept_id: int,
    reporter_id: int,
    title: str,
    status: str = "SUBMITTED",
    sla_deadline: datetime | None = None,
) -> Issue:
    issue = Issue(
        title=title,
        description=f"Details for {title}",
        scope="DEPARTMENT_ONLY",
        academic_department_id=dept_id,
        service_trade="IT",
        priority="HIGH",
        status=status,
        reported_by_user_id=reporter_id,
        location_room_or_block="Block B, Lab 202",
        sla_deadline=sla_deadline,
        is_sla_breached=False,
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


def test_dedicated_worker_stays_disabled_unless_explicitly_enabled(monkeypatch):
    """Standalone SLA worker must fail closed / exit 0 without evaluating when SLA_WORKER_ENABLED is off."""
    monkeypatch.delenv("SLA_WORKER_ENABLED", raising=False)
    assert app_config.is_sla_worker_enabled() is False

    calls = 0

    def _unexpected_eval(_factory):
        nonlocal calls
        calls += 1
        return evaluate_overdue_sla_breaches(TestSession)

    assert sla_worker.run_dedicated_sla_worker(
        session_factory=TestSession,
        evaluator=_unexpected_eval,
        verify_schema=False,
    ) == 0
    assert calls == 0

    monkeypatch.setenv("SLA_WORKER_ENABLED", "false")
    assert app_config.is_sla_worker_enabled() is False
    assert sla_worker.main() == 0
    assert calls == 0


def test_dedicated_worker_evaluates_idempotently_and_shuts_down_on_stop_event(
    db, department, student_a, monkeypatch
):
    """Dedicated worker updates overdue issues idempotently and exits promptly on shutdown signal."""
    now = _now_naive_utc()
    overdue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Dedicated Worker Overdue",
        status="SUBMITTED",
        sla_deadline=now - timedelta(minutes=15),
    )
    resolved = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Dedicated Worker Resolved",
        status="RESOLVED",
        sla_deadline=now - timedelta(minutes=15),
    )

    monkeypatch.setenv("SLA_WORKER_ENABLED", "true")
    monkeypatch.setenv("SLA_POLL_INTERVAL_SECONDS", "0.05")
    assert app_config.is_sla_worker_enabled() is True

    stop_event = threading.Event()
    passes = 0

    def _counting_evaluator(factory):
        nonlocal passes
        res = evaluate_overdue_sla_breaches(factory)
        passes += 1
        if passes >= 2:
            stop_event.set()
        return res

    rc = sla_worker.run_dedicated_sla_worker(
        stop_event=stop_event,
        session_factory=TestSession,
        evaluator=_counting_evaluator,
        bind_engine=TEST_ENGINE,
    )
    assert rc == 0
    assert passes == 2

    db.expire_all()
    assert db.query(Issue).filter(Issue.id == overdue.id).first().is_sla_breached is True
    assert db.query(Issue).filter(Issue.id == resolved.id).first().is_sla_breached is False


def test_dedicated_worker_polling_interval_config_and_signal_handlers(monkeypatch):
    """Polling interval env config is honored/bounded, and signal handlers trigger immediate shutdown."""
    monkeypatch.delenv("SLA_POLL_INTERVAL_SECONDS", raising=False)
    assert app_config.get_sla_poll_interval_seconds() == 60.0

    monkeypatch.setenv("SLA_POLL_INTERVAL_SECONDS", "-5")
    assert app_config.get_sla_poll_interval_seconds() == 60.0

    monkeypatch.setenv("SLA_POLL_INTERVAL_SECONDS", "12.5")
    assert app_config.get_sla_poll_interval_seconds() == 12.5

    recorded_timeouts = []

    class _MockStopEvent:
        def __init__(self):
            self._set = False

        def is_set(self):
            return self._set

        def set(self):
            self._set = True

        def wait(self, timeout=None):
            recorded_timeouts.append(timeout)
            self._set = True
            return True

    mock_ev = _MockStopEvent()
    monkeypatch.setenv("SLA_WORKER_ENABLED", "true")
    rc = sla_worker.run_dedicated_sla_worker(
        stop_event=mock_ev,
        session_factory=TestSession,
        evaluator=lambda factory: evaluate_overdue_sla_breaches(factory),
        bind_engine=TEST_ENGINE,
    )
    assert rc == 0
    assert recorded_timeouts == [12.5]

    # Signal handler sets stop_event cleanly and restores prior handlers
    sig_ev = threading.Event()
    prev = sla_worker._install_signal_handlers(sig_ev)
    try:
        handler = signal.getsignal(signal.SIGINT)
        assert callable(handler)
        handler(signal.SIGINT, None)
        assert sig_ev.is_set() is True
    finally:
        for sig, old_h in prev:
            signal.signal(sig, old_h)


def test_dedicated_worker_isolates_exceptions_and_closes_sessions(
    db, department, student_a, caplog, monkeypatch
):
    """Transient evaluator failures log cleanly without terminating the worker loop, and sessions always close."""
    monkeypatch.setattr(app_logger, "disabled", False)
    caplog.set_level(logging.ERROR, logger=app_logger.name)
    monkeypatch.setenv("SLA_WORKER_ENABLED", "true")

    now = _now_naive_utc()
    overdue = _create_issue(
        db,
        dept_id=department.id,
        reporter_id=student_a.id,
        title="Recoverable After Pass Error",
        sla_deadline=now - timedelta(minutes=10),
    )

    session_counts = {"opened": 0, "closed": 0}

    class _TrackedSession:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def close(self):
            session_counts["closed"] += 1
            return self._inner.close()

    def tracked_factory():
        session_counts["opened"] += 1
        return _TrackedSession(TestSession())

    stop_event = threading.Event()
    attempts = 0

    def _flaky_pass(factory):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("Simulated transient pass DB outage")
        res = evaluate_overdue_sla_breaches(factory)
        stop_event.set()
        return res

    rc = sla_worker.run_dedicated_sla_worker(
        stop_event=stop_event,
        poll_interval_seconds=0.01,
        session_factory=tracked_factory,
        evaluator=_flaky_pass,
        verify_schema=False,
    )
    assert rc == 0
    assert attempts == 2
    assert "Simulated transient pass DB outage" in caplog.text
    assert session_counts == {"opened": 1, "closed": 1}

    db.expire_all()
    assert db.query(Issue).filter(Issue.id == overdue.id).first().is_sla_breached is True


def test_web_app_startup_does_not_start_sla_worker_in_normal_or_shared_worker_env(
    db, monkeypatch
):
    """
    Normal web worker startup (even outside pytest and even when SLA_WORKER_ENABLED=true
    in a shared environment) must NOT spawn an in-process SLA monitoring task.
    """
    from app import main as app_main
    from app.database import get_db

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("SLA_MONITOR_ENABLED", raising=False)
    monkeypatch.setenv("SLA_WORKER_ENABLED", "true")

    assert app_config.is_sla_monitor_enabled() is False
    assert app_config.is_sla_worker_enabled() is True
    assert is_sla_worker_running() is False

    monkeypatch.setattr(app_main, "prepare_database_on_startup", lambda *_args, **_kwargs: {"ready": True})
    app_main.app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app_main.app) as web_client:
            assert is_sla_worker_running() is False
            health = web_client.get("/api/v1/health")
            assert health.status_code == 200
            assert health.json()["sla_breached_updated_count"] == 0
    finally:
        app_main.app.dependency_overrides.clear()

    assert is_sla_worker_running() is False


def test_sqlite_connections_enforce_foreign_keys_and_busy_timeout_without_altering_journal_mode(tmp_path):
    """File-backed and session SQLite connections set busy_timeout=30000 and foreign_keys=1 cleanly."""
    db_file = tmp_path / "concurrency_audit.db"
    eng = sa.create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    try:
        with eng.connect() as conn:
            assert conn.execute(sa.text("PRAGMA foreign_keys")).scalar() == 1
            assert conn.execute(sa.text("PRAGMA busy_timeout")).scalar() == 30000
            # Journal mode must not be forcibly mutated on connection
            assert conn.execute(sa.text("PRAGMA journal_mode")).scalar().lower() == "delete"
    finally:
        eng.dispose()

    if app_engine.dialect.name == "sqlite":
        with SessionLocal() as sess:
            assert sess.execute(sa.text("PRAGMA foreign_keys")).scalar() == 1
            assert sess.execute(sa.text("PRAGMA busy_timeout")).scalar() == 30000
