import ipaddress
import os
import secrets
from typing import Optional
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from ..config import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    CSRF_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    get_cookie_domain,
    get_cookie_samesite,
    get_allowed_hosts,
    get_cors_allowed_origins,
    get_public_demo_allowed_proxy_origins,
    get_trusted_proxy_ips,
    is_cookie_secure,
    is_demo_mode_enabled,
    is_non_browser_bearer_token_enabled,
    is_public_demo_mode_enabled,
    is_staff_self_registration_enabled,
    validate_public_demo_configuration,
)
from ..database import get_db
from ..models.user import User
from ..models.department import Department
from ..schemas.auth import (
    DemoLoginRequest,
    PasswordChangeRequest,
    SessionResponse,
    TokenResponse,
    UserLogin,
    UserOut,
    UserProfileUpdate,
    UserRegister,
)
from ..services.auth_service import (
    DUMMY_PASSWORD_HASH,
    compute_csrf_token,
    create_access_token,
    decode_access_token,
    get_current_user,
    hash_password,
    needs_rehash,
    oauth2_scheme,
    revoke_token,
    verify_password,
)
from ..services.rate_limit_service import login_rate_limit, register_rate_limit
from ..services.observability_service import hash_identifier, log_security_event

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])

DEMO_LOGIN_ROLE_EMAILS: dict[str, tuple[str, str]] = {
    "student": ("STUDENT", "student.engg@college.edu"),
    "teacher": ("TEACHER", "teacher.engg@college.edu"),
    "hod": ("HOD", "hod.engg@college.edu"),
    "supervisor": ("SUPERVISOR", "supervisor.civil@college.edu"),
    "technician": ("TECHNICIAN", "plumber.suresh@college.edu"),
    "admin": ("ADMIN", "dean.admin@college.edu"),
}


def _is_loopback_ip(raw_ip: str) -> bool:
    if not raw_ip:
        return False
    cleaned = raw_ip.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    return isinstance(addr, ipaddress.IPv6Address) and bool(addr.ipv4_mapped and addr.ipv4_mapped.is_loopback)


def _is_loopback_host_header(raw_host: str) -> bool:
    if not raw_host:
        return False
    parsed = urlparse(f"http://{raw_host.strip()}")
    hostname = (parsed.hostname or "").lower()
    return hostname in ("localhost", "127.0.0.1", "::1")


def _is_loopback_origin_header(raw_origin: str) -> bool:
    parsed = urlparse((raw_origin or "").strip())
    if parsed.scheme not in ("http", "https"):
        return False
    hostname = (parsed.hostname or "").lower()
    return hostname in ("localhost", "127.0.0.1", "::1")


def _ensure_local_demo_login_allowed(request: Request) -> None:
    """Fail closed unless demo mode is active outside production AND the request is direct loopback."""
    if not is_demo_mode_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is disabled in this environment.",
        )

    env_name = (os.getenv("ENVIRONMENT") or "").strip().lower()
    if env_name in ("production", "prod"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is disabled in production mode.",
        )

    direct_peer = request.client.host if request.client and request.client.host else ""
    if not _is_loopback_ip(direct_peer):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is restricted to direct local loopback connections.",
        )

    if request.headers.get("forwarded") is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is restricted to direct local loopback connections.",
        )

    xff = request.headers.get("x-forwarded-for")
    if xff is not None:
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        if not hops or not all(_is_loopback_ip(h) for h in hops):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Demo login is restricted to direct local loopback connections.",
            )

    xfh = request.headers.get("x-forwarded-host")
    if xfh is not None and not _is_loopback_host_header(xfh.split(",")[0]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is restricted to loopback hosts.",
        )

    host_hdr = (request.headers.get("host") or request.url.netloc or "").strip()
    if not _is_loopback_host_header(host_hdr):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is restricted to loopback hosts.",
        )

    origin_hdr = request.headers.get("origin")
    if origin_hdr is not None and not _is_loopback_origin_header(origin_hdr):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is restricted to loopback origins.",
        )

    referer_hdr = request.headers.get("referer")
    if referer_hdr is not None and not _is_loopback_origin_header(referer_hdr):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is restricted to loopback origins.",
        )


