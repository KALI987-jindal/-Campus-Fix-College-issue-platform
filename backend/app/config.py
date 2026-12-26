import ipaddress
import os
from pathlib import Path
from urllib.parse import urlparse

# Base Paths
BASE_DIR = Path(__file__).resolve().parent.parent


def resolve_upload_dir(base_dir: Path = BASE_DIR) -> Path:
    """Resolve persistent upload storage directory from UPLOAD_DIR env var or default backend/uploads."""
    raw = (os.getenv("UPLOAD_DIR") or "").strip()
    target = Path(raw).expanduser() if raw else (base_dir / "uploads")
    target.mkdir(parents=True, exist_ok=True)
    return target


UPLOAD_DIR = resolve_upload_dir(BASE_DIR)


def normalize_database_url(raw_url: str) -> str:
    """Normalize legacy postgres:// DSNs emitted by some PaaS hosts for SQLAlchemy 2.0 compatibility."""
    cleaned = (raw_url or "").strip()
    if cleaned.startswith("postgres://"):
        return "postgresql://" + cleaned[len("postgres://"):]
    return cleaned


def is_api_docs_enabled() -> bool:
    """Expose /docs, /redoc, and /openapi.json only when explicitly enabled or outside ENVIRONMENT=production."""
    raw = os.getenv("ENABLE_API_DOCS")
    if raw is not None and raw.strip():
        return _parse_bool_env("ENABLE_API_DOCS", False)
    env_name = (os.getenv("ENVIRONMENT") or "").strip().lower()
    if env_name in ("production", "prod"):
        return False
    return True

# Demo Mode & Registration Policy Configuration
def is_demo_mode_enabled() -> bool:
    return os.getenv("CAMPUS_FIX_DEMO", "").strip().lower() in ("1", "true", "yes")


IS_DEMO_MODE = is_demo_mode_enabled()


def is_public_demo_mode_enabled() -> bool:
    """
    Enable isolated hosted public demo sandbox strictly via explicit opt-in
    PUBLIC_DEMO_MODE=true/1/yes/on. Defaults to False and is mutually exclusive
    with CAMPUS_FIX_DEMO=1 and ENVIRONMENT=production.
    """
    return _parse_bool_env("PUBLIC_DEMO_MODE", False)


# Only exact approved HTTPS frontend proxy origins may talk to an isolated PUBLIC_DEMO_MODE backend
# through a same-origin rewrite (e.g., Netlify /demo-api/* -> Render demo service).
APPROVED_PUBLIC_DEMO_PROXY_ORIGINS = frozenset({"https://campusfix-kali.netlify.app"})


def _normalize_exact_https_proxy_origin(raw_origin: str) -> str | None:
    if not isinstance(raw_origin, str):
        return None
    cleaned = raw_origin.strip()
    if cleaned.endswith("/"):
        cleaned = cleaned[:-1]
    if not cleaned or "*" in cleaned or ";" in cleaned or "," in cleaned:
        return None
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme != "https":
        return None
    if not parsed.netloc or "@" in parsed.netloc or parsed.username is not None or parsed.password is not None:
        return None
    if parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment:
        return None
    if ":" in parsed.netloc or parsed.port is not None:
        return None
    normalized = f"https://{parsed.netloc.lower()}"
    if normalized not in APPROVED_PUBLIC_DEMO_PROXY_ORIGINS:
        return None
    return normalized


def get_public_demo_allowed_proxy_origins() -> set[str]:
    """
    Return exact approved HTTPS proxy origins permitted strictly when PUBLIC_DEMO_MODE=true.
    Always returns an empty set outside isolated public demo mode (ignored in production and local modes).
    """
    if not is_public_demo_mode_enabled():
        return set()
    raw = os.getenv("PUBLIC_DEMO_ALLOWED_PROXY_ORIGINS")
    if not raw or not raw.strip():
        return set()
    allowed: set[str] = set()
    for item in raw.split(","):
        normalized = _normalize_exact_https_proxy_origin(item)
        if normalized:
            allowed.add(normalized)
    return allowed


