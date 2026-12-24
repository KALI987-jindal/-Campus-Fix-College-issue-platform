"""
Observability helpers: request correlation IDs (ContextVar) and sanitized
structured security audit logging.
"""

from contextvars import ContextVar, Token
from datetime import datetime, timezone
import hashlib
import json
import logging
import re
from typing import Any, Optional
import uuid

REQUEST_ID_HEADER = "X-Request-ID"
VALID_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

_request_id_ctx: ContextVar[Optional[str]] = ContextVar(
    "campusfix_request_id", default=None
)

security_logger = logging.getLogger("campusfix.security")
app_logger = logging.getLogger("campusfix.app")

_SENSITIVE_KEY_TOKENS = (
    "password",
    "passwd",
    "secret",
    "token",
    "jwt",
    "cookie",
    "csrf",
    "authorization",
    "auth_header",
    "session_id",
    "api_key",
    "email",
    "phone",
    "full_name",
)


def resolve_request_id(incoming: Optional[str]) -> str:
    """Return validated incoming X-Request-ID or generate a fresh UUID4 hex correlation ID."""
    if isinstance(incoming, str):
        candidate = incoming.strip()
        if candidate and VALID_REQUEST_ID_RE.match(candidate):
            return candidate
    return uuid.uuid4().hex


def get_request_id() -> Optional[str]:
    """Return the active correlation ID for the current execution context, if any."""
    return _request_id_ctx.get()


def set_request_id(request_id: Optional[str]) -> Token:
    """Bind a correlation ID into the current async/thread ContextVar."""
    return _request_id_ctx.set(request_id)


def reset_request_id(token: Token) -> None:
    """Restore the previous correlation ID ContextVar state cleanly."""
    _request_id_ctx.reset(token)


def hash_identifier(value: str) -> str:
    """One-way truncated SHA-256 hash so identifiers can be correlated without logging PII/secrets."""
    return hashlib.sha256(value.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _sanitize_value(key: str, value: Any) -> Any:
    lowered_key = (key or "").lower()
    if any(tok in lowered_key for tok in _SENSITIVE_KEY_TOKENS) and not lowered_key.endswith("_hash"):
        return "[REDACTED]"
    if isinstance(value, str):
        cleaned = value.replace("\r", " ").replace("\n", " ").strip()
        if cleaned.lower().startswith("bearer ") or cleaned.startswith("eyJ"):
            return "[REDACTED]"
        if len(cleaned) > 256:
            return cleaned[:256] + "..."
        return cleaned
    return value


def _sanitize_details(details: dict[str, Any]) -> dict[str, Any]:
    return {k: _sanitize_value(k, v) for k, v in details.items() if v is not None}


def log_security_event(
    event: str,
    *,
    outcome: str = "info",
    status_code: Optional[int] = None,
    actor_user_id: Optional[int] = None,
    actor_role: Optional[str] = None,
    level: int = logging.INFO,
    **details: Any,
) -> dict[str, Any]:
    """
    Emit a structured JSON security audit log record containing correlation metadata
    while strictly redacting secrets, credentials, cookies, tokens, and PII.
    """
    payload: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": event,
        "outcome": outcome,
        "request_id": get_request_id() or "-",
    }
    if status_code is not None:
        payload["status_code"] = int(status_code)
    if actor_user_id is not None:
        payload["actor_user_id"] = int(actor_user_id)
    if actor_role is not None:
        payload["actor_role"] = str(actor_role)

    payload.update(_sanitize_details(details))
    security_logger.log(level, json.dumps(payload, sort_keys=True, default=str))
    return payload
