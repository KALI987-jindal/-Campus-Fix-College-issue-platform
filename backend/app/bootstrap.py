"""
Manual, transaction-safe bootstrap CLI for CampusFix.

Usage (run from backend/ with SECRET_KEY set in the environment):
    python -m app.bootstrap create-admin --sqlite-path campus_fix.db --full-name "Dean Admin" --email admin@campus.edu
    python -m app.bootstrap create-department --sqlite-path campus_fix.db --name "Computer Science" --code CSE --building-name "Block A"

Safety guarantees:
- Requires an explicit --sqlite-path or --database-url target (never reads DATABASE_URL,
  ALEMBIC_DATABASE_URL, SessionLocal, or default database paths).
- Refuses missing SQLite files, directories, ':memory:', and unmigrated databases.
- Requires exact Alembic revision '0006_seed_official_departments' verified read-only before writing.
- Never calls Base.metadata.create_all(), never runs migrations, and never seeds demo data.
- Always requires interactive [y/N] confirmation and hidden getpass password input.
- Never overwrites existing users/departments or escalates existing user roles.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import getpass
import ipaddress
from pathlib import Path
import secrets
import sqlite3
import sys
from typing import Optional
from urllib.parse import quote, urlsplit

from pydantic import ValidationError
from sqlalchemy import create_engine, func, inspect, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

EXPECTED_BOOTSTRAP_REVISION = "0006_seed_official_departments"
REQUIRED_TABLES = ("alembic_version", "departments", "users")
ALLOWED_SERVER_BACKENDS = frozenset({"postgresql"})
SAFE_DISPLAY_QUERY_KEYS = frozenset(
    {
        "sslmode",
        "connect_timeout",
        "application_name",
        "target_session_attrs",
        "keepalives",
        "keepalives_idle",
        "keepalives_interval",
        "keepalives_count",
        "gssencmode",
        "channel_binding",
    }
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_ABORT = 2


class BootstrapError(RuntimeError):
    """Sanitized operational error safe to print to stderr."""


class UserAbortedError(RuntimeError):
    """Raised when an operator declines confirmation, mismatches password, or cancels input."""


@dataclass(frozen=True)
class ResolvedTarget:
    sqlalchemy_url: URL
    display_target: str
    is_sqlite: bool
    sqlite_path: Optional[Path]
    is_demo_db: bool


def _normalize_dsn_basic(raw_url: str) -> str:
    cleaned = (raw_url or "").strip()
    if cleaned.startswith("postgres://"):
        return "postgresql://" + cleaned[len("postgres://") :]
    return cleaned


def _is_production_sqlite_target(raw_path: Path, resolved_path: Optional[Path] = None) -> bool:
    """Block any path or symlink whose raw or resolved components reference campus_fix.db."""
    candidate_paths = [raw_path]
    if resolved_path is not None:
        candidate_paths.append(resolved_path)
    else:
        try:
            candidate_paths.append(raw_path.resolve(strict=False))
        except OSError:
            pass
    for candidate in candidate_paths:
        if any("campus_fix.db" in part.lower() for part in candidate.parts):
            return True
    return False


def _has_control_or_whitespace(value: str) -> bool:
    return any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _is_valid_server_host(host: Optional[str]) -> bool:
    if not host or _has_control_or_whitespace(host):
        return False
    if any(ch in host for ch in "@/\\?#"):
        return False
    if "[" in host or "]" in host:
        if not (host.startswith("[") and host.endswith("]")):
            return False
        try:
            ipaddress.IPv6Address(host[1:-1])
        except ValueError:
            return False
    return True


def _is_valid_server_port(port: Optional[int]) -> bool:
    return port is None or (1 <= port <= 65535)


def _is_valid_server_database(db_name: Optional[str]) -> bool:
    if not db_name or _has_control_or_whitespace(db_name):
        return False
    if any(ch in db_name for ch in "#?"):
        return False
    return True


def _redact_query_params(query: dict) -> dict:
    sanitized: dict = {}
    for key, val in query.items():
        if key.lower() in SAFE_DISPLAY_QUERY_KEYS:
            sanitized[key] = val
        elif isinstance(val, tuple):
            sanitized[key] = tuple("REDACTED" for _ in val)
        else:
            sanitized[key] = "REDACTED"
    return sanitized


def _validate_raw_server_authority(normalized_url: str) -> bool:
    """Reject unencoded '@', malformed bracketed IPv6 literals, and invalid ports before make_url strips brackets."""
    try:
        split = urlsplit(normalized_url)
    except ValueError:
        return False
    netloc = split.netloc
    if not netloc or _has_control_or_whitespace(netloc):
        return False
    if netloc.count("@") > 1:
        return False
    hostport = netloc.rsplit("@", 1)[-1]
    if not hostport:
        return False
    if "[" in hostport or "]" in hostport:
        if not hostport.startswith("["):
            return False
        close_idx = hostport.find("]")
        if close_idx == -1:
            return False
        ipv6_literal = hostport[1:close_idx]
        remainder = hostport[close_idx + 1 :]
        if "[" in ipv6_literal or "]" in ipv6_literal:
            return False
        try:
            ipaddress.IPv6Address(ipv6_literal)
        except ValueError:
            return False
        if remainder and not (remainder.startswith(":") and remainder[1:].isdigit()):
            return False
    if split.fragment:
        return False
    return True


def format_safe_database_target(
    raw_url: str,
    *,
    resolved_sqlite_path: Optional[Path] = None,
) -> str:
    """
    Format a database target for operator display.
    - SQLite: resolved absolute filesystem path.
    - PostgreSQL: username preserved, password masked as '***', non-allowlisted query values REDACTED.
    - Unsupported/malformed URLs: '<redacted>'.
    """
    if resolved_sqlite_path is not None:
        return f"sqlite:///{resolved_sqlite_path.resolve().as_posix()}"

    if not isinstance(raw_url, str) or not raw_url.strip():
        return "<redacted>"

    normalized = _normalize_dsn_basic(raw_url)
    try:
        parsed = make_url(normalized)
    except (ArgumentError, ValueError, TypeError):
        return "<redacted>"
    except Exception:
        return "<redacted>"

    backend = parsed.get_backend_name()
    if not backend or not parsed.drivername:
        return "<redacted>"

    if backend == "sqlite":
        if parsed.query:
            return "<redacted>"
        db_name = parsed.database
        if not db_name:
            return "<redacted>"
        if db_name == ":memory:":
            return "sqlite:///:memory:"
        if db_name.strip().lower().startswith("file:"):
            return "<redacted>"
        return f"sqlite:///{Path(db_name).resolve().as_posix()}"

    if (
        backend not in ALLOWED_SERVER_BACKENDS
        or not _validate_raw_server_authority(normalized)
        or not _is_valid_server_host(parsed.host)
        or not _is_valid_server_port(parsed.port)
        or not _is_valid_server_database(parsed.database)
    ):
        return "<redacted>"

    display_url = parsed.set(query=_redact_query_params(dict(parsed.query))) if parsed.query else parsed
    return display_url.render_as_string(hide_password=True)


def resolve_target_database_url(
    *,
    sqlite_path: Optional[Path],
    database_url: Optional[str],
    demo_mode: bool,
) -> ResolvedTarget:
    """Resolve and strictly validate the explicit database target without env fallback."""
    if (sqlite_path is None) == (database_url is None):
        raise BootstrapError("Exactly one of --sqlite-path or --database-url must be provided.")

    if sqlite_path is not None:
        raw_text = str(sqlite_path).strip()
        if not raw_text or raw_text == ":memory:":
            raise BootstrapError("Invalid --sqlite-path target.")
        try:
            resolved = sqlite_path.resolve()
        except OSError as exc:
            raise BootstrapError(f"Invalid --sqlite-path target ({type(exc).__name__}).") from exc
        if not resolved.exists():
            raise BootstrapError(
                f"SQLite database file does not exist: {resolved.as_posix()} "
                "(bootstrap never creates a new database file)."
            )
        if not resolved.is_file():
            raise BootstrapError(
                f"SQLite target path is not a regular file: {resolved.as_posix()}"
            )
        if demo_mode and _is_production_sqlite_target(sqlite_path, resolved):
            raise BootstrapError(
                "Refusing to target production database 'campus_fix.db' while CAMPUS_FIX_DEMO=1."
            )
        return ResolvedTarget(
            sqlalchemy_url=URL.create("sqlite", database=str(resolved)),
            display_target=format_safe_database_target("", resolved_sqlite_path=resolved),
            is_sqlite=True,
            sqlite_path=resolved,
            is_demo_db=resolved.name.lower() == "campus_fix_demo.db",
        )

    if database_url is None:
        raise BootstrapError("Exactly one of --sqlite-path or --database-url must be provided.")
    from .config import normalize_database_url

    normalized = normalize_database_url(database_url)
    if not normalized:
        raise BootstrapError("Invalid database URL (<redacted>).")

    try:
        parsed = make_url(normalized)
    except Exception as exc:
        raise BootstrapError("Invalid database URL (<redacted>).") from exc

    backend = parsed.get_backend_name()
    if not backend or not parsed.drivername:
        raise BootstrapError("Invalid database URL (<redacted>).")

    if backend == "sqlite":
        if parsed.query:
            raise BootstrapError(
                "SQLite URI query parameters are not permitted in --database-url; use --sqlite-path."
            )
        db_name = parsed.database
        if not db_name or db_name == ":memory:" or db_name.strip().lower().startswith("file:"):
            raise BootstrapError(
                "In-memory or URI SQLite targets are not permitted; provide an existing file path."
            )
        raw_sqlite_path = Path(db_name)
        try:
            resolved = raw_sqlite_path.resolve()
        except OSError as exc:
            raise BootstrapError(f"Invalid SQLite database target ({type(exc).__name__}).") from exc
        if not resolved.exists():
            raise BootstrapError(
                f"SQLite database file does not exist: {resolved.as_posix()} "
                "(bootstrap never creates a new database file)."
            )
        if not resolved.is_file():
            raise BootstrapError(
                f"SQLite target path is not a regular file: {resolved.as_posix()}"
            )
        if demo_mode and _is_production_sqlite_target(raw_sqlite_path, resolved):
            raise BootstrapError(
                "Refusing to target production database 'campus_fix.db' while CAMPUS_FIX_DEMO=1."
            )
        return ResolvedTarget(
            sqlalchemy_url=URL.create("sqlite", database=str(resolved)),
            display_target=format_safe_database_target("", resolved_sqlite_path=resolved),
            is_sqlite=True,
            sqlite_path=resolved,
            is_demo_db=resolved.name.lower() == "campus_fix_demo.db",
        )

    if backend not in ALLOWED_SERVER_BACKENDS:
        raise BootstrapError(
            "Unsupported database dialect (<redacted>). Only SQLite and PostgreSQL are supported."
        )

    if (
        not _validate_raw_server_authority(normalized)
        or not _is_valid_server_host(parsed.host)
        or not _is_valid_server_port(parsed.port)
        or not _is_valid_server_database(parsed.database)
    ):
        raise BootstrapError("Invalid database URL (<redacted>).")

    if demo_mode and parsed.database.strip().lower() == "campus_fix.db":
        raise BootstrapError(
            "Refusing to target production database 'campus_fix.db' while CAMPUS_FIX_DEMO=1."
        )

    return ResolvedTarget(
        sqlalchemy_url=parsed,
        display_target=format_safe_database_target(normalized),
        is_sqlite=False,
        sqlite_path=None,
        is_demo_db=False,
    )


def _format_validation_errors(exc: ValidationError) -> str:
    """Return field-level Pydantic error messages without echoing raw input values."""
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(segment) for segment in err.get("loc", ())) or "input"
        msg = str(err.get("msg", "Invalid value"))
        parts.append(f"{loc}: {msg}")
    return "; ".join(parts) if parts else "Invalid input."


def _validate_single_revision(rows: list[tuple]) -> str:
    if len(rows) != 1:
        raise BootstrapError(
            f"Expected exactly one alembic_version row matching '{EXPECTED_BOOTSTRAP_REVISION}', "
            f"found {len(rows)}."
        )
    current_rev = str(rows[0][0])
    if current_rev != EXPECTED_BOOTSTRAP_REVISION:
        raise BootstrapError(
            f"Database Alembic revision '{current_rev}' does not match required revision "
            f"'{EXPECTED_BOOTSTRAP_REVISION}'. Run 'alembic upgrade head' first."
        )
    return current_rev


def _verify_single_revision_in_session(session: Session) -> None:
    """Re-verify exact Alembic revision inside the write transaction to reduce TOCTOU risk."""
    rev_rows = session.execute(text("SELECT version_num FROM alembic_version")).fetchall()
    _validate_single_revision(list(rev_rows))


def verify_target_revision_and_schema(
    target: ResolvedTarget,
    *,
    department_code: Optional[str] = None,
) -> tuple[str, Optional[str]]:
    """
    Verify required tables, integrity (SQLite), exact Alembic revision 0006_seed_official_departments,
    and optional department existence strictly via read-only inspection before writing.
    Returns (verified_revision, department_display_or_none).
    """
    from .migration_preflight import get_expected_alembic_head

    expected_head, _ = get_expected_alembic_head()
    if expected_head != EXPECTED_BOOTSTRAP_REVISION:
        raise BootstrapError(
            f"Expected Alembic head '{EXPECTED_BOOTSTRAP_REVISION}', found '{expected_head}'."
        )

    dept_display: Optional[str] = None

    if target.is_sqlite:
        if target.sqlite_path is None:
            raise BootstrapError("SQLite target path is missing.")
        encoded_path = quote(target.sqlite_path.as_posix(), safe="/:")
        uri = f"file:{encoded_path}?mode=ro&uri=true"
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(uri, uri=True)
            integrity_row = conn.execute("PRAGMA integrity_check").fetchone()
            integrity = str(integrity_row[0]) if integrity_row else "unknown"
            if integrity != "ok":
                raise BootstrapError(f"SQLite integrity check failed ({integrity}).")

            tables = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
            missing = [t for t in REQUIRED_TABLES if t not in tables]
            if missing:
                raise BootstrapError(
                    f"Database schema is not initialized (missing tables: {', '.join(missing)}). "
                    "Run 'alembic upgrade head' first."
                )

            rev_rows = conn.execute("SELECT version_num FROM alembic_version").fetchall()
            verified_rev = _validate_single_revision(rev_rows)

            if department_code is not None:
                dept_row = conn.execute(
                    "SELECT code, name FROM departments WHERE UPPER(code) = ?",
                    (department_code,),
                ).fetchone()
                if dept_row is None:
                    raise BootstrapError(
                        f"Department code '{department_code}' does not exist. "
                        "Create it first with 'create-department'."
                    )
                dept_display = f"{dept_row[0]} — {dept_row[1]}"

            return verified_rev, dept_display
        except BootstrapError:
            raise
        except sqlite3.Error as exc:
            raise BootstrapError(
                f"SQLite read-only preflight failed ({type(exc).__name__}) for {target.display_target}."
            ) from exc
        finally:
            if conn is not None:
                conn.close()

    preflight_engine = create_engine(target.sqlalchemy_url, poolclass=NullPool, pool_pre_ping=True)
    try:
        with preflight_engine.connect() as conn:
            try:
                if preflight_engine.dialect.name == "postgresql":
                    conn.execute(text("SET TRANSACTION READ ONLY"))
                tables = set(inspect(conn).get_table_names())
                missing = [t for t in REQUIRED_TABLES if t not in tables]
                if missing:
                    raise BootstrapError(
                        f"Database schema is not initialized (missing tables: {', '.join(missing)}). "
                        "Run 'alembic upgrade head' first."
                    )
                rev_rows = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
                verified_rev = _validate_single_revision(list(rev_rows))

                if department_code is not None:
                    dept_row = conn.execute(
                        text("SELECT code, name FROM departments WHERE UPPER(code) = :code"),
                        {"code": department_code},
                    ).fetchone()
                    if dept_row is None:
                        raise BootstrapError(
                            f"Department code '{department_code}' does not exist. "
                            "Create it first with 'create-department'."
                        )
                    dept_display = f"{dept_row[0]} — {dept_row[1]}"

                return verified_rev, dept_display
            finally:
                conn.rollback()
    except BootstrapError:
        raise
    except SQLAlchemyError as exc:
        raise BootstrapError(
            f"Database read-only preflight failed ({type(exc).__name__}) for {target.display_target}."
        ) from exc
    finally:
        preflight_engine.dispose()


def _validate_admin_inputs(
    *,
    full_name: str,
    email: str,
    department_code: Optional[str],
    designation: Optional[str],
    phone_number: Optional[str],
) -> tuple[dict, Optional[str]]:
    from .schemas.auth import AdminUserCreate

    normalized_dept_code: Optional[str] = None
    if department_code is not None:
        cleaned_code = department_code.strip().upper()
        if not cleaned_code:
            raise BootstrapError("department_code must not be blank.")
        if len(cleaned_code) > 20:
            raise BootstrapError("department_code must not exceed 20 characters.")
        normalized_dept_code = cleaned_code

    # Use a fixed non-secret placeholder strictly to reuse AdminUserCreate's non-password validators
    # before prompting for the real password via getpass.
    try:
        validated = AdminUserCreate(
            full_name=full_name,
            email=email,
            password="Placeholder-Validation-Only",
            role="ADMIN",
            academic_department_id=None,
            trade_specialty=None,
            designation=designation,
            phone_number=phone_number,
        )
    except ValidationError as exc:
        raise BootstrapError(f"Invalid admin input: {_format_validation_errors(exc)}") from exc

    return (
        {
            "full_name": validated.full_name,
            "email": validated.email,
            "designation": validated.designation,
            "phone_number": validated.phone_number,
            "role": "ADMIN",
        },
        normalized_dept_code,
    )


def _validate_department_inputs(
    *,
    name: str,
    code: str,
    building_name: str,
    description: Optional[str],
) -> dict:
    from .schemas.department import DepartmentCreate

    try:
        validated = DepartmentCreate(
            name=name,
            code=code,
            building_name=building_name,
            description=description,
        )
    except ValidationError as exc:
        raise BootstrapError(f"Invalid department input: {_format_validation_errors(exc)}") from exc

    return {
        "name": validated.name,
        "code": validated.code,
        "building_name": validated.building_name,
        "description": validated.description,
    }


def prompt_confirmation(summary_lines: list[str]) -> bool:
    """Display the pre-write summary and require explicit interactive [y/N] confirmation."""
    for line in summary_lines:
        print(line)
    try:
        answer = input("Proceed? [y/N]: ")
    except (EOFError, KeyboardInterrupt) as exc:
        raise UserAbortedError("Aborted by operator. No changes were made.") from exc
    return answer.strip().lower() in ("y", "yes")


def prompt_admin_password() -> str:
    """Collect and confirm admin password via hidden getpass prompts only."""
    from .schemas.auth import validate_password_policy

    try:
        password = getpass.getpass("Admin password: ")
        confirmation = getpass.getpass("Confirm admin password: ")
    except (EOFError, KeyboardInterrupt) as exc:
        raise UserAbortedError("Aborted by operator. No changes were made.") from exc

    if not secrets.compare_digest(password, confirmation):
        raise UserAbortedError("Passwords do not match. No changes were made.")

    try:
        return validate_password_policy(password)
    except ValueError as exc:
        raise BootstrapError(f"Invalid password: {exc}") from exc


def create_admin_account(
    target: ResolvedTarget,
    *,
    full_name: str,
    email: str,
    hashed_password: str,
    department_code: Optional[str] = None,
    designation: Optional[str] = None,
    phone_number: Optional[str] = None,
) -> dict:
    """Insert a single ADMIN user in one transaction; refuses duplicates and never escalates."""
    from .database import _build_engine_kwargs
    from .models.department import Department
    from .models.user import User

    engine_kwargs = _build_engine_kwargs("sqlite" if target.is_sqlite else target.sqlalchemy_url.drivername)
    target_engine = create_engine(target.sqlalchemy_url, **engine_kwargs)
    session = Session(bind=target_engine)
    try:
        _verify_single_revision_in_session(session)

        dept_id: Optional[int] = None
        if department_code is not None:
            dept = (
                session.query(Department)
                .filter(func.upper(Department.code) == department_code)
                .first()
            )
            if dept is None:
                session.rollback()
                raise BootstrapError(
                    f"Department code '{department_code}' does not exist. Transaction rolled back."
                )
            dept_id = dept.id

        existing = session.query(User.id).filter(func.lower(User.email) == email).first()
        if existing is not None:
            session.rollback()
            raise BootstrapError(
                "Refusing to create admin: a user with this email already exists. "
                "Existing accounts are never overwritten or elevated."
            )

        user = User(
            full_name=full_name,
            email=email,
            hashed_password=hashed_password,
            role="ADMIN",
            academic_department_id=dept_id,
            trade_specialty=None,
            designation=designation,
            phone_number=phone_number,
        )
        session.add(user)
        session.commit()
        session.refresh(user)
        return {
            "id": user.id,
            "email": user.email,
            "role": user.role,
            "academic_department_id": user.academic_department_id,
        }
    except BootstrapError:
        session.rollback()
        raise
    except IntegrityError as exc:
        session.rollback()
        raise BootstrapError(
            "Database constraint violation: user already exists or references an invalid department. "
            "Transaction rolled back."
        ) from exc
    except SQLAlchemyError as exc:
        session.rollback()
        raise BootstrapError(
            f"Database error while creating admin ({type(exc).__name__}). Transaction rolled back."
        ) from exc
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()
        target_engine.dispose()


def create_department_record(
    target: ResolvedTarget,
    *,
    name: str,
    code: str,
    building_name: str,
    description: Optional[str] = None,
) -> dict:
    """Insert a single Department row in one transaction; refuses duplicate codes."""
    from .database import _build_engine_kwargs
    from .models.department import Department

    engine_kwargs = _build_engine_kwargs("sqlite" if target.is_sqlite else target.sqlalchemy_url.drivername)
    target_engine = create_engine(target.sqlalchemy_url, **engine_kwargs)
    session = Session(bind=target_engine)
    try:
        _verify_single_revision_in_session(session)

        existing = session.query(Department.id).filter(func.upper(Department.code) == code).first()
        if existing is not None:
            session.rollback()
            raise BootstrapError(
                f"Refusing to create department: code '{code}' already exists. "
                "Existing departments are never modified."
            )

        dept = Department(
            name=name,
            code=code,
            building_name=building_name,
            description=description,
        )
        session.add(dept)
        session.commit()
        session.refresh(dept)
        return {
            "id": dept.id,
            "code": dept.code,
            "name": dept.name,
            "building_name": dept.building_name,
        }
    except BootstrapError:
        session.rollback()
        raise
    except IntegrityError as exc:
        session.rollback()
        raise BootstrapError(
            f"Database constraint violation: department code '{code}' already exists or violates constraints. "
            "Transaction rolled back."
        ) from exc
    except SQLAlchemyError as exc:
        session.rollback()
        raise BootstrapError(
            f"Database error while creating department ({type(exc).__name__}). Transaction rolled back."
        ) from exc
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()
        target_engine.dispose()


def _add_target_arguments(subparser: argparse.ArgumentParser) -> None:
    target_group = subparser.add_mutually_exclusive_group(required=True)
    target_group.add_argument(
        "--sqlite-path",
        type=Path,
        default=None,
        help="Path to an existing SQLite database file (never created if missing).",
    )
    target_group.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="Explicit SQLAlchemy database URL (e.g., postgresql+psycopg://user@host:5432/db).",
    )


class _SafeArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that omits supplied argument values from stderr to prevent secret echoes."""

    def error(self, message: str) -> None:
        lowered = message.lower()
        if "unrecognized arguments:" in lowered:
            prefix = message.split("unrecognized arguments:", 1)[0]
            sanitized = f"{prefix}unrecognized arguments (values omitted for safety)"
        elif "invalid choice:" in lowered:
            sanitized = (
                "argument command: invalid choice (value omitted; "
                "choose from create-admin, create-department)"
            )
        elif "ambiguous option:" in lowered:
            sanitized = "ambiguous option (value omitted for safety)"
        elif (
            "the following arguments are required:" in lowered
            or "expected one argument" in lowered
            or "not allowed with argument" in lowered
            or "one of the arguments" in lowered
            or message.startswith("Passwords are never accepted via CLI arguments")
        ):
            sanitized = message
        else:
            sanitized = "invalid CLI arguments (values omitted for safety)"
        super().error(sanitized)