def _contains_production_sqlite_filename(raw_db_name: str) -> bool:
    candidate = Path(raw_db_name)
    paths_to_check = [candidate]
    try:
        paths_to_check.append(candidate.resolve(strict=False))
    except OSError:
        pass
    for path_obj in paths_to_check:
        if any(part.lower() == "campus_fix.db" for part in path_obj.parts):
            return True
    return False


def validate_public_demo_configuration() -> None:
    """
    Fail closed if PUBLIC_DEMO_MODE is enabled with any unsafe, production,
    PostgreSQL, Redis, wildcard-host, or weak-secret configuration.
    """
    if not is_public_demo_mode_enabled():
        return

    if is_demo_mode_enabled():
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE and CAMPUS_FIX_DEMO cannot be enabled simultaneously."
        )

    env_name = (os.getenv("ENVIRONMENT") or "").strip().lower()
    if not env_name or env_name in ("production", "prod"):
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE requires an explicit non-production ENVIRONMENT (e.g., 'demo')."
        )

    if is_staff_self_registration_enabled():
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: ALLOW_STAFF_SELF_REGISTRATION must be disabled in PUBLIC_DEMO_MODE."
        )

    if is_non_browser_bearer_token_enabled():
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: ALLOW_NON_BROWSER_BEARER_TOKEN must be disabled in PUBLIC_DEMO_MODE."
        )

    raw_secret = os.getenv("SECRET_KEY") or ""
    if len(raw_secret.encode("utf-8")) < 32:
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE requires SECRET_KEY of at least 32 bytes."
        )

    raw_db_url = (os.getenv("DATABASE_URL") or "").strip()
    if not raw_db_url:
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE requires an explicit SQLite DATABASE_URL (no default fallback)."
        )

    from sqlalchemy.engine import make_url

    normalized_db_url = normalize_database_url(raw_db_url)
    try:
        parsed_db_url = make_url(normalized_db_url)
    except Exception as exc:
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE received an invalid DATABASE_URL."
        ) from exc

    if parsed_db_url.get_backend_name() != "sqlite":
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE supports SQLite databases only (PostgreSQL and other server DBs are forbidden)."
        )

    if parsed_db_url.query:
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE rejects SQLite URI query parameters in DATABASE_URL."
        )

    db_name = (parsed_db_url.database or "").strip()
    if not db_name or db_name == ":memory:" or db_name.lower().startswith("file:"):
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE requires an isolated file-backed SQLite database."
        )

    if _contains_production_sqlite_filename(db_name):
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE cannot target production database 'campus_fix.db'."
        )

    if get_redis_url():
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE must not configure REDIS_URL (production Redis isolation)."
        )

    if get_rate_limit_backend_mode() == "redis":
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE cannot use RATE_LIMIT_BACKEND=redis."
        )

    raw_allowed_hosts = os.getenv("ALLOWED_HOSTS") or ""
    if not raw_allowed_hosts.strip():
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE requires explicit ALLOWED_HOSTS."
        )
    if "*" in raw_allowed_hosts:
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE rejects wildcard entries in ALLOWED_HOSTS."
        )
    allowed_hosts = get_allowed_hosts()
    if not allowed_hosts:
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE requires at least one valid host in ALLOWED_HOSTS."
        )

    raw_cors = os.getenv("CORS_ALLOWED_ORIGINS") or ""
    if not raw_cors.strip():
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE requires non-empty exact CORS_ALLOWED_ORIGINS."
        )
    if "*" in raw_cors:
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE rejects wildcard entries in CORS_ALLOWED_ORIGINS."
        )
    raw_cors_items = [item for item in raw_cors.split(",")]
    normalized_cors_items: list[str] = []
    for raw_item in raw_cors_items:
        normalized = _normalize_valid_origin(raw_item)
        if not normalized:
            raise RuntimeError(
                "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE received invalid entry in CORS_ALLOWED_ORIGINS."
            )
        normalized_cors_items.append(normalized)
    for origin in normalized_cors_items:
        origin_host = (urlparse(origin).netloc or "").lower()
        if origin_host not in allowed_hosts:
            raise RuntimeError(
                "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE CORS_ALLOWED_ORIGINS must match ALLOWED_HOSTS (same-origin only)."
            )

    raw_samesite = (os.getenv("COOKIE_SAMESITE") or "lax").strip().lower()
    if raw_samesite != "lax" or get_cookie_samesite() != "lax":
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE requires COOKIE_SAMESITE=lax."
        )

    if not is_cookie_secure():
        raise RuntimeError(
            "CRITICAL SAFETY ERROR: PUBLIC_DEMO_MODE requires COOKIE_SECURE=1."
        )

    raw_proxy_origins = os.getenv("PUBLIC_DEMO_ALLOWED_PROXY_ORIGINS")
    if raw_proxy_origins is not None and raw_proxy_origins.strip():
        for raw_item in raw_proxy_origins.split(","):
            if _normalize_exact_https_proxy_origin(raw_item) is None:
                raise RuntimeError(
                    "CRITICAL SAFETY ERROR: PUBLIC_DEMO_ALLOWED_PROXY_ORIGINS contains an invalid, "
                    "non-HTTPS, wildcard, port-bearing, subdomain, or unapproved origin."
                )