def _ensure_public_demo_login_allowed(request: Request) -> None:
    """Validate public sandbox invariants and strict same-origin Host/Origin/Referer."""
    try:
        validate_public_demo_configuration()
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Public demo mode is misconfigured and disabled.",
        ) from exc

    direct_peer = request.client.host if request.client and request.client.host else ""
    trusted_proxies = get_trusted_proxy_ips()
    trust_forwarded = False
    if direct_peer and trusted_proxies:
        if direct_peer in trusted_proxies:
            trust_forwarded = True
        else:
            try:
                peer_addr = ipaddress.ip_address(direct_peer)
                for entry in trusted_proxies:
                    if "/" in entry:
                        if peer_addr in ipaddress.ip_network(entry, strict=False):
                            trust_forwarded = True
                            break
            except ValueError:
                trust_forwarded = False

    effective_host = (
        (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
        if trust_forwarded and request.headers.get("x-forwarded-host")
        else (request.headers.get("host") or request.url.netloc or "").strip()
    ).lower()
    effective_scheme = (
        (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
        if trust_forwarded and request.headers.get("x-forwarded-proto")
        else (request.url.scheme or "").strip()
    ).lower()

    allowed_hosts = get_allowed_hosts()
    if not effective_host or effective_host not in allowed_hosts:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is restricted to the configured demo host.",
        )

    proxy_origins = get_public_demo_allowed_proxy_origins()
    allowed_origins = set(get_cors_allowed_origins())
    if effective_scheme in ("http", "https"):
        allowed_origins.add(f"{effective_scheme}://{effective_host}".rstrip("/"))
    allowed_origins.update(proxy_origins)

    def _is_permitted_demo_origin(origin_value: str, parsed_url) -> bool:
        if not origin_value or origin_value == "null":
            return False
        if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
            return False
        if origin_value not in allowed_origins:
            return False
        if (parsed_url.netloc or "").lower() == effective_host:
            return True
        return origin_value in proxy_origins

    origin_hdr = request.headers.get("origin")
    referer_hdr = request.headers.get("referer")
    if origin_hdr is not None:
        normalized_origin = origin_hdr.strip().rstrip("/")
        parsed_origin = urlparse(normalized_origin)
        if not _is_permitted_demo_origin(normalized_origin, parsed_origin):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Demo login requires a matching same-origin request.",
            )
    elif referer_hdr is not None:
        parsed_ref = urlparse(referer_hdr.strip())
        ref_origin = (
            f"{parsed_ref.scheme}://{parsed_ref.netloc}".rstrip("/")
            if parsed_ref.scheme in ("http", "https") and parsed_ref.netloc
            else ""
        )
        if not _is_permitted_demo_origin(ref_origin, parsed_ref):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Demo login requires a matching same-origin request.",
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login requires a valid same-origin Origin or Referer header.",
        )


def _issue_session_cookies(response: Response, token: str, jti: str) -> str:
    """Attach HttpOnly session cookie and session-bound CSRF cookie to response."""
    max_age = ACCESS_TOKEN_EXPIRE_MINUTES * 60
    secure = is_cookie_secure()
    samesite = get_cookie_samesite()
    domain = get_cookie_domain()
    csrf_token = compute_csrf_token(jti)

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=max_age,
        expires=max_age,
        path="/",
        domain=domain,
        secure=secure,
        httponly=True,
        samesite=samesite,
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=max_age,
        expires=max_age,
        path="/",
        domain=domain,
        secure=secure,
        httponly=False,
        samesite=samesite,
    )
    return csrf_token


def _clear_session_cookies(response: Response) -> None:
    """Expire both session and CSRF cookies cleanly using matching attributes."""
    domain = get_cookie_domain()
    secure = is_cookie_secure()
    samesite = get_cookie_samesite()
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        domain=domain,
        secure=secure,
        httponly=True,
        samesite=samesite,
    )
    response.delete_cookie(
        key=CSRF_COOKIE_NAME,
        path="/",
        domain=domain,
        secure=secure,
        httponly=False,
        samesite=samesite,
    )