def _reject_password_cli_args(
    argv: Optional[list[str]],
    parser: argparse.ArgumentParser,
) -> None:
    tokens = sys.argv[1:] if argv is None else argv
    for token in tokens:
        if token == "--":
            break
        if (
            token in ("--password", "-p")
            or token.startswith("--password=")
            or token.startswith("-p=")
            or (token.startswith("-p") and len(token) > 2)
        ):
            parser.error(
                "Passwords are never accepted via CLI arguments; use the interactive getpass prompt."
            )


def build_parser() -> argparse.ArgumentParser:
    parser = _SafeArgumentParser(
        prog="python -m app.bootstrap",
        description="CampusFix manual bootstrap CLI for creating the first ADMIN user or a department.",
        allow_abbrev=False,
    )
    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
        parser_class=_SafeArgumentParser,
    )

    admin_parser = subparsers.add_parser(
        "create-admin",
        help="Create a new ADMIN user (password is always entered via hidden getpass prompt).",
        allow_abbrev=False,
    )
    _add_target_arguments(admin_parser)
    admin_parser.add_argument("--full-name", required=True, help="Administrator full name (1-100 chars).")
    admin_parser.add_argument("--email", required=True, help="Administrator email address.")
    admin_parser.add_argument("--department-code", default=None, help="Optional existing department code.")
    admin_parser.add_argument("--designation", default=None, help="Optional designation (max 100 chars).")
    admin_parser.add_argument("--phone-number", default=None, help="Optional phone number (max 20 chars).")

    dept_parser = subparsers.add_parser(
        "create-department",
        help="Create a new academic department.",
        allow_abbrev=False,
    )
    _add_target_arguments(dept_parser)
    dept_parser.add_argument("--name", required=True, help="Department name (1-100 chars).")
    dept_parser.add_argument("--code", required=True, help="Unique department code (1-20 chars, uppercased).")
    dept_parser.add_argument("--building-name", required=True, help="Building name (1-100 chars).")
    dept_parser.add_argument("--description", default=None, help="Optional description (max 255 chars).")

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    _reject_password_cli_args(argv, parser)
    args = parser.parse_args(argv)

    # Load app.config only after CLI parsing so --help works without SECRET_KEY.
    try:
        from .config import is_demo_mode_enabled
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as exc:
        print(f"ERROR: Unexpected failure ({type(exc).__name__}). No changes were committed.", file=sys.stderr)
        return EXIT_ERROR

    try:
        target = resolve_target_database_url(
            sqlite_path=args.sqlite_path,
            database_url=args.database_url,
            demo_mode=is_demo_mode_enabled(),
        )

        if args.command == "create-admin":
            admin_data, dept_code = _validate_admin_inputs(
                full_name=args.full_name,
                email=args.email,
                department_code=args.department_code,
                designation=args.designation,
                phone_number=args.phone_number,
            )
            verified_rev, dept_display = verify_target_revision_and_schema(
                target,
                department_code=dept_code,
            )

            summary = [
                "CampusFix Bootstrap Summary",
                "---------------------------",
                "Operation       : create-admin",
                f"Target database : {target.display_target}",
                f"Alembic revision: {verified_rev}",
                "Role            : ADMIN",
                f"Full name       : {admin_data['full_name']}",
                f"Email           : {admin_data['email']}",
                f"Department      : {dept_display or '<none>'}",
                f"Designation     : {admin_data['designation'] or '<none>'}",
                f"Phone number    : {admin_data['phone_number'] or '<none>'}",
            ]
            if target.is_demo_db:
                summary.append(
                    "WARNING         : Target database is campus_fix_demo.db (local demo sample database)."
                )

            if not prompt_confirmation(summary):
                print("Aborted by operator. No changes were made.", file=sys.stderr)
                return EXIT_ABORT

            password = prompt_admin_password()
            from .services.auth_service import hash_password

            password_hash = hash_password(password)
            # Drops the local reference only; immutable Python strings are not zeroized in memory.
            del password

            created = create_admin_account(
                target,
                full_name=admin_data["full_name"],
                email=admin_data["email"],
                hashed_password=password_hash,
                department_code=dept_code,
                designation=admin_data["designation"],
                phone_number=admin_data["phone_number"],
            )
            print(
                f"Created ADMIN user id={created['id']} email={created['email']} "
                f"department_id={created['academic_department_id']}"
            )
            return EXIT_OK

        if args.command == "create-department":
            dept_data = _validate_department_inputs(
                name=args.name,
                code=args.code,
                building_name=args.building_name,
                description=args.description,
            )
            verified_rev, _ = verify_target_revision_and_schema(target)

            summary = [
                "CampusFix Bootstrap Summary",
                "---------------------------",
                "Operation       : create-department",
                f"Target database : {target.display_target}",
                f"Alembic revision: {verified_rev}",
                f"Name            : {dept_data['name']}",
                f"Code            : {dept_data['code']}",
                f"Building        : {dept_data['building_name']}",
                f"Description     : {dept_data['description'] or '<none>'}",
            ]
            if target.is_demo_db:
                summary.append(
                    "WARNING         : Target database is campus_fix_demo.db (local demo sample database)."
                )

            if not prompt_confirmation(summary):
                print("Aborted by operator. No changes were made.", file=sys.stderr)
                return EXIT_ABORT

            created = create_department_record(
                target,
                name=dept_data["name"],
                code=dept_data["code"],
                building_name=dept_data["building_name"],
                description=dept_data["description"],
            )
            print(
                f"Created department id={created['id']} code={created['code']} "
                f"name={created['name']}"
            )
            return EXIT_OK

        raise BootstrapError("Unsupported bootstrap command.")
    except UserAbortedError as exc:
        print(f"ABORTED: {exc}", file=sys.stderr)
        return EXIT_ABORT
    except BootstrapError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as exc:
        print(
            f"ERROR: Unexpected failure ({type(exc).__name__}). No changes were committed.",
            file=sys.stderr,
        )
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