def is_staff_self_registration_enabled() -> bool:
    """
    Allow TEACHER/TECHNICIAN self-registration only when explicitly opted in via
    ALLOW_STAFF_SELF_REGISTRATION or when running in CAMPUS_FIX_DEMO mode.
    Missing configuration fails safely to False (STUDENT-only public registration).
    """
    raw = os.getenv("ALLOW_STAFF_SELF_REGISTRATION")
    if raw is not None:
        return raw.strip().lower() in ("1", "true", "yes")
    return is_demo_mode_enabled()


ALLOW_STAFF_SELF_REGISTRATION = is_staff_self_registration_enabled()

LOCAL_DEV_CORS_ORIGINS = [
    "http://127.0.0.1:5500",
    "http://localhost:5500",
    "http://127.0.0.1:3000",
    "http://localhost:3000",
    "http://127.0.0.1:8000",
    "http://localhost:8000",
]


def _normalize_valid_origin(raw_origin: str) -> str | None:
    origin = raw_origin.strip().rstrip("/")
    if not origin or "*" in origin or ";" in origin or "," in origin or any(c.isspace() for c in origin):
        return None
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or "@" in parsed.netloc:
        return None
    if parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def get_cors_allowed_origins() -> list[str]:
    """
    Return explicit CORS allowlist.
    Production defaults fail closed ([]) when CORS_ALLOWED_ORIGINS is missing/invalid.
    Wildcards ('*') are never permitted.
    """
    raw = os.getenv("CORS_ALLOWED_ORIGINS")
    if raw is not None and raw.strip():
        valid: list[str] = []
        for item in raw.split(","):
            normalized = _normalize_valid_origin(item)
            if normalized and normalized not in valid:
                valid.append(normalized)
        return valid

    if raw is not None:
        return []

    if is_demo_mode_enabled():
        return list(LOCAL_DEV_CORS_ORIGINS)

    return []


def is_non_browser_bearer_token_enabled() -> bool:
    """
    Permit non-browser Bearer token issuance (/api/v1/auth/token) only when
    explicitly enabled via ALLOW_NON_BROWSER_BEARER_TOKEN. Fails closed by default.
    """
    raw = (os.getenv("ALLOW_NON_BROWSER_BEARER_TOKEN") or "").strip().lower()
    return raw in ("1", "true", "yes")


LOCAL_DEV_HOSTS = {"127.0.0.1", "localhost", "127.0.0.1:8000", "localhost:8000"}


def has_explicit_allowed_hosts() -> bool:
    return bool((os.getenv("ALLOWED_HOSTS") or "").strip())


