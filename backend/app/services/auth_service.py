import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Optional, Dict, Any
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import SECRET_KEY, ALGORITHM, ACCESS_TOKEN_EXPIRE_MINUTES, SESSION_COOKIE_NAME
from ..database import get_db
from ..models.interactions import RevokedToken
from ..models.user import User
from .observability_service import hash_identifier, log_security_event

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=False)

_REVOKED_LOCK = Lock()
_REVOKED_TOKENS: Dict[str, float] = {}


def reset_revoked_tokens() -> None:
    """Clear in-memory revoked session JTIs (used between isolated test runs)."""
    with _REVOKED_LOCK:
        _REVOKED_TOKENS.clear()


def _prune_expired_revocations(now_ts: float) -> None:
    expired = [jti for jti, exp_ts in _REVOKED_TOKENS.items() if exp_ts <= now_ts]
    for jti in expired:
        _REVOKED_TOKENS.pop(jti, None)


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def revoke_token(payload: Optional[Dict[str, Any]], db: Optional[Session] = None) -> None:
    """Invalidate a session JWT persistently (DB + in-memory cache) until its natural expiration."""
    if not payload or not isinstance(payload, dict):
        return
    jti = payload.get("jti")
    if not isinstance(jti, str) or not jti.strip():
        return
    jti = jti.strip()
    now_dt = _utc_now_naive()
    now_ts = datetime.now(timezone.utc).timestamp()
    raw_exp = payload.get("exp")
    if isinstance(raw_exp, (int, float)):
        exp_ts = float(raw_exp)
        exp_dt = datetime.fromtimestamp(exp_ts, tz=timezone.utc).replace(tzinfo=None)
    else:
        exp_ts = now_ts + (ACCESS_TOKEN_EXPIRE_MINUTES * 60)
        exp_dt = now_dt + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)

    if db is not None:
        raw_sub = payload.get("sub")
        user_id: Optional[int] = None
        if raw_sub is not None and not isinstance(raw_sub, bool):
            try:
                user_id = int(raw_sub)
            except (TypeError, ValueError):
                user_id = None

        try:
            db.query(RevokedToken).filter(RevokedToken.expires_at <= now_dt).delete(
                synchronize_session=False
            )
            exists = db.query(RevokedToken.id).filter(RevokedToken.jti == jti).first()
            if not exists:
                db.add(
                    RevokedToken(
                        jti=jti,
                        user_id=user_id,
                        expires_at=exp_dt,
                        revoked_at=now_dt,
                    )
                )
            db.commit()
        except IntegrityError:
            db.rollback()
            try:
                persisted = db.query(RevokedToken.id).filter(RevokedToken.jti == jti).first()
            except SQLAlchemyError as exc:
                try:
                    db.rollback()
                except Exception:
                    pass
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Failed to verify session revocation persistence; please retry.",
                ) from exc
            if persisted is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Failed to persist session revocation; please retry.",
                )
        except SQLAlchemyError as exc:
            try:
                db.rollback()
            except Exception:
                pass
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Failed to persist session revocation; please retry.",
            ) from exc

    with _REVOKED_LOCK:
        _prune_expired_revocations(now_ts)
        _REVOKED_TOKENS[jti] = exp_ts

    log_security_event(
        "auth.token_revoked",
        outcome="success",
        actor_user_id=payload.get("sub") if isinstance(payload.get("sub"), int) else None,
        jti_hash=hash_identifier(jti),
        persistent=db is not None,
    )


def is_token_revoked(
    jti: Optional[str],
    db: Optional[Session] = None,
    *,
    fail_closed_on_db_error: bool = True,
) -> bool:
    """Return True if session jti is missing/invalid (fail closed) or revoked in cache/DB."""
    if not isinstance(jti, str) or not jti.strip():
        return True
    jti = jti.strip()
    now_ts = datetime.now(timezone.utc).timestamp()
    with _REVOKED_LOCK:
        _prune_expired_revocations(now_ts)
        exp_ts = _REVOKED_TOKENS.get(jti)
        if exp_ts is not None and exp_ts > now_ts:
            return True

    if db is not None:
        now_dt = _utc_now_naive()
        try:
            row = (
                db.query(RevokedToken)
                .filter(RevokedToken.jti == jti, RevokedToken.expires_at > now_dt)
                .first()
            )
        except SQLAlchemyError as exc:
            try:
                db.rollback()
            except Exception:
                pass
            if fail_closed_on_db_error:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Session revocation service unavailable; please try again shortly.",
                ) from exc
            return True
        if row is not None:
            with _REVOKED_LOCK:
                _REVOKED_TOKENS[jti] = row.expires_at.replace(tzinfo=timezone.utc).timestamp()
            return True

    return False


