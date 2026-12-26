from contextlib import asynccontextmanager
import ipaddress
import logging
import os
import re
import uuid
from pathlib import Path
from datetime import datetime
from urllib.parse import urlparse
from fastapi import FastAPI, UploadFile, File, Depends, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import or_, text
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import (
    BASE_DIR,
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    UPLOAD_DIR,
    get_allowed_hosts,
    get_cors_allowed_origins,
    get_csp_report_only_policy,
    get_hsts_max_age,
    get_public_demo_allowed_proxy_origins,
    get_trusted_proxy_ips,
    has_explicit_allowed_hosts,
    is_api_docs_enabled,
    is_auto_create_db_schema_enabled,
    is_public_demo_mode_enabled,
    is_security_headers_enabled,
    is_serve_frontend_static_enabled,
    is_sla_monitor_enabled,
    should_apply_hsts,
    validate_public_demo_configuration,
)
from .database import (
    Base,
    check_database_schema_readiness,
    engine,
    get_db,
    verify_database_schema_or_raise,
)
from . import models
from .models.interactions import ProofPhoto, UploadRecord
from .models.issue import Issue
from .models.user import User
from .routers import auth, departments, issues, staff, admin, suggestions, notifications
from .services.auth_service import (
    decode_access_token,
    get_current_user,
    is_token_revoked,
    verify_csrf_token,
)
from .services.rate_limit_service import (
    initialize_rate_limiter,
    shutdown_rate_limiter,
    upload_rate_limit,
)
from .services.scoping_service import apply_scoping_filter
from .services.sla_service import start_sla_worker, stop_sla_worker
from .services.observability_service import (
    REQUEST_ID_HEADER,
    app_logger,
    get_request_id,
    log_security_event,
    reset_request_id,
    resolve_request_id,
    set_request_id,
)
from .services.upload_service import (
    ALLOWED_EXTENSIONS,
    ALLOWED_UPLOAD_ROLES,
    MAX_UPLOAD_SIZE,
    UPLOAD_MEDIA_TYPES,
    persist_upload_with_metadata,
    resolve_safe_upload_path,
    save_validated_upload,
    validate_image_signature,
    validate_upload_content_type,
)

def prepare_database_on_startup(bind_engine=engine) -> dict:
    """
    Verify database schema readiness on startup without running Alembic automatically.
    Creates missing tables only when AUTO_CREATE_DB_SCHEMA is explicitly opted in.
    """
    if is_auto_create_db_schema_enabled():
        Base.metadata.create_all(bind=bind_engine)
        status = check_database_schema_readiness(bind_engine)
        return {**status, "auto_created": True}
    status = verify_database_schema_or_raise(bind_engine)
    return {**status, "auto_created": False}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if is_public_demo_mode_enabled():
        validate_public_demo_configuration()
    if not os.getenv("PYTEST_CURRENT_TEST"):
        prepare_database_on_startup(engine)
    initialize_rate_limiter()
    if is_sla_monitor_enabled() and not os.getenv("PYTEST_CURRENT_TEST"):
        app_logger.warning(
            "In-process SLA monitoring is enabled inside FastAPI lifespan (SLA_MONITOR_ENABLED=true); "
            "run only a single web worker or disable SLA_MONITOR_ENABLED and use the dedicated worker (python -m app.sla_worker)."
        )
    await start_sla_worker()
    try:
        yield
    finally:
        try:
            await stop_sla_worker()
        finally:
            shutdown_rate_limiter()


_DOCS_ENABLED = is_api_docs_enabled()

app = FastAPI(
    title="CampusFix API",
    description="Multi-Faculty College Issue Platform API — High Level Design Implementation",
    version="2.0.0",
    lifespan=lifespan,
    docs_url="/docs" if _DOCS_ENABLED else None,
    redoc_url="/redoc" if _DOCS_ENABLED else None,
    openapi_url="/openapi.json" if _DOCS_ENABLED else None,
)


_UNSAFE_HTTP_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_CSRF_PREAUTH_EXEMPT_PATHS = {"/api/v1/auth/login", "/api/v1/auth/register", "/api/v1/auth/demo-login"}


def _is_trusted_proxy_ip(direct_peer: str) -> bool:
    """Match direct peer IP against configured exact IPs or CIDR ranges (fails closed)."""
    if not direct_peer:
        return False
    configured = get_trusted_proxy_ips()
    if not configured:
        return False
    if direct_peer in configured:
        return True
    try:
        peer_addr = ipaddress.ip_address(direct_peer)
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


