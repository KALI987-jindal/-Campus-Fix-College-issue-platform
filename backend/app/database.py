import os
import sqlite3
from typing import Sequence

from sqlalchemy import Engine, create_engine, event, inspect
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from .config import DATABASE_URL


def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
    """Enforce SQLite foreign keys and connection busy_timeout on every new SQLite DBAPI connection."""
    if not isinstance(dbapi_connection, sqlite3.Connection):
        return
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=30000")
    finally:
        cursor.close()


if not event.contains(Engine, "connect", _enable_sqlite_foreign_keys):
    event.listen(Engine, "connect", _enable_sqlite_foreign_keys)


def _build_engine_kwargs(database_url: str) -> dict:
    """Build dialect-appropriate SQLAlchemy engine options (pooling for PostgreSQL, busy_timeout for SQLite)."""
    if database_url.startswith("sqlite"):
        return {
            "connect_args": {"check_same_thread": False, "timeout": 30},
            "pool_pre_ping": True,
        }

    def _int_env(name: str, default: int) -> int:
        raw = (os.getenv(name) or "").strip()
        try:
            val = int(raw)
            return val if val >= 0 else default
        except ValueError:
            return default

    return {
        "pool_pre_ping": True,
        "pool_size": max(1, _int_env("DB_POOL_SIZE", 10)),
        "max_overflow": _int_env("DB_MAX_OVERFLOW", 20),
        "pool_recycle": max(60, _int_env("DB_POOL_RECYCLE", 1800)),
    }


engine = create_engine(DATABASE_URL, **_build_engine_kwargs(DATABASE_URL))
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


class DatabaseSchemaNotReadyError(RuntimeError):
    """Raised when required database tables are missing and auto-creation is disabled."""


def check_database_schema_readiness(
    bind_engine,
    required_tables: Sequence[str] | None = None,
) -> dict:
    """Inspect existing database tables without mutating schema or exposing DB URLs/secrets."""
    inspector = inspect(bind_engine)
    existing = set(inspector.get_table_names())
    expected = (
        tuple(required_tables)
        if required_tables is not None
        else tuple(sorted(Base.metadata.tables.keys()))
    )
    missing_tables = [table_name for table_name in expected if table_name not in existing]
    return {
        "ready": len(missing_tables) == 0,
        "missing_tables": missing_tables,
        "has_alembic_version": "alembic_version" in existing,
    }


def verify_database_schema_or_raise(
    bind_engine,
    required_tables: Sequence[str] | None = None,
) -> dict:
    """Raise a clear diagnosable error when required schema tables have not been migrated."""
    readiness = check_database_schema_readiness(bind_engine, required_tables=required_tables)
    if not readiness["ready"]:
        missing_csv = ", ".join(readiness["missing_tables"])
        raise DatabaseSchemaNotReadyError(
            f"Database schema is not initialized (missing required tables: {missing_csv}). "
            "Run 'alembic upgrade head' from backend/ before starting the server."
        )
    return readiness


def get_db():
    """Dependency for obtaining database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
