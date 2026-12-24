"""
Safe, non-destructive online SQLite backup helper for CampusFix.
Uses SQLite's backup API (WAL-safe), never overwrites existing backup files,
and verifies integrity_check, foreign_key_check, and Alembic revision.

Usage:
    python deploy/backup_sqlite.py --db backend/campus_fix.db --out-dir /secure/backups
"""

import argparse
import datetime
import hashlib
import json
import sqlite3
import sys
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sqlite(path: Path) -> dict:
    conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro&uri=true", uri=True)
    try:
        ic = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        rev = (
            [r[0] for r in conn.execute("SELECT version_num FROM alembic_version").fetchall()]
            if "alembic_version" in tables
            else []
        )
        counts = {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
        return {
            "path": str(path),
            "size": path.stat().st_size,
            "sha256": sha256_file(path),
            "integrity_check": ic,
            "foreign_key_check": fk,
            "revision": rev,
            "counts": counts,
        }
    finally:
        conn.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Create a verified online SQLite backup")
    parser.add_argument("--db", type=Path, required=True, help="Source SQLite database file")
    parser.add_argument("--out-dir", type=Path, required=True, help="Backup directory (outside web root)")
    args = parser.parse_args(argv)

    src = args.db.resolve()
    if not src.is_file():
        print(f"ERROR: Source DB not found: {src}", file=sys.stderr)
        return 1

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%SZ")
    dst = out_dir / f"{src.stem}_{ts}{src.suffix}"
    if dst.exists():
        print(f"ERROR: Refusing to overwrite existing backup: {dst}", file=sys.stderr)
        return 1

    src_conn = sqlite3.connect(f"file:{src.as_posix()}?mode=ro&uri=true", uri=True)
    dst_conn = sqlite3.connect(str(dst))
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    info = verify_sqlite(dst)
    if info["integrity_check"] != ["ok"] or info["foreign_key_check"] != []:
        print(f"ERROR: Backup verification failed: {json.dumps(info)}", file=sys.stderr)
        return 2

    manifest = out_dir / f"{src.stem}_{ts}.manifest.json"
    manifest.write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(json.dumps({"backup": str(dst), "manifest": str(manifest), "revision": info["revision"], "sha256": info["sha256"]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