def _resolve_effective_host_and_scheme(request: Request) -> tuple[str, str]:
    """Resolve effective host and scheme, honoring X-Forwarded-* only from trusted proxy peers."""
    direct_peer = request.client.host if request.client and request.client.host else ""
    trusted_proxy = _is_trusted_proxy_ip(direct_peer)

    raw_host = (
        (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
        if trusted_proxy and request.headers.get("x-forwarded-host")
        else (request.headers.get("host") or request.url.netloc or "").strip()
    )
    raw_scheme = (
        (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
        if trusted_proxy and request.headers.get("x-forwarded-proto")
        else (request.url.scheme or "").strip()
    )
    return raw_host.lower(), raw_scheme.lower()


def _allowed_origins_for_request(
    effective_host: str, effective_scheme: str
) -> set[str]:
    allowed = set(get_cors_allowed_origins())
    # Only include the request's self-origin if the resolved host is explicitly trusted
    if effective_scheme in ("http", "https") and effective_host and effective_host in get_allowed_hosts():
        allowed.add(f"{effective_scheme}://{effective_host}".rstrip("/"))
    # Strictly scoped to PUBLIC_DEMO_MODE=true; always empty in production and local modes.
    allowed.update(get_public_demo_allowed_proxy_origins())
    return allowed


def _extract_origin_from_referer(referer: str) -> str:
    parsed = urlparse(referer.strip())
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    return ""


@app.middleware("http")
async def csrf_and_origin_protection(request: Request, call_next):
    """
    Protect host trust and state-changing requests (POST/PUT/PATCH/DELETE):
    1. Enforce explicit ALLOWED_HOSTS when configured, ignoring spoofed forwarded headers unless from trusted proxies.
    2. Validate Origin / Referer headers when supplied against explicitly allowed origins.
    3. Require valid Double-Submit + session-bound X-CSRF-Token when authenticating via HttpOnly cookie.
    """
    effective_host, effective_scheme = _resolve_effective_host_and_scheme(request)
    if has_explicit_allowed_hosts() and effective_host not in get_allowed_hosts():
        log_security_event(
            "http.untrusted_host",
            outcome="denied",
            status_code=400,
            method=request.method,
            path=request.url.path,
            level=logging.WARNING,
        )
        return JSONResponse(
            status_code=400,
            content={"detail": "Untrusted host header"},
        )

    if request.method in _UNSAFE_HTTP_METHODS:
        allowed_origins = _allowed_origins_for_request(effective_host, effective_scheme)
        origin_hdr = request.headers.get("origin")
        if origin_hdr is not None:
            normalized_origin = origin_hdr.strip().rstrip("/")
            if not normalized_origin or normalized_origin == "null" or normalized_origin not in allowed_origins:
                log_security_event(
                    "http.csrf_rejected",
                    outcome="denied",
                    status_code=403,
                    method=request.method,
                    path=request.url.path,
                    reason="untrusted_origin",
                    level=logging.WARNING,
                )
                return JSONResponse(
                    status_code=403,
                    content={"detail": "CSRF validation failed: untrusted origin"},
                )
        else:
            referer_hdr = request.headers.get("referer")
            if referer_hdr is not None:
                ref_origin = _extract_origin_from_referer(referer_hdr)
                if not ref_origin or ref_origin not in allowed_origins:
                    log_security_event(
                        "http.csrf_rejected",
                        outcome="denied",
                        status_code=403,
                        method=request.method,
                        path=request.url.path,
                        reason="untrusted_referer",
                        level=logging.WARNING,
                    )
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "CSRF validation failed: untrusted referer"},
                    )

        session_cookie = request.cookies.get(SESSION_COOKIE_NAME)
        auth_header = (request.headers.get("authorization") or "").strip()
        bearer_parts = auth_header.split(None, 1)
        uses_valid_bearer = False
        if auth_header.lower().startswith("bearer ") and len(bearer_parts) == 2:
            bearer_payload = decode_access_token(bearer_parts[1].strip())
            uses_valid_bearer = bool(
                bearer_payload is not None
                and not is_token_revoked(bearer_payload.get("jti"), db=None, fail_closed_on_db_error=False)
            )
        if session_cookie and not uses_valid_bearer and request.url.path not in _CSRF_PREAUTH_EXEMPT_PATHS:
            payload = decode_access_token(session_cookie)
            if payload and not is_token_revoked(payload.get("jti")):
                if not verify_csrf_token(
                    request.headers.get(CSRF_HEADER_NAME),
                    request.cookies.get(CSRF_COOKIE_NAME),
                    payload.get("jti"),
                ):
                    log_security_event(
                        "http.csrf_rejected",
                        outcome="denied",
                        status_code=403,
                        method=request.method,
                        path=request.url.path,
                        reason="invalid_csrf_token",
                        level=logging.WARNING,
                    )
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "CSRF token missing or invalid"},
                    )

    return await call_next(request)