def get_allowed_hosts() -> set[str]:
    """
    Return explicitly trusted Host / X-Forwarded-Host values.
    Production defaults fail closed (set()) when ALLOWED_HOSTS is unset/blank.
    Wildcards ('*') are never allowed.
    """
    raw = os.getenv("ALLOWED_HOSTS")
    if raw is not None and raw.strip():
        hosts: set[str] = set()
        for item in raw.split(","):
            candidate = item.strip().lower()
            if candidate and "*" not in candidate and "/" not in candidate and " " not in candidate:
                hosts.add(candidate)
        return hosts
    if raw is not None:
        return set()
    if is_demo_mode_enabled():
        return set(LOCAL_DEV_HOSTS)
    return set()


def get_trusted_proxy_ips() -> set[str]:
    raw = os.getenv("TRUSTED_PROXY_IPS", "")
    return {item.strip() for item in raw.split(",") if item.strip()}


def is_ip_trusted_proxy(raw_ip: str, trusted_proxies: set[str] | None = None) -> bool:
    """
    Match an IP or hostname against configured exact entries or IPv4/IPv6 CIDR ranges.
    Fails closed when TRUSTED_PROXY_IPS is empty or the candidate does not match.
    """
    cleaned = (raw_ip or "").strip()
    if not cleaned:
        return False
    configured = get_trusted_proxy_ips() if trusted_proxies is None else trusted_proxies
    if not configured:
        return False
    if cleaned in configured:
        return True
    try:
        peer_addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    for entry in configured:
        if "/" not in entry:
            continue
        try:
            if peer_addr in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False


