"""
Strictly read-only Alembic migration preflight command for CampusFix SQLite databases.

Usage (from backend/):
    python -m app.migration_preflight --sqlite-path campus_fix.db
    python -m app.migration_preflight --sqlite-path campus_fix_demo.db --json

Safety guarantees:
- Opens SQLite files strictly via `?mode=ro&uri=true` (read-only URI mode).
- Checks file existence before connecting so missing paths never create empty DB files.
- Never executes migrations, schema DDL, seed scripts, or database writes.
"""

import argparse
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Optional

from alembic.config import Config
from alembic.script import ScriptDirectory

BACKEND_DIR = Path(__file__).resolve().parent.parent
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"
ALEMBIC_SCRIPT_LOCATION = BACKEND_DIR / "alembic"

EXPECTED_APP_TABLES = (
    "broadcast_notices",
    "comments",
    "departments",
    "issues",
    "notifications",
    "proof_photos",
    "revoked_tokens",
    "suggestion_upvotes",
    "suggestions",
    "upload_records",
    "upvotes",
    "users",
)


@dataclass(frozen=True)
class MigrationPreflightReport:
    database_path: str
    database_exists: bool
    current_revision: Optional[str] = None
    expected_head: Optional[str] = None
    missing_migrations: list[str] = field(default_factory=list)
    sqlite_integrity: Optional[str] = None
    foreign_key_violations: list[dict] = field(default_factory=list)
    existing_upload_tables_available: bool = False
    upload_records_table_available: bool = False
    missing_app_tables: list[str] = field(default_factory=list)
    ready_for_current_app: bool = False
    error: Optional[str] = None

    @property
    def foreign_key_ok(self) -> bool:
        return len(self.foreign_key_violations) == 0 and self.database_exists and self.error is None


def get_expected_alembic_head(alembic_ini: Path = ALEMBIC_INI_PATH) -> tuple[str, list[str]]:
    """Return (head_revision, ordered_revisions_oldest_to_head) without opening any DB."""
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("script_location", str(ALEMBIC_SCRIPT_LOCATION))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    if len(heads) != 1:
        raise RuntimeError(f"Expected a single linear Alembic head, found: {heads}")
    head = heads[0]
    ordered_newest_first = [rev.revision for rev in script.walk_revisions(base="base", head=head)]
    ordered_oldest_first = list(reversed(ordered_newest_first))
    return head, ordered_oldest_first


def compute_missing_migrations(
    current_revision: Optional[str],
    alembic_ini: Path = ALEMBIC_INI_PATH,
) -> tuple[str, list[str]]:
    """Compute ordered pending revisions from current_revision up to Alembic head."""
    head, ordered = get_expected_alembic_head(alembic_ini=alembic_ini)
    if current_revision is None:
        return head, ordered
    if current_revision == head:
        return head, []
    if current_revision not in ordered:
        raise ValueError(f"Unknown Alembic revision '{current_revision}' not in linear chain")
    idx = ordered.index(current_revision)
    return head, ordered[idx + 1 :]