class ConfigurableCORSMiddleware(CORSMiddleware):
    """Explicit-allowlist CORS middleware (never permits wildcard origins)."""

    def is_allowed_origin(self, origin: str) -> bool:
        return origin in get_cors_allowed_origins()


# Explicit CORS Middleware (registered after CSRF middleware so CORS wraps outermost)
app.add_middleware(
    ConfigurableCORSMiddleware,
    allow_origins=[],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", REQUEST_ID_HEADER],
    expose_headers=[REQUEST_ID_HEADER],
)


@app.middleware("http")
async def apply_security_headers(request: Request, call_next):
    """
    Attach baseline HTTP security headers and Report-Only CSP across normal,
    error, upload, and CORS responses without breaking existing frontend assets.
    """
    response = await call_next(request)
    if not is_security_headers_enabled():
        return response

    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault(
        "Permissions-Policy",
        "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    )

    csp_policy = get_csp_report_only_policy()
    if csp_policy:
        response.headers.setdefault("Content-Security-Policy-Report-Only", csp_policy)

    effective_host, effective_scheme = _resolve_effective_host_and_scheme(request)
    if should_apply_hsts(effective_scheme=effective_scheme, effective_host=effective_host):
        response.headers.setdefault(
            "Strict-Transport-Security",
            f"max-age={get_hsts_max_age()}",
        )

    return response


@app.middleware("http")
async def attach_request_id(request: Request, call_next):
    """
    Outermost HTTP middleware establishing per-request correlation IDs via ContextVar,
    cleaning up context on completion, and propagating X-Request-ID on every response.
    """
    req_id = resolve_request_id(request.headers.get(REQUEST_ID_HEADER))
    token = set_request_id(req_id)
    request.state.request_id = req_id
    try:
        response = await call_next(request)
    finally:
        reset_request_id(token)
    response.headers[REQUEST_ID_HEADER] = req_id
    return response


@app.exception_handler(StarletteHTTPException)
async def campusfix_http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Log unauthorized/forbidden access events while preserving exact FastAPI HTTPException responses."""
    if exc.status_code in (401, 403):
        log_security_event(
            "http.access_denied",
            outcome="denied",
            status_code=exc.status_code,
            method=request.method,
            path=request.url.path,
            level=logging.WARNING,
        )
    response = await http_exception_handler(request, exc)
    req_id = getattr(request.state, "request_id", None) or get_request_id()
    if req_id and req_id != "-":
        response.headers[REQUEST_ID_HEADER] = req_id
    return response


@app.exception_handler(Exception)
async def campusfix_unhandled_exception_handler(request: Request, exc: Exception):
    """Log full traceback server-side and return a strictly sanitized 500 JSON response."""
    ctx_req_id = get_request_id()
    req_id = (
        getattr(request.state, "request_id", None)
        or (ctx_req_id if ctx_req_id and ctx_req_id != "-" else None)
        or resolve_request_id(request.headers.get(REQUEST_ID_HEADER))
    )
    token = set_request_id(req_id)
    try:
        app_logger.exception(
            "Unhandled server exception request_id=%s method=%s path=%s",
            req_id,
            request.method,
            request.url.path,
        )
        log_security_event(
            "http.unhandled_exception",
            outcome="error",
            status_code=500,
            method=request.method,
            path=request.url.path,
            error_type=type(exc).__name__,
            level=logging.ERROR,
        )
    finally:
        reset_request_id(token)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "request_id": req_id},
        headers={REQUEST_ID_HEADER: req_id},
    )

# Include Routers
app.include_router(auth.router)
app.include_router(departments.router)
app.include_router(issues.router)
app.include_router(staff.router)
app.include_router(admin.router)
app.include_router(suggestions.router)
app.include_router(notifications.router)

@app.post("/api/v1/uploads", tags=["File Uploads"], dependencies=[Depends(upload_rate_limit)])
async def upload_file(
    file: UploadFile = File(...),
    current_user = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Upload photos (complaint attachments or resolution proof) with strict validation and ownership tracking."""
    if (getattr(current_user, "role", None) or "").strip().upper() not in ALLOWED_UPLOAD_ROLES:
        raise HTTPException(status_code=403, detail="Not authorised to upload files")

    if not file.filename:
        raise HTTPException(status_code=400, detail="Filename missing in upload request")

    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid file type '{ext}'. Only image files (.jpg, .jpeg, .png, .webp) allowed."
        )

    if not validate_upload_content_type(file.content_type, ext):
        raise HTTPException(
            status_code=400,
            detail="Uploaded MIME content type does not match the image extension"
        )

    # Enforce strict 10 MB maximum upload size without unbounded memory consumption
    contents = await file.read(MAX_UPLOAD_SIZE + 1)
    if len(contents) > MAX_UPLOAD_SIZE:
        raise HTTPException(
            status_code=413,
            detail="File size exceeds the maximum allowed limit of 10 MB"
        )
    if len(contents) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    # Validate actual file magic bytes signature; do not trust filename extension alone
    if not validate_image_signature(contents, ext):
        raise HTTPException(
            status_code=400,
            detail="File content does not match a valid image signature (.jpg, .jpeg, .png, .webp)"
        )

    # Safe random server-side filename, exclusive write, and rollback cleanup on DB metadata failure
    record = persist_upload_with_metadata(
        db,
        contents=contents,
        original_filename=file.filename,
        content_type=file.content_type,
        ext=ext,
        upload_dir=UPLOAD_DIR,
        uploaded_by_user_id=current_user.id,
        purpose="UNLINKED",
    )

    log_security_event(
        "upload.created",
        outcome="success",
        status_code=200,
        actor_user_id=getattr(current_user, "id", None),
        actor_role=getattr(current_user, "role", None),
        upload_uuid=record.upload_uuid,
        filename=record.stored_filename,
        size_bytes=record.file_size,
    )

    file_url = f"/uploads/{record.stored_filename}"
    return {"filename": record.stored_filename, "url": file_url, "upload_id": record.upload_uuid}


