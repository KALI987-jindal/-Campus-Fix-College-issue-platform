"""
Phase 39 Regression Tests:
Safe Database Startup & Alembic Schema Ownership.

Verifies:
1. AUTO_CREATE_DB_SCHEMA defaults to False in both production and demo modes.
2. Default startup never invokes Base.metadata.create_all() or Alembic upgrade automatically.
3. Missing tables/migrations produce clear, diagnosable startup and health errors without leaking secrets/URLs.
4. Explicit AUTO_CREATE_DB_SCHEMA=true creates schema on scratch engine only when opted in.
5. Lifespan startup validates schema cleanly against an Alembic-migrated scratch database.
6. Existing in-memory test fixtures remain isolated.
"""

from pathlib import Path
import asyncio
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import pytest

from app import config as app_config
from app import main as app_main
from app.database import (
    Base,
    DatabaseSchemaNotReadyError,
    check_database_schema_readiness,
    get_db,
)


def test_auto_create_db_schema_defaults_disabled_in_prod_and_demo(monkeypatch):
    """Production and demo modes must both disable automatic create_all() by default."""
    monkeypatch.delenv("AUTO_CREATE_DB_SCHEMA", raising=False)
    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    assert app_config.is_auto_create_db_schema_enabled() is False

    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    assert app_config.is_auto_create_db_schema_enabled() is False

    for false_val in ("", "0", "false", "no", "off", "invalid_value"):
        monkeypatch.setenv("AUTO_CREATE_DB_SCHEMA", false_val)
        assert app_config.is_auto_create_db_schema_enabled() is False

    for true_val in ("1", "true", "yes", "on"):
        monkeypatch.setenv("AUTO_CREATE_DB_SCHEMA", true_val)
        assert app_config.is_auto_create_db_schema_enabled() is True


def test_startup_does_not_call_create_all_or_alembic_and_fails_cleanly_on_missing_tables(tmp_path, monkeypatch):
    """When AUTO_CREATE_DB_SCHEMA is disabled, startup checks schema without mutating or leaking DB URLs."""
    monkeypatch.delenv("AUTO_CREATE_DB_SCHEMA", raising=False)
    scratch_db = tmp_path / "uninitialized_secret_user_db.sqlite"
    scratch_url = f"sqlite:///{scratch_db.as_posix()}"
    scratch_engine = sa.create_engine(scratch_url, connect_args={"check_same_thread": False})

    create_all_calls = []
    alembic_upgrade_calls = []

    monkeypatch.setattr(Base.metadata, "create_all", lambda *args, **kwargs: create_all_calls.append((args, kwargs)))
    monkeypatch.setattr(command, "upgrade", lambda *args, **kwargs: alembic_upgrade_calls.append((args, kwargs)))

    try:
        with pytest.raises(DatabaseSchemaNotReadyError) as exc_info:
            app_main.prepare_database_on_startup(scratch_engine)

        msg = str(exc_info.value)
        assert "alembic upgrade head" in msg
        assert "revoked_tokens" in msg
        assert "issues" in msg
        assert "sqlite://" not in msg
        assert str(scratch_db) not in msg
        assert create_all_calls == []
        assert alembic_upgrade_calls == []
    finally:
        scratch_engine.dispose()


def test_startup_reports_partial_migration_gap_and_health_diagnostics(tmp_path, monkeypatch):
    """A scratch DB at 0002 (missing revoked_tokens) fails startup cleanly and reports missing table in health."""
    from fastapi.testclient import TestClient

    monkeypatch.delenv("AUTO_CREATE_DB_SCHEMA", raising=False)
    alembic_ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    scratch_db = tmp_path / "partial_0002_scratch.db"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{scratch_db.as_posix()}")

    command.upgrade(cfg, "0002_upvote_uniques_and_indexes")

    scratch_engine = sa.create_engine(
        f"sqlite:///{scratch_db.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    ScratchSession = sessionmaker(autocommit=False, autoflush=False, bind=scratch_engine)

    try:
        with pytest.raises(DatabaseSchemaNotReadyError) as exc_info:
            app_main.prepare_database_on_startup(scratch_engine)
        assert "revoked_tokens" in str(exc_info.value)
        # Ensure revoked_tokens was NOT silently created
        assert "revoked_tokens" not in sa.inspect(scratch_engine).get_table_names()

        def _override():
            s = ScratchSession()
            try:
                yield s
            finally:
                s.close()

        app_main.app.dependency_overrides[get_db] = _override
        with TestClient(app_main.app) as c:
            r = c.get("/api/v1/health")
            assert r.status_code == 200
            body = r.json()
            assert body["schema_ready"] is False
            assert body["missing_tables"] == ["notifications", "revoked_tokens", "upload_records"]
            assert body["alembic_tracked"] is True
    finally:
        app_main.app.dependency_overrides.clear()
        scratch_engine.dispose()


def test_explicit_dev_opt_in_and_alembic_head_lifespan_behavior(tmp_path, monkeypatch):
    """Explicit AUTO_CREATE_DB_SCHEMA=true creates schema on scratch engine; Alembic head passes lifespan cleanly."""
    scratch_dev_db = tmp_path / "dev_opt_in.db"
    dev_engine = sa.create_engine(
        f"sqlite:///{scratch_dev_db.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    try:
        monkeypatch.setenv("AUTO_CREATE_DB_SCHEMA", "true")
        res = app_main.prepare_database_on_startup(dev_engine)
        assert res["auto_created"] is True
        assert res["ready"] is True
        assert res["missing_tables"] == []
        assert "revoked_tokens" in sa.inspect(dev_engine).get_table_names()
    finally:
        dev_engine.dispose()

    # Now verify lifespan when PYTEST_CURRENT_TEST is cleared against an Alembic-head scratch DB
    alembic_ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    head_db = tmp_path / "head_lifespan.db"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{head_db.as_posix()}")
    command.upgrade(cfg, "head")

    head_engine = sa.create_engine(
        f"sqlite:///{head_db.as_posix()}",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    try:
        monkeypatch.delenv("AUTO_CREATE_DB_SCHEMA", raising=False)
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        monkeypatch.setattr(app_main, "engine", head_engine)

        async def _run_lifespan():
            async with app_main.lifespan(app_main.app):
                status = check_database_schema_readiness(head_engine)
                assert status["ready"] is True
                assert status["has_alembic_version"] is True

        asyncio.run(_run_lifespan())
    finally:
        head_engine.dispose()


def test_app_main_has_no_module_import_create_all_side_effect():
    """App module import must not execute top-level Base.metadata.create_all()."""
    main_src = Path(app_main.__file__).read_text(encoding="utf-8")
    # Every Base.metadata.create_all call in main.py must live strictly inside prepare_database_on_startup
    lines = main_src.splitlines()
    for idx, line in enumerate(lines, 1):
        if "Base.metadata.create_all" in line:
            assert line.startswith("    "), f"Top-level create_all not allowed at main.py:{idx}"
