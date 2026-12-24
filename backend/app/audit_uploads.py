"""
Strictly read-only upload storage audit CLI command.

Usage (from backend/):
    python -m app.audit_uploads
    python -m app.audit_uploads --json
    python -m app.audit_uploads --sqlite-path campus_fix_demo.db --uploads-dir uploads

Opens SQLite paths strictly in read-only URI mode (?mode=ro) and never deletes,
renames, moves, or mutates any database rows or uploaded files.
"""

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
from typing import Optional

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_UPLOAD_DIR = BASE_DIR / "uploads"


def _default_database_url() -> str:
    env_url = (os.getenv("DATABASE_URL") or "").strip()
    if env_url:
        return env_url
    demo = os.getenv("CAMPUS_FIX_DEMO", "").strip().lower() in ("1", "true", "yes")
    db_name = "campus_fix_demo.db" if demo else "campus_fix.db"
    return f"sqlite:///{BASE_DIR / db_name}"


def run_readonly_upload_audit(
    *,
    sqlite_path: Optional[Path] = None,
    database_url: Optional[str] = None,
    uploads_dir: Optional[Path] = None,
):
    """Execute a strictly read-only upload storage audit against target storage."""
    from .services.upload_service import audit_upload_storage

    target_uploads = uploads_dir if uploads_dir is not None else DEFAULT_UPLOAD_DIR

    if sqlite_path is not None:
        resolved_db = sqlite_path.resolve()
        if not resolved_db.is_file():
            raise FileNotFoundError(f"SQLite database not found: {resolved_db}")
        db_url = f"sqlite:///file:{resolved_db.as_posix()}?mode=ro&uri=true"
    else:
        effective_url = database_url or _default_database_url()
        if effective_url.startswith("sqlite:///") and "mode=ro" not in effective_url:
            raw_path = effective_url[len("sqlite:///"):]
            if raw_path != ":memory:":
                db_file = Path(raw_path)
                if not db_file.is_absolute():
                    db_file = (BASE_DIR / db_file).resolve()
                db_url = f"sqlite:///file:{db_file.as_posix()}?mode=ro&uri=true"
            else:
                db_url = effective_url
        else:
            db_url = effective_url

    eng = create_engine(db_url, connect_args={"check_same_thread": False} if db_url.startswith("sqlite") else {})
    SessionCls = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    db = SessionCls()
    try:
        return audit_upload_storage(db, target_uploads)
    finally:
        db.close()
        eng.dispose()


def format_audit_report_dict(report) -> dict:
    """Serialize an audit report safely without exposing host absolute root paths."""
    return {
        "upload_dir_exists": report.upload_dir_exists,
        "summary": {
            "total_disk_files": report.total_disk_files,
            "tracked_count": report.tracked_count,
            "untracked_count": report.untracked_count,
            "missing_metadata_count": report.missing_metadata_count,
            "referenced_existing_count": report.referenced_existing_count,
            "missing_referenced_count": report.missing_referenced_count,
            "unreferenced_count": report.unreferenced_count,
            "duplicate_references_count": report.duplicate_references_count,
            "suspicious_count": report.suspicious_count,
            "total_db_references": report.total_db_references,
        },
        "tracked_files": [asdict(item) for item in report.tracked_files],
        "untracked_files": [asdict(item) for item in report.untracked_files],
        "missing_metadata_files": [asdict(item) for item in report.missing_metadata_files],
        "missing_referenced_files": [asdict(item) for item in report.missing_referenced_files],
        "duplicate_references": [asdict(item) for item in report.duplicate_references],
        "suspicious_entries": [asdict(item) for item in report.suspicious_entries],
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="CampusFix read-only upload storage audit")
    parser.add_argument("--sqlite-path", type=Path, default=None, help="Path to SQLite DB (opened read-only)")
    parser.add_argument("--uploads-dir", type=Path, default=None, help="Path to uploads directory")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON summary")
    args = parser.parse_args(argv)

    report = run_readonly_upload_audit(
        sqlite_path=args.sqlite_path,
        uploads_dir=args.uploads_dir,
    )
    payload = format_audit_report_dict(report)

    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        summary = payload["summary"]
        print("CampusFix Read-Only Upload Storage Audit")
        print("----------------------------------------")
        print(f"upload_dir_exists        : {payload['upload_dir_exists']}")
        for key, val in summary.items():
            print(f"{key:25}: {val}")
    return 0


if __name__ == "__main__":
    if not os.getenv("SECRET_KEY"):
        # CLI storage audit never signs/verifies JWTs; satisfy config import when run standalone.
        os.environ["CAMPUS_FIX_DEMO"] = "1"
        os.environ["SECRET_KEY"] = "readonly-upload-audit-cli-no-jwt-signing"
    sys.exit(main())