def compute_csrf_token(jti: str) -> str:
    """Derive a session-bound CSRF token tied cryptographically to the HttpOnly session jti."""
    return hmac.new(
        SECRET_KEY.encode("utf-8"),
        f"csrf:{jti}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_csrf_token(header_token: Optional[str], cookie_token: Optional[str], jti: Optional[str]) -> bool:
    """Verify Double-Submit CSRF header matches both the CSRF cookie and the session jti HMAC."""
    if not header_token or not cookie_token or not jti:
        return False
    if not secrets.compare_digest(header_token, cookie_token):
        return False
    expected = compute_csrf_token(jti)
    return secrets.compare_digest(header_token, expected)

HASH_ALGORITHM_PREFIX = "pbkdf2_sha256"
CURRENT_PBKDF2_ITERATIONS = 600000
LEGACY_PBKDF2_ITERATIONS = 100000


def hash_password(password: str) -> str:
    """Hash password using PBKDF2-HMAC-SHA256 with 600,000 iterations and a 16-byte hex salt."""
    salt = secrets.token_hex(16)
    key = hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt.encode('utf-8'),
        CURRENT_PBKDF2_ITERATIONS
    )
    return f"{HASH_ALGORITHM_PREFIX}${CURRENT_PBKDF2_ITERATIONS}${salt}${key.hex()}"


def _parse_password_hash(hashed_password: str) -> Optional[tuple[int, str, str]]:
    """Parse versioned (pbkdf2_sha256$iters$salt$hex) or legacy (salt$hex) hashes."""
    if not isinstance(hashed_password, str) or "$" not in hashed_password:
        return None
    parts = hashed_password.split("$")
    if len(parts) == 4 and parts[0] == HASH_ALGORITHM_PREFIX:
        try:
            iterations = int(parts[1])
        except ValueError:
            return None
        if iterations <= 0 or not parts[2] or not parts[3]:
            return None
        return iterations, parts[2], parts[3]
    if len(parts) == 2 and parts[0] and parts[1]:
        return LEGACY_PBKDF2_ITERATIONS, parts[0], parts[1]
    return None


def needs_rehash(hashed_password: str) -> bool:
    """Return True if stored hash uses the legacy format or fewer iterations than current policy."""
    parsed = _parse_password_hash(hashed_password)
    if parsed is None:
        return True
    iterations, _, _ = parsed
    if not hashed_password.startswith(f"{HASH_ALGORITHM_PREFIX}$"):
        return True
    return iterations < CURRENT_PBKDF2_ITERATIONS


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify password against both versioned (600k+) and legacy (100k) hash formats."""
    try:
        parsed = _parse_password_hash(hashed_password)
        if parsed is None:
            return False
        iterations, salt, stored_hash = parsed
        key = hashlib.pbkdf2_hmac(
            'sha256',
            plain_password.encode('utf-8'),
            salt.encode('utf-8'),
            iterations
        )
        return secrets.compare_digest(key.hex(), stored_hash)
    except Exception:
        return False


# Computed once at module startup to normalize login timing when an email does not exist
DUMMY_PASSWORD_HASH = hash_password("CampusFix-Timing-Normalization-Dummy-Value")

def create_access_token(data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    """Create JWT access token with unique jti session identifier."""
    to_encode = data.copy()
    if not to_encode.get("jti"):
        to_encode["jti"] = secrets.token_urlsafe(24)
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def decode_access_token(token: str) -> Optional[Dict[str, Any]]:
    """Decode and validate JWT access token."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except Exception:
        return None

def get_current_user(
    request: Request,
    bearer_token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Dependency to retrieve currently authenticated user from Bearer token or HttpOnly session cookie."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials or session expired",
        headers={"WWW-Authenticate": "Bearer"},
    )
    token = bearer_token or request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        raise credentials_exception

    payload = decode_access_token(token)
    if payload is None:
        raise credentials_exception

    raw_jti = payload.get("jti")
    if is_token_revoked(raw_jti, db=db):
        raise credentials_exception

    raw_sub = payload.get("sub")
    if raw_sub is None or isinstance(raw_sub, bool):
        raise credentials_exception

    try:
        user_id = int(raw_sub)
    except (TypeError, ValueError):
        raise credentials_exception

    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise credentials_exception

    return user

def require_roles(*allowed_roles: str):
    """Dependency factory to require specific roles."""
    def role_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied for role '{current_user.role}'. Required: {allowed_roles}"
            )
        return current_user
    return role_checker