def get_self_registerable_roles() -> set[str]:
    """Return roles allowed on public registration. Defaults strictly to STUDENT only."""
    if is_staff_self_registration_enabled():
        return {"STUDENT", "TEACHER", "TECHNICIAN"}
    return {"STUDENT"}


@router.get("/registration-policy")
def get_registration_policy():
    """Return allowed public registration roles and demo flag for frontend signup rendering."""
    public_demo = is_public_demo_mode_enabled()
    return {
        "allowed_roles": sorted(get_self_registerable_roles()),
        "staff_self_registration_enabled": is_staff_self_registration_enabled(),
        "demo_mode_enabled": is_demo_mode_enabled() or public_demo,
        "public_demo_mode": public_demo,
    }


@router.post("/register", response_model=SessionResponse, dependencies=[Depends(register_rate_limit)])
def register(user_in: UserRegister, response: Response, db: Session = Depends(get_db)):
    # Production default restricts public self-registration to STUDENT only.
    # TEACHER and TECHNICIAN self-registration require explicit demo/local config opt-in;
    # ADMIN, SUPERVISOR, and HOD can never be self-registered.
    allowed_roles = get_self_registerable_roles()
    requested_role = (user_in.role or "").strip().upper()
    if not requested_role or requested_role not in allowed_roles:
        raise HTTPException(
            status_code=400,
            detail=f"Role '{requested_role}' cannot be self-registered. "
                   f"Allowed roles for public registration: {sorted(allowed_roles)}."
        )

    # Check if user already exists
    existing = db.query(User).filter(User.email == user_in.email.strip().lower()).first()
    if existing:
        raise HTTPException(status_code=400, detail="User with this email already registered")

    # If academic department provided, verify it exists (explicit None check so 0 cannot slip past)
    dept_name = None
    if user_in.academic_department_id is not None:
        dept = db.query(Department).filter(Department.id == user_in.academic_department_id).first()
        if not dept:
            raise HTTPException(status_code=400, detail="Invalid academic department ID")
        dept_name = dept.name

    new_user = User(
        full_name=user_in.full_name.strip(),
        email=user_in.email.strip().lower(),
        hashed_password=hash_password(user_in.password),
        role=requested_role,
        academic_department_id=user_in.academic_department_id,
        trade_specialty=user_in.trade_specialty.upper() if user_in.trade_specialty else None,
        designation=user_in.designation,
        phone_number=user_in.phone_number
    )
    db.add(new_user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="User with this email already registered")
    db.refresh(new_user)

    jti = secrets.token_urlsafe(24)
    token = create_access_token({"sub": str(new_user.id), "role": new_user.role, "jti": jti})
    csrf_token = _issue_session_cookies(response, token, jti)

    log_security_event(
        "auth.register",
        outcome="success",
        status_code=200,
        actor_user_id=new_user.id,
        actor_role=new_user.role,
        department_id=new_user.academic_department_id,
    )

    return SessionResponse(
        authenticated=True,
        csrf_token=csrf_token,
        user_id=new_user.id,
        full_name=new_user.full_name,
        email=new_user.email,
        role=new_user.role,
        academic_department_id=new_user.academic_department_id,
        academic_department_name=dept_name,
        trade_specialty=new_user.trade_specialty
    )