def run_migration_preflight(
    sqlite_path: Path,
    *,
    alembic_ini: Path = ALEMBIC_INI_PATH,
) -> MigrationPreflightReport:
    """Inspect a SQLite database strictly read-only and report migration/app readiness."""
    try:
        resolved = sqlite_path.resolve()
    except OSError as exc:
        return MigrationPreflightReport(
            database_path=str(sqlite_path),
            database_exists=False,
            error=f"Invalid database path: {exc}",
        )

    display_path = sqlite_path.as_posix()

    if not resolved.exists():
        expected_head, ordered = get_expected_alembic_head(alembic_ini=alembic_ini)
        return MigrationPreflightReport(
            database_path=display_path,
            database_exists=False,
            expected_head=expected_head,
            missing_migrations=ordered,
            missing_app_tables=list(EXPECTED_APP_TABLES),
            ready_for_current_app=False,
            error="Database file does not exist.",
        )

    if not resolved.is_file():
        expected_head, ordered = get_expected_alembic_head(alembic_ini=alembic_ini)
        return MigrationPreflightReport(
            database_path=display_path,
            database_exists=False,
            expected_head=expected_head,
            missing_migrations=ordered,
            missing_app_tables=list(EXPECTED_APP_TABLES),
            ready_for_current_app=False,
            error="Target path exists but is not a regular database file.",
        )

    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(f"file:{resolved.as_posix()}?mode=ro&uri=true", uri=True)
        integrity_row = conn.execute("PRAGMA integrity_check").fetchone()
        sqlite_integrity = str(integrity_row[0]) if integrity_row else "unknown"

        fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
        fk_violations = [
            {"table": row[0], "rowid": row[1], "parent": row[2], "fkid": row[3]}
            for row in fk_rows
        ]

        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }

        current_revision: Optional[str] = None
        if "alembic_version" in tables:
            ver_rows = conn.execute("SELECT version_num FROM alembic_version").fetchall()
            if len(ver_rows) > 1:
                raise RuntimeError(f"Multiple alembic_version rows found: {[r[0] for r in ver_rows]}")
            if len(ver_rows) == 1:
                current_revision = str(ver_rows[0][0])

        expected_head, missing_migrations = compute_missing_migrations(
            current_revision,
            alembic_ini=alembic_ini,
        )

        # Check existing legacy upload infrastructure (proof_photos + issues columns)
        issue_cols = (
            {row[1] for row in conn.execute("PRAGMA table_info(issues)").fetchall()}
            if "issues" in tables
            else set()
        )
        proof_cols = (
            {row[1] for row in conn.execute("PRAGMA table_info(proof_photos)").fetchall()}
            if "proof_photos" in tables
            else set()
        )
        existing_upload_tables_available = (
            "issues" in tables
            and {"image_url", "resolution_proof_url"}.issubset(issue_cols)
            and "proof_photos" in tables
            and {"issue_id", "photo_url", "photo_type", "uploaded_by_user_id"}.issubset(proof_cols)
        )
        upload_records_table_available = "upload_records" in tables

        missing_app_tables = [t for t in EXPECTED_APP_TABLES if t not in tables]

        ready_for_current_app = (
            sqlite_integrity == "ok"
            and len(fk_violations) == 0
            and current_revision == expected_head
            and len(missing_migrations) == 0
            and existing_upload_tables_available
            and upload_records_table_available
            and len(missing_app_tables) == 0
        )

        return MigrationPreflightReport(
            database_path=display_path,
            database_exists=True,
            current_revision=current_revision,
            expected_head=expected_head,
            missing_migrations=missing_migrations,
            sqlite_integrity=sqlite_integrity,
            foreign_key_violations=fk_violations,
            existing_upload_tables_available=existing_upload_tables_available,
            upload_records_table_available=upload_records_table_available,
            missing_app_tables=missing_app_tables,
            ready_for_current_app=ready_for_current_app,
        )
    except Exception as exc:
        expected_head = None
        try:
            expected_head, _ = get_expected_alembic_head(alembic_ini=alembic_ini)
        except Exception:
            pass
        return MigrationPreflightReport(
            database_path=display_path,
            database_exists=True,
            expected_head=expected_head,
            ready_for_current_app=False,
            error=str(exc),
        )
    finally:
        if conn is not None:
            conn.close()


def format_preflight_dict(report: MigrationPreflightReport) -> dict:
    payload = asdict(report)
    payload["foreign_key_ok"] = report.foreign_key_ok
    return payload


def _default_sqlite_path() -> Path:
    demo = os.getenv("CAMPUS_FIX_DEMO", "").strip().lower() in ("1", "true", "yes")
    return BACKEND_DIR / ("campus_fix_demo.db" if demo else "campus_fix.db")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="CampusFix read-only Alembic migration preflight")
    parser.add_argument(
        "--sqlite-path",
        type=Path,
        default=None,
        help="Path to target SQLite database file (opened strictly read-only)",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero (2) if the database is not ready for the current app version",
    )
    args = parser.parse_args(argv)

    target = args.sqlite_path if args.sqlite_path is not None else _default_sqlite_path()
    report = run_migration_preflight(target)

    if args.json:
        print(json.dumps(format_preflight_dict(report), indent=2, sort_keys=True))
    else:
        print("CampusFix Read-Only Migration Preflight")
        print("---------------------------------------")
        print(f"database_path                 : {report.database_path}")
        print(f"database_exists               : {report.database_exists}")
        print(f"current_revision              : {report.current_revision}")
        print(f"expected_head                 : {report.expected_head}")
        print(f"missing_migrations            : {report.missing_migrations}")
        print(f"sqlite_integrity              : {report.sqlite_integrity}")
        print(f"foreign_key_ok                : {report.foreign_key_ok}")
        print(f"existing_upload_tables_avail  : {report.existing_upload_tables_available}")
        print(f"upload_records_table_avail    : {report.upload_records_table_available}")
        print(f"missing_app_tables            : {report.missing_app_tables}")
        print(f"ready_for_current_app         : {report.ready_for_current_app}")
        if report.error:
            print(f"error                         : {report.error}")

    if args.strict and not report.ready_for_current_app:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