def get_rate_limit_window_seconds(default: int = 60) -> int:
    raw = os.getenv("RATE_LIMIT_WINDOW_SECONDS", "")
    try:
        val = int(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def get_rate_limit_max(env_var: str, default: int) -> int:
    raw = os.getenv(env_var, "")
    try:
        val = int(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def get_rate_limit_max_buckets(default: int = 10000) -> int:
    return get_rate_limit_max("RATE_LIMIT_MAX_BUCKETS", default)


def _parse_bool_env(env_var: str, default: bool) -> bool:
    raw = os.getenv(env_var)
    if raw is None or not raw.strip():
        return default
    normalized = raw.strip().lower()
    if normalized in ("1", "true", "yes", "on"):
        return True
    if normalized in ("0", "false", "no", "off"):
        return False
    return default


def get_rate_limit_backend_mode() -> str:
    """
    Return configured rate limiter backend mode: 'memory', 'redis', or 'auto'.
    Raises ValueError for unsupported values to fail fast on misconfiguration.
    """
    raw = (os.getenv("RATE_LIMIT_BACKEND") or "auto").strip().lower()
    if raw not in ("memory", "redis", "auto"):
        raise ValueError(
            "Invalid RATE_LIMIT_BACKEND value. Expected one of: memory, redis, auto."
        )
    return raw


def get_redis_url() -> str | None:
    raw = (os.getenv("REDIS_URL") or "").strip()
    return raw or None


def sanitize_redis_url(redis_url: str | None) -> str:
    """Return Redis URL with username/password masked so credentials never leak in logs/errors."""
    if not redis_url:
        return ""
    try:
        parsed = urlparse(redis_url)
        if not parsed.scheme:
            return "<redacted>"
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port_part = f":{parsed.port}" if parsed.port else ""
        if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
            netloc = f"***:***@{host}{port_part}"
        else:
            netloc = f"{host}{port_part}"
        return f"{parsed.scheme}://{netloc}{parsed.path}"
    except Exception:
        return "<redacted>"


def is_rate_limit_fail_closed_auth() -> bool:
    """Fail closed (HTTP 503) on auth routes during Redis outages by default."""
    return _parse_bool_env("RATE_LIMIT_FAIL_CLOSED_AUTH", True)


def is_rate_limit_fail_closed_non_auth() -> bool:
    """Explicit failure policy for non-authentication routes during Redis outages (default fail-open)."""
    return _parse_bool_env("RATE_LIMIT_FAIL_CLOSED_NON_AUTH", False)


def get_redis_connect_timeout(default: float = 2.0) -> float:
    raw = (os.getenv("REDIS_SOCKET_CONNECT_TIMEOUT") or "").strip()
    try:
        val = float(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def get_redis_socket_timeout(default: float = 2.0) -> float:
    raw = (os.getenv("REDIS_SOCKET_TIMEOUT") or "").strip()
    try:
        val = float(raw)
        return val if val > 0 else default
    except ValueError:
        return default

# Database Configuration
def is_auto_create_db_schema_enabled() -> bool:
    """
    Allow Base.metadata.create_all() at application startup only when
    explicitly opted in via AUTO_CREATE_DB_SCHEMA=true/1/yes.
    Disabled by default in both production and demo modes so Alembic
    remains the single source of truth for schema changes.
    """
    return _parse_bool_env("AUTO_CREATE_DB_SCHEMA", False)


if IS_DEMO_MODE:
    DEMO_DB_PATH = BASE_DIR / "campus_fix_demo.db"
    resolved_override = os.getenv("DATABASE_URL", "")
    if "campus_fix.db" in resolved_override and "campus_fix_demo.db" not in resolved_override:
        raise RuntimeError("CRITICAL SAFETY ERROR: Demo mode cannot be configured to use permanent database 'campus_fix.db'!")
    DATABASE_URL = normalize_database_url(os.getenv("DATABASE_URL", f"sqlite:///{DEMO_DB_PATH}"))
else:
    DATABASE_URL = normalize_database_url(os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'campus_fix.db'}"))

# Security & JWT Configuration
# SECRET_KEY must be set in the environment (.env file).
# Copy .env.example to .env and set a long random value, e.g.:
#   python -c "import secrets; print(secrets.token_hex(32))"
def validate_secret_key(secret: str | None, *, demo_mode: bool) -> str:
    if not secret:
        raise RuntimeError(
            "SECRET_KEY environment variable is not set. "
            "Copy backend/.env.example to backend/.env and fill in a strong random secret. "
            "Generate one with: python -c \"import secrets; print(secrets.token_hex(32))\""
        )
    if not demo_mode and len(secret.encode("utf-8")) < 32:
        raise RuntimeError(
            "SECRET_KEY must be at least 32 bytes in production mode."
        )
    return secret


SECRET_KEY = os.environ.get("SECRET_KEY")
if not SECRET_KEY:
    raise RuntimeError(
        "SECRET_KEY environment variable is not set. "
        "Copy backend/.env.example to backend/.env and fill in a strong random secret. "
        "Generate one with: python -c \"import secrets; print(secrets.token_hex(32))\""
    )
SECRET_KEY = validate_secret_key(SECRET_KEY, demo_mode=IS_DEMO_MODE)
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24  # 24 hours

# Session Cookie & CSRF Configuration
SESSION_COOKIE_NAME = "campus_fix_session"
CSRF_COOKIE_NAME = "campus_fix_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"


def is_cookie_secure() -> bool:
    """
    Use Secure cookies by default in production HTTPS deployments.
    Allows local HTTP demo mode (CAMPUS_FIX_DEMO=1) to function without HTTPS
    unless COOKIE_SECURE is explicitly overridden.
    """
    raw = os.getenv("COOKIE_SECURE")
    if raw is not None and raw.strip() != "":
        return raw.strip().lower() in ("1", "true", "yes")
    return not is_demo_mode_enabled()


def get_cookie_samesite() -> str:
    raw = (os.getenv("COOKIE_SAMESITE") or "lax").strip().lower()
    if raw in ("lax", "strict", "none"):
        return raw
    return "lax"


def get_cookie_domain() -> str | None:
    raw = (os.getenv("COOKIE_DOMAIN") or "").strip()
    return raw or None


DEFAULT_CSP_REPORT_ONLY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' blob:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)
_LOCAL_NON_HSTS_HOSTS = {"", "localhost", "127.0.0.1", "::1", "testserver", "testclient"}


def is_security_headers_enabled() -> bool:
    """Enable HTTP security headers middleware by default across all environments."""
    return _parse_bool_env("SECURITY_HEADERS_ENABLED", True)


def get_csp_connect_src_origins() -> list[str]:
    """
    Return explicitly configured API origins permitted in CSP connect-src when
    frontend and backend are intentionally deployed on separate origins.
    Wildcards ('*') and invalid/malformed values are always rejected.
    """
    raw = os.getenv("CSP_CONNECT_SRC_ORIGINS")
    if not raw or not raw.strip():
        return []
    valid: list[str] = []
    for item in raw.split(","):
        normalized = _normalize_valid_origin(item)
        if normalized and normalized not in valid:
            valid.append(normalized)
    return valid


def build_default_csp_report_only_policy() -> str:
    """Build the default Report-Only CSP policy, preserving restrictive defaults."""
    connect_sources = ["'self'", *get_csp_connect_src_origins()]
    return (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' blob:; "
        f"connect-src {' '.join(connect_sources)}; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'"
    )


def get_csp_report_only_policy() -> str | None:
    """Return configured Content-Security-Policy-Report-Only policy, or None if explicitly disabled."""
    raw = os.getenv("CSP_REPORT_ONLY_POLICY")
    if raw is None or not raw.strip():
        return build_default_csp_report_only_policy()
    trimmed = raw.strip()
    if trimmed.lower() in ("off", "false", "disabled", "none"):
        return None
    return trimmed


def _extract_hostname_without_port(host: str) -> str:
    cleaned = (host or "").strip().lower()
    if not cleaned:
        return ""
    if cleaned.startswith("["):
        return cleaned.split("]", 1)[0].lstrip("[")
    return cleaned.split(":", 1)[0]


def should_apply_hsts(*, effective_scheme: str, effective_host: str) -> bool:
    """
    Emit Strict-Transport-Security only in non-demo HTTPS deployments for non-local hosts,
    respecting explicit HSTS_ENABLED=false overrides.
    """
    if is_demo_mode_enabled():
        return False

    raw = os.getenv("HSTS_ENABLED")
    if raw is not None and raw.strip():
        if not _parse_bool_env("HSTS_ENABLED", True):
            return False

    host_only = _extract_hostname_without_port(effective_host)
    if host_only in _LOCAL_NON_HSTS_HOSTS:
        return False

    return (effective_scheme or "").strip().lower() == "https"


def get_hsts_max_age(default: int = 31536000) -> int:
    return get_rate_limit_max("HSTS_MAX_AGE", default)


def is_sla_monitor_enabled() -> bool:
    """
    Enable legacy in-process FastAPI lifespan SLA monitoring only when explicitly
    opted in via SLA_MONITOR_ENABLED=true.
    Defaults to False in both web deployments and tests so multi-worker Uvicorn
    processes do not spawn duplicate SLA loops; prefer the dedicated standalone
    SLA worker (`python -m app.sla_worker`) with SLA_WORKER_ENABLED=true.
    """
    return _parse_bool_env("SLA_MONITOR_ENABLED", False)


def is_sla_worker_enabled() -> bool:
    """
    Explicit enablement flag for the dedicated standalone SLA worker process
    (`python -m app.sla_worker`). Defaults to False so worker startup is opt-in.
    """
    return _parse_bool_env("SLA_WORKER_ENABLED", False)


def get_sla_poll_interval_seconds(default: float = 60.0) -> float:
    """Return configured background SLA polling interval in seconds."""
    raw = (os.getenv("SLA_POLL_INTERVAL_SECONDS") or "").strip()
    try:
        val = float(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def is_serve_frontend_static_enabled() -> bool:
    """
    Serve allowlisted frontend/ HTML, CSS, JS, and favicon assets from FastAPI
    only when explicitly opted in via SERVE_FRONTEND_STATIC=true (e.g. single-origin
    Render deployment). Defaults to False so GET / continues returning API status JSON.
    """
    return _parse_bool_env("SERVE_FRONTEND_STATIC", False)