def _authenticate_user_and_rehash(login_data: UserLogin, db: Session) -> tuple[User, Optional[str], str, str]:
    """Verify email/password, transparently upgrade legacy hashes, and mint a session JWT + jti."""
    user = db.query(User).filter(User.email == login_data.email.strip().lower()).first()
    candidate_hash = user.hashed_password if user else DUMMY_PASSWORD_HASH
    password_ok = verify_password(login_data.password, candidate_hash)
    if not user or not password_ok:
        log_security_event(
            "auth.login",
            outcome="failure",
            status_code=401,
            actor_user_id=user.id if user else None,
            email_hash=hash_identifier(login_data.email.strip().lower()),
            reason="invalid_credentials",
            level=30,  # logging.WARNING
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if needs_rehash(user.hashed_password):
        user.hashed_password = hash_password(login_data.password)
        db.commit()
        db.refresh(user)

    dept_name = user.academic_department.name if user.academic_department else None
    jti = secrets.token_urlsafe(24)
    token = create_access_token({"sub": str(user.id), "role": user.role, "jti": jti})
    return user, dept_name, jti, token


@router.post("/login", response_model=SessionResponse, dependencies=[Depends(login_rate_limit)])
def login(login_data: UserLogin, response: Response, db: Session = Depends(get_db)):
    user, dept_name, jti, token = _authenticate_user_and_rehash(login_data, db)
    csrf_token = _issue_session_cookies(response, token, jti)

    log_security_event(
        "auth.login",
        outcome="success",
        status_code=200,
        actor_user_id=user.id,
        actor_role=user.role,
        auth_mode="cookie",
    )

    return SessionResponse(
        authenticated=True,
        csrf_token=csrf_token,
        user_id=user.id,
        full_name=user.full_name,
        email=user.email,
        role=user.role,
        academic_department_id=user.academic_department_id,
        academic_department_name=dept_name,
        trade_specialty=user.trade_specialty
    )


@router.post("/demo-login", response_model=SessionResponse, dependencies=[Depends(login_rate_limit)])
def demo_login(
    demo_in: DemoLoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Passwordless one-click login strictly for fixed fictional demo users (local loopback or isolated public demo)."""
    if is_public_demo_mode_enabled():
        _ensure_public_demo_login_allowed(request)
        auth_mode = "public_demo_cookie"
    else:
        _ensure_local_demo_login_allowed(request)
        auth_mode = "demo_cookie"

    role_entry = DEMO_LOGIN_ROLE_EMAILS.get(demo_in.role_key)
    if role_entry is None:
        log_security_event(
            "auth.demo_login",
            outcome="failure",
            status_code=400,
            reason="unsupported_demo_role",
            level=30,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported demo role.",
        )

    expected_role, expected_email = role_entry
    user = (
        db.query(User)
        .filter(User.email == expected_email, User.role == expected_role)
        .first()
    )
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Demo account is not available in this database.",
        )

    dept_name = user.academic_department.name if user.academic_department else None
    jti = secrets.token_urlsafe(24)
    token = create_access_token({"sub": str(user.id), "role": user.role, "jti": jti})
    csrf_token = _issue_session_cookies(response, token, jti)

    log_security_event(
        "auth.demo_login",
        outcome="success",
        status_code=200,
        actor_user_id=user.id,
        actor_role=user.role,
        auth_mode=auth_mode,
    )

    return SessionResponse(
        authenticated=True,
        csrf_token=csrf_token,
        user_id=user.id,
        full_name=user.full_name,
        email=user.email,
        role=user.role,
        academic_department_id=user.academic_department_id,
        academic_department_name=dept_name,
        trade_specialty=user.trade_specialty,
    )


@router.post("/token", response_model=TokenResponse, dependencies=[Depends(login_rate_limit)])
def issue_non_browser_token(
    login_data: UserLogin,
    request: Request,
    db: Session = Depends(get_db),
):
    """Controlled Bearer token issuance strictly for non-browser API clients (disabled by default in production)."""
    if not is_non_browser_bearer_token_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Non-browser Bearer token issuance is disabled in this environment.",
        )

    if (
        request.headers.get("origin") is not None
        or request.headers.get("referer") is not None
        or request.headers.get("sec-fetch-site") is not None
        or request.cookies.get(SESSION_COOKIE_NAME) is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Browser requests cannot obtain raw Bearer tokens; use cookie authentication at /api/v1/auth/login",
        )

    user, dept_name, _, token = _authenticate_user_and_rehash(login_data, db)
    log_security_event(
        "auth.login",
        outcome="success",
        status_code=200,
        actor_user_id=user.id,
        actor_role=user.role,
        auth_mode="bearer",
    )
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        user_id=user.id,
        full_name=user.full_name,
        email=user.email,
        role=user.role,
        academic_department_id=user.academic_department_id,
        academic_department_name=dept_name,
        trade_specialty=user.trade_specialty,
    )


@router.get("/csrf")
def get_csrf_token(
    request: Request,
    response: Response,
    bearer_token: Optional[str] = Depends(oauth2_scheme),
    current_user: User = Depends(get_current_user),
):
    """Return a fresh session-bound CSRF token and refresh the CSRF cookie for authenticated callers."""
    token = bearer_token or request.cookies.get(SESSION_COOKIE_NAME)
    payload = decode_access_token(token) if token else None
    jti = payload.get("jti") if payload else None
    if not jti:
        raise HTTPException(status_code=401, detail="Could not validate credentials or session expired")
    csrf_token = compute_csrf_token(jti)
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        expires=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path="/",
        domain=get_cookie_domain(),
        secure=is_cookie_secure(),
        httponly=False,
        samesite=get_cookie_samesite(),
    )
    return {"csrf_token": csrf_token}


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    bearer_token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
):
    """Revoke active cookie and/or Bearer sessions persistently in DB before clearing cookies."""
    bearer_payload = None
    if bearer_token:
        bearer_payload = decode_access_token(bearer_token)
        if bearer_payload is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Could not validate credentials or session expired",
                headers={"WWW-Authenticate": "Bearer"},
            )

    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    cookie_payload = decode_access_token(cookie_token) if cookie_token else None

    revoked_jtis: set[str] = set()
    if bearer_payload is not None:
        revoke_token(bearer_payload, db=db)
        if isinstance(bearer_payload.get("jti"), str):
            revoked_jtis.add(bearer_payload["jti"])

    if cookie_payload is not None:
        cookie_jti = cookie_payload.get("jti")
        if not isinstance(cookie_jti, str) or cookie_jti not in revoked_jtis:
            revoke_token(cookie_payload, db=db)

    _clear_session_cookies(response)
    log_security_event(
        "auth.logout",
        outcome="success",
        status_code=200,
        revoked_count=len(revoked_jtis),
    )
    return {"message": "Logged out successfully"}


def _serialize_user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        full_name=user.full_name,
        email=user.email,
        role=user.role,
        trade_specialty=user.trade_specialty,
        academic_department_id=user.academic_department_id,
        academic_department_name=user.academic_department.name if user.academic_department else None,
        designation=user.designation,
        phone_number=user.phone_number,
        created_at=user.created_at,
    )


@router.get("/me", response_model=UserOut)
def get_profile(current_user: User = Depends(get_current_user)):
    return _serialize_user_out(current_user)


@router.patch("/me", response_model=UserOut, dependencies=[Depends(register_rate_limit)])
def update_profile(
    profile_in: UserProfileUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Update permitted profile fields only. Role, department, email, and permissions cannot be changed."""
    if is_public_demo_mode_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Profile modifications are disabled in public demo mode.",
        )
    fields_set = profile_in.model_fields_set
    if not fields_set:
        raise HTTPException(status_code=400, detail="No profile fields provided to update")

    if "full_name" in fields_set:
        if profile_in.full_name is None:
            raise HTTPException(status_code=400, detail="Full name cannot be empty")
        current_user.full_name = profile_in.full_name
    if "designation" in fields_set:
        current_user.designation = profile_in.designation
    if "phone_number" in fields_set:
        current_user.phone_number = profile_in.phone_number

    db.commit()
    db.refresh(current_user)
    log_security_event(
        "auth.profile_updated",
        outcome="success",
        status_code=200,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
    )
    return _serialize_user_out(current_user)


@router.post("/change-password", dependencies=[Depends(login_rate_limit)])
def change_password(
    payload: PasswordChangeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Securely update the authenticated user's password after verifying the current password."""
    if is_public_demo_mode_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password changes are disabled in public demo mode.",
        )
    if not verify_password(payload.current_password, current_user.hashed_password):
        log_security_event(
            "auth.password_change_failed",
            outcome="failure",
            status_code=400,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
            reason="incorrect_current_password",
            level=30,
        )
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    if verify_password(payload.new_password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="New password must be different from your current password")

    current_user.hashed_password = hash_password(payload.new_password)
    db.commit()
    log_security_event(
        "auth.password_changed",
        outcome="success",
        status_code=200,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
    )
    return {"message": "Password updated successfully"}
