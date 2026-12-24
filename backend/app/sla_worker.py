"""
Dedicated standalone SLA breach monitoring worker entry point.

Run a single worker instance separately from Uvicorn web workers:
    cd backend
    SLA_WORKER_ENABLED=true python -m app.sla_worker

Web workers keep `SLA_MONITOR_ENABLED=false` (default) so multiple web
processes never spawn duplicate SLA evaluation loops.
"""

import signal
import sys
import threading
from typing import Callable, Optional

from sqlalchemy.orm import Session

from .config import get_sla_poll_interval_seconds, is_sla_worker_enabled
from .database import SessionLocal, engine, verify_database_schema_or_raise
from .services.observability_service import app_logger
from .services.sla_service import SlaEvaluationResult, evaluate_overdue_sla_breaches


def run_dedicated_sla_worker(
    *,
    stop_event: Optional[threading.Event] = None,
    poll_interval_seconds: Optional[float] = None,
    session_factory: Optional[Callable[[], Session]] = None,
    evaluator: Callable[..., SlaEvaluationResult] = evaluate_overdue_sla_breaches,
    verify_schema: bool = True,
    bind_engine=None,
    force: bool = False,
    max_iterations: Optional[int] = None,
) -> int:
    """
    Run the dedicated SLA evaluation loop with explicit enablement, independent
    DB sessions per pass, exception isolation, and responsive stop-event shutdown.
    """
    if not force and not is_sla_worker_enabled():
        app_logger.info(
            "Dedicated SLA worker is disabled (set SLA_WORKER_ENABLED=true to enable)."
        )
        return 0

    if verify_schema:
        verify_database_schema_or_raise(bind_engine or engine)

    interval = (
        poll_interval_seconds
        if poll_interval_seconds is not None and poll_interval_seconds > 0
        else get_sla_poll_interval_seconds()
    )
    factory = session_factory or SessionLocal
    ev = stop_event if stop_event is not None else threading.Event()

    app_logger.info(
        "Dedicated SLA worker starting (poll_interval_seconds=%s).",
        interval,
    )

    iterations = 0
    try:
        while not ev.is_set():
            try:
                result = evaluator(factory)
                if result.updated_count > 0 or result.failed_count > 0:
                    app_logger.info(
                        "Dedicated SLA worker pass complete: checked=%s updated=%s failed=%s",
                        result.checked_count,
                        result.updated_count,
                        result.failed_count,
                    )
            except Exception:
                app_logger.exception(
                    "Unhandled error during dedicated SLA worker pass; loop continues safely."
                )

            iterations += 1
            if max_iterations is not None and iterations >= max_iterations:
                break

            if ev.wait(timeout=interval):
                break
    finally:
        app_logger.info("Dedicated SLA worker stopped cleanly (passes=%s).", iterations)

    return 0


def _install_signal_handlers(stop_event: threading.Event) -> list[tuple[int, object]]:
    """Register SIGINT/SIGTERM handlers that wake and stop the SLA worker loop cleanly."""
    previous: list[tuple[int, object]] = []

    def _handle_shutdown(signum, _frame):
        app_logger.info("Dedicated SLA worker received signal=%s; shutting down cleanly.", signum)
        stop_event.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            prev = signal.getsignal(sig)
            signal.signal(sig, _handle_shutdown)
            previous.append((sig, prev))
        except (ValueError, OSError):
            # Ignore when invoked outside the main thread
            pass
    return previous


def main() -> int:
    stop_event = threading.Event()
    previous_handlers = _install_signal_handlers(stop_event)
    try:
        return run_dedicated_sla_worker(stop_event=stop_event)
    finally:
        for sig, prev in previous_handlers:
            try:
                signal.signal(sig, prev)
            except (ValueError, OSError):
                pass


if __name__ == "__main__":
    sys.exit(main())