@app.get("/uploads/{filename:path}", tags=["File Uploads"])
def get_protected_upload(
    filename: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Serve uploaded issue and resolution proof images strictly under issue-level and ownership authorization."""
    role = (getattr(current_user, "role", None) or "").strip().upper()
    if role not in ALLOWED_UPLOAD_ROLES:
        raise HTTPException(status_code=403, detail="Access denied: role not authorised for uploads")

    target_path = resolve_safe_upload_path(filename, UPLOAD_DIR)

    canonical_url = f"/uploads/{filename}"
    direct_issue_ids = [
        row[0]
        for row in db.query(Issue.id).filter(
            or_(
                Issue.image_url == canonical_url,
                Issue.resolution_proof_url == canonical_url,
            )
        ).all()
    ]
    proof_issue_ids = [
        row[0]
        for row in db.query(ProofPhoto.issue_id).filter(ProofPhoto.photo_url == canonical_url).all()
    ]
    upload_rec = db.query(UploadRecord).filter(UploadRecord.stored_filename == filename).first()
    metadata_issue_ids = (
        [upload_rec.issue_id]
        if upload_rec is not None and upload_rec.issue_id is not None
        else []
    )
    linked_issue_ids = set(direct_issue_ids) | set(proof_issue_ids) | set(metadata_issue_ids)

    if linked_issue_ids:
        scoped_query = db.query(Issue).filter(Issue.id.in_(linked_issue_ids))
        if current_user.role == "STUDENT":
            scoped_query = scoped_query.filter(
                Issue.scope != "FACULTY_ROOM",
                Issue.is_faculty_private == False,
            )
        accessible = apply_scoping_filter(scoped_query, current_user, scope_view="ALL").first()
        if not accessible:
            raise HTTPException(
                status_code=403,
                detail="Access denied: image belongs to an issue outside your permitted scope",
            )
    else:
        if not target_path.is_file():
            raise HTTPException(status_code=404, detail="Uploaded file not found")
        raise HTTPException(
            status_code=403,
            detail="Access denied: image is not linked to an accessible issue",
        )

    if not target_path.is_file():
        raise HTTPException(status_code=404, detail="Uploaded file not found")

    ext = target_path.suffix.lower()
    return FileResponse(
        path=str(target_path),
        media_type=UPLOAD_MEDIA_TYPES.get(ext, "application/octet-stream"),
        headers={
            "Content-Disposition": f'inline; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@app.get("/api/v1/health", tags=["Health"])
def health_check(db: Session = Depends(get_db)):
    """Read-only health check endpoint (performs DB connectivity and schema checks without mutating records)."""
    db.execute(text("SELECT 1"))
    schema_status = check_database_schema_readiness(db.get_bind())
    now = datetime.utcnow()
    return {
        "status": "healthy",
        "database": "ok",
        "schema_ready": schema_status["ready"],
        "missing_tables": schema_status["missing_tables"],
        "alembic_tracked": schema_status["has_alembic_version"],
        "timestamp": now.isoformat(),
        "sla_breached_updated_count": 0,
    }

FRONTEND_DIR = (BASE_DIR.parent / "frontend").resolve()
ALLOWED_FRONTEND_HTML_PAGES = (
    "index.html",
    "student-dashboard.html",
    "teacher-dashboard.html",
    "admin-dashboard.html",
    "technician-workboard.html",
)


def _resolve_safe_frontend_file(frontend_dir: Path, filename: str) -> Path:
    resolved_root = frontend_dir.resolve()
    candidate = (resolved_root / filename).resolve()
    if not candidate.is_relative_to(resolved_root) or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return candidate


def configure_frontend_static_routes(
    target_app: FastAPI,
    *,
    frontend_dir: Path = FRONTEND_DIR,
) -> bool:
    """
    Mount strictly allowlisted frontend/ assets when SERVE_FRONTEND_STATIC=true.
    Excludes frontend/tests/ and any arbitrary files outside the explicit allowlist.
    """
    if not is_serve_frontend_static_enabled():
        return False

    resolved_root = frontend_dir.resolve()
    css_dir = (resolved_root / "css").resolve()
    js_dir = (resolved_root / "js").resolve()
    if not resolved_root.is_dir() or not css_dir.is_dir() or not js_dir.is_dir():
        app_logger.warning(
            "SERVE_FRONTEND_STATIC=true requested, but expected frontend/ directories were not found."
        )
        return False

    existing_names = {getattr(route, "name", None) for route in target_app.routes}

    def _make_html_handler(page_filename: str):
        def _serve_html():
            target = _resolve_safe_frontend_file(resolved_root, page_filename)
            return FileResponse(path=str(target), media_type="text/html")

        return _serve_html

    for page_name in ALLOWED_FRONTEND_HTML_PAGES:
        route_name = f"frontend_page_{page_name}"
        if route_name not in existing_names:
            target_app.add_api_route(
                f"/{page_name}",
                _make_html_handler(page_name),
                methods=["GET"],
                include_in_schema=False,
                name=route_name,
            )

    if "frontend_favicon" not in existing_names:
        def _serve_favicon():
            target = _resolve_safe_frontend_file(resolved_root, "favicon.svg")
            return FileResponse(path=str(target), media_type="image/svg+xml")

        target_app.add_api_route(
            "/favicon.svg",
            _serve_favicon,
            methods=["GET"],
            include_in_schema=False,
            name="frontend_favicon",
        )

    if "frontend_css" not in existing_names:
        target_app.mount("/css", StaticFiles(directory=str(css_dir)), name="frontend_css")
    if "frontend_js" not in existing_names:
        target_app.mount("/js", StaticFiles(directory=str(js_dir)), name="frontend_js")

    return True


@app.get("/", tags=["Root"])
def root():
    if is_serve_frontend_static_enabled() and FRONTEND_DIR.is_dir():
        index_path = _resolve_safe_frontend_file(FRONTEND_DIR, "index.html")
        return FileResponse(path=str(index_path), media_type="text/html")
    return {
        "app": "CampusFix API",
        "docs_url": "/docs",
        "status": "online"
    }


configure_frontend_static_routes(app)
