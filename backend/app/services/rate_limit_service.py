"""
Configurable sliding-window rate limiter supporting process-local memory and
atomic distributed Redis backends across authentication, upload, and mutation routes.

- `memory` backend: process-local bounded OrderedDict (suitable for single-worker dev/test).
- `redis` backend: atomic server-time ZSET Lua sliding window shared across workers/restarts.
- `auto` mode: uses Redis whenever `REDIS_URL` is configured (and fails startup rather than
  silently downgrading to memory if Redis is unavailable); uses process-local memory only when
  `REDIS_URL` is unset.
"""

from dataclasses import dataclass
import hashlib
import ipaddress
import logging
import math
import time
from collections import OrderedDict, deque
from threading import Lock
from typing import Any, Optional, Protocol
from urllib.parse import urlparse
import uuid
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from ..config import (
    get_rate_limit_backend_mode,
    get_rate_limit_max,
    get_rate_limit_max_buckets,
    get_rate_limit_window_seconds,
    get_redis_connect_timeout,
    get_redis_socket_timeout,
    get_redis_url,
    get_trusted_proxy_ips,
    is_ip_trusted_proxy,
    is_rate_limit_fail_closed_auth,
    is_rate_limit_fail_closed_non_auth,
    sanitize_redis_url,
)
from ..database import get_db
from .auth_service import get_current_user, oauth2_scheme
from .observability_service import log_security_event

logger = logging.getLogger(__name__)

_LOCK = Lock()
_BACKEND_LOCK = Lock()
_BUCKETS: OrderedDict[str, deque[float]] = OrderedDict()

# Atomic sliding-window rate limiter script executed inside Redis using Redis server TIME.
# Ensures concurrent workers never race on read-prune-add and keys auto-expire via PEXPIRE.
_SLIDING_WINDOW_LUA_SCRIPT = """
local t = redis.call('TIME')
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local max_requests = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local member_nonce = ARGV[3]
local cutoff_ms = now_ms - window_ms

redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', cutoff_ms)
local count = redis.call('ZCARD', KEYS[1])

if count >= max_requests then
    local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
    local retry_after_ms = window_ms
    if oldest[2] ~= nil then
        retry_after_ms = (tonumber(oldest[2]) + window_ms) - now_ms
        if retry_after_ms < 1 then
            retry_after_ms = 1
        end
    end
    local retry_after = math.ceil(retry_after_ms / 1000)
    if retry_after < 1 then
        retry_after = 1
    end
    return {0, retry_after}
end

redis.call('ZADD', KEYS[1], now_ms, member_nonce)
redis.call('PEXPIRE', KEYS[1], window_ms)
return {1, 0}
"""


class RateLimiterBackendUnavailable(RuntimeError):
    """Raised when the configured distributed rate-limit store cannot be reached."""


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after: int = 0


class RateLimitBackend(Protocol):
    name: str

    def startup(self) -> None: ...

    def close(self) -> None: ...

    def reset(self) -> None: ...

    def check_and_hit(
        self,
        bucket_key: str,
        max_requests: int,
        window_seconds: int,
        max_buckets: int = 10000,
    ) -> RateLimitDecision: ...


class MemoryRateLimitBackend:
    """Process-local bounded LRU sliding-window rate-limit backend."""

    name = "memory"

    def startup(self) -> None:
        return None

    def close(self) -> None:
        return None

    def reset(self) -> None:
        with _LOCK:
            _BUCKETS.clear()

    def check_and_hit(
        self,
        bucket_key: str,
        max_requests: int,
        window_seconds: int,
        max_buckets: int = 10000,
    ) -> RateLimitDecision:
        now = time.monotonic()
        cutoff = now - window_seconds

        with _LOCK:
            is_new_bucket = bucket_key not in _BUCKETS
            if is_new_bucket or len(_BUCKETS) > max_buckets:
                _evict_expired_and_enforce_cap_locked(
                    cutoff=cutoff,
                    max_buckets=max_buckets,
                    preserve_key=None if is_new_bucket else bucket_key,
                    evict_if_full=is_new_bucket,
                )

            timestamps = _BUCKETS.get(bucket_key)
            if timestamps is None:
                timestamps = deque()
                _BUCKETS[bucket_key] = timestamps
            else:
                while timestamps and timestamps[0] <= cutoff:
                    timestamps.popleft()

            _BUCKETS.move_to_end(bucket_key)

            if len(timestamps) >= max_requests:
                oldest = timestamps[0]
                retry_after = max(1, math.ceil((oldest + window_seconds) - now))
                return RateLimitDecision(allowed=False, retry_after=retry_after)

            timestamps.append(now)
            return RateLimitDecision(allowed=True, retry_after=0)


def _build_redis_client_from_url(redis_url: str) -> Any:
    """Create a pooled Redis client from REDIS_URL with strict timeouts and sanitized errors."""
    parsed = urlparse(redis_url)
    if parsed.scheme not in ("redis", "rediss", "unix") or (
        parsed.scheme != "unix" and not parsed.hostname
    ):
        raise RuntimeError(
            f"Invalid REDIS_URL format: {sanitize_redis_url(redis_url)}"
        )

    try:
        import redis  # type: ignore import-untyped
    except ImportError as exc:
        raise RuntimeError(
            "The 'redis' package is required when RATE_LIMIT_BACKEND=redis or REDIS_URL is configured."
        ) from exc

    return redis.Redis.from_url(
        redis_url,
        socket_connect_timeout=get_redis_connect_timeout(),
        socket_timeout=get_redis_socket_timeout(),
        retry_on_timeout=False,
        health_check_interval=30,
    )


class RedisRateLimitBackend:
    """Atomic Redis Lua-script sliding-window rate-limit backend shared across workers."""

    name = "redis"

    def __init__(
        self,
        *,
        redis_url: Optional[str] = None,
        client: Any = None,
        key_prefix: str = "cf:rl",
    ) -> None:
        self._key_prefix = key_prefix
        self._sanitized_target = sanitize_redis_url(redis_url) if redis_url else "injected-client"
        self._script_lock = Lock()
        self._script: Any = None
        if client is not None:
            self._client = client
        else:
            if not redis_url:
                raise RuntimeError(
                    "REDIS_URL must be configured when RATE_LIMIT_BACKEND='redis'."
                )
            self._client = _build_redis_client_from_url(redis_url)

    def _ensure_script(self) -> Any:
        with self._script_lock:
            if self._script is None:
                if hasattr(self._client, "register_script"):
                    self._script = self._client.register_script(_SLIDING_WINDOW_LUA_SCRIPT)
                else:
                    def _eval_wrapper(keys, args):
                        return self._client.eval(
                            _SLIDING_WINDOW_LUA_SCRIPT, len(keys), *keys, *args
                        )
                    self._script = _eval_wrapper
            return self._script

    def startup(self) -> None:
        try:
            self._client.ping()
            self._ensure_script()
        except AssertionError:
            raise
        except Exception as exc:
            raise RuntimeError(
                f"Failed to initialize Redis rate limiter ({self._sanitized_target}): {type(exc).__name__}"
            ) from exc

    def close(self) -> None:
        try:
            if hasattr(self._client, "close"):
                self._client.close()
            pool = getattr(self._client, "connection_pool", None)
            if pool is not None and hasattr(pool, "disconnect"):
                pool.disconnect()
        except Exception as exc:
            logger.warning(
                "Error closing Redis rate-limiter client (%s): %s",
                self._sanitized_target,
                type(exc).__name__,
            )

    def reset(self) -> None:
        # Shared Redis state must not be globally flushed from application lifecycle hooks.
        return None

    def check_and_hit(
        self,
        bucket_key: str,
        max_requests: int,
        window_seconds: int,
        max_buckets: int = 10000,
    ) -> RateLimitDecision:
        del max_buckets  # Redis keys expire deterministically via PEXPIRE TTL
        redis_key = f"{self._key_prefix}:{bucket_key}"
        window_ms = max(1000, int(window_seconds) * 1000)
        member_nonce = uuid.uuid4().hex
        try:
            script = self._ensure_script()
            raw = script(keys=[redis_key], args=[int(max_requests), window_ms, member_nonce])
            allowed = bool(int(raw[0]))
            retry_after = max(1, int(raw[1])) if not allowed else 0
            return RateLimitDecision(allowed=allowed, retry_after=retry_after)
        except AssertionError:
            raise
        except Exception as exc:
            raise RateLimiterBackendUnavailable(
                f"Redis rate-limit store unavailable ({type(exc).__name__})"
            ) from exc


_ACTIVE_BACKEND: Optional[RateLimitBackend] = None


def _create_configured_backend() -> RateLimitBackend:
    mode = get_rate_limit_backend_mode()
    redis_url = get_redis_url()

    if mode == "memory":
        return MemoryRateLimitBackend()

    if mode == "redis":
        if not redis_url:
            raise RuntimeError(
                "RATE_LIMIT_BACKEND='redis' requires REDIS_URL to be configured."
            )
        return RedisRateLimitBackend(redis_url=redis_url)

    # mode == 'auto': require Redis whenever REDIS_URL is configured (never silently downgrade);
    # use process-local memory only when REDIS_URL is unset.
    if redis_url:
        return RedisRateLimitBackend(redis_url=redis_url)

    logger.warning(
        "RATE_LIMIT_BACKEND=auto without REDIS_URL is using process-local memory rate limiting; "
        "set REDIS_URL for multi-worker deployments."
    )
    return MemoryRateLimitBackend()


def initialize_rate_limiter() -> RateLimitBackend:
    """Create, verify, and cache the singleton rate-limiter backend at startup."""
    backend = _create_configured_backend()
    backend.startup()
    with _BACKEND_LOCK:
        global _ACTIVE_BACKEND
        previous = _ACTIVE_BACKEND
        _ACTIVE_BACKEND = backend
    if previous is not None and previous is not backend:
        previous.close()
    return backend


def shutdown_rate_limiter() -> None:
    """Gracefully close the cached rate-limiter backend during application shutdown."""
    with _BACKEND_LOCK:
        global _ACTIVE_BACKEND
        backend = _ACTIVE_BACKEND
        _ACTIVE_BACKEND = None
    if backend is not None:
        backend.close()


def set_rate_limiter_backend(backend: Optional[RateLimitBackend]) -> None:
    """Explicitly set the active rate-limiter backend (used by isolated tests)."""
    with _BACKEND_LOCK:
        global _ACTIVE_BACKEND
        _ACTIVE_BACKEND = backend


def get_rate_limiter_backend() -> RateLimitBackend:
    """Return the cached singleton rate-limiter backend, initializing once if needed."""
    with _BACKEND_LOCK:
        global _ACTIVE_BACKEND
        if _ACTIVE_BACKEND is None:
            backend = _create_configured_backend()
            backend.startup()
            _ACTIVE_BACKEND = backend
        return _ACTIVE_BACKEND


def reset_rate_limiter() -> None:
    """Clear memory counters and reset cached backend instance (used for isolated test runs)."""
    with _LOCK:
        _BUCKETS.clear()
    with _BACKEND_LOCK:
        global _ACTIVE_BACKEND
        backend = _ACTIVE_BACKEND
        _ACTIVE_BACKEND = None
    if backend is not None:
        backend.reset()
        backend.close()


def get_rate_limiter_stats() -> dict[str, int]:
    """Return current in-memory bucket and timestamp entry counts."""
    with _LOCK:
        return {
            "bucket_count": len(_BUCKETS),
            "total_entries": sum(len(entries) for entries in _BUCKETS.values()),
        }


def _hash_subject(value: str) -> str:
    """Hash bucket identifiers so raw emails, user IDs, or client IPs never appear in keys."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def _is_valid_ip(candidate: str) -> bool:
    try:
        ipaddress.ip_address(candidate)
        return True
    except ValueError:
        return False


def get_client_ip(request: Request) -> str:
    """
    Resolve client IP safely.
    Ignores spoofable X-Forwarded-For / X-Real-IP headers unless the direct socket
    peer is explicitly listed in TRUSTED_PROXY_IPS. When behind trusted proxies,
    walks X-Forwarded-For right-to-left skipping trusted proxy addresses so
    attacker-injected leftmost entries cannot bypass rate limits.
    """
    direct_host = request.client.host if request.client and request.client.host else "unknown"
    trusted_proxies = get_trusted_proxy_ips()
    if not is_ip_trusted_proxy(direct_host, trusted_proxies):
        return direct_host

    xff = request.headers.get("x-forwarded-for")
    if xff:
        for part in reversed(xff.split(",")):
            candidate = part.strip()
            if not candidate or not _is_valid_ip(candidate):
                continue
            if is_ip_trusted_proxy(candidate, trusted_proxies):
                continue
            return candidate

    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip and _is_valid_ip(real_ip) and not is_ip_trusted_proxy(real_ip, trusted_proxies):
        return real_ip

    return direct_host


def _evict_expired_and_enforce_cap_locked(
    cutoff: float,
    max_buckets: int,
    preserve_key: Optional[str] = None,
    evict_if_full: bool = False,
) -> None:
    """Prune expired timestamps, remove empty buckets, and enforce LRU max bucket capacity."""
    empty_keys = []
    for bucket_key, timestamps in _BUCKETS.items():
        while timestamps and timestamps[0] <= cutoff:
            timestamps.popleft()
        if not timestamps and bucket_key != preserve_key:
            empty_keys.append(bucket_key)

    for bucket_key in empty_keys:
        del _BUCKETS[bucket_key]

    target_max = max(0, max_buckets - 1) if evict_if_full else max_buckets
    while len(_BUCKETS) > target_max:
        oldest_key = next(iter(_BUCKETS))
        if oldest_key == preserve_key:
            if len(_BUCKETS) == 1:
                break
            _BUCKETS.move_to_end(oldest_key)
            continue
        _BUCKETS.popitem(last=False)


def _enforce_key(
    bucket_key: str,
    max_env_var: str,
    default_max: int,
    *,
    is_auth_sensitive: bool = False,
) -> None:
    """Evaluate one rate-limit hit on the active backend, applying configured failure policy."""
    max_requests = get_rate_limit_max(max_env_var, default_max)
    window_seconds = get_rate_limit_window_seconds(60)
    max_buckets = get_rate_limit_max_buckets(10000)
    backend = get_rate_limiter_backend()

    try:
        decision = backend.check_and_hit(
            bucket_key=bucket_key,
            max_requests=max_requests,
            window_seconds=window_seconds,
            max_buckets=max_buckets,
        )
    except RateLimiterBackendUnavailable as exc:
        fail_closed = (
            is_rate_limit_fail_closed_auth()
            if is_auth_sensitive
            else is_rate_limit_fail_closed_non_auth()
        )
        logger.warning(
            "Rate-limiter backend '%s' failed (%s) on %s route; policy=%s",
            backend.name,
            type(exc).__name__,
            "auth" if is_auth_sensitive else "non-auth",
            "fail_closed" if fail_closed else "fail_open",
        )
        if fail_closed:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Rate limit service temporarily unavailable.",
            )
        return

    if not decision.allowed:
        log_security_event(
            "rate_limit.rejected",
            outcome="blocked",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            bucket=bucket_key,
            retry_after=max(1, decision.retry_after),
            backend=backend.name,
            level=logging.WARNING,
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": str(max(1, decision.retry_after))},
        )


def enforce_rate_limit(
    bucket: str,
    max_env_var: str,
    default_max: int,
    *,
    is_auth_sensitive: bool = False,
):
    """FastAPI dependency enforcing per-IP sliding-window limits with HTTP 429."""
    def _dependency(request: Request) -> None:
        client_ip = get_client_ip(request)
        _enforce_key(
            bucket_key=f"{bucket}:ip:{_hash_subject(client_ip)}",
            max_env_var=max_env_var,
            default_max=default_max,
            is_auth_sensitive=is_auth_sensitive,
        )

    return _dependency


def enforce_authenticated_rate_limit(bucket: str, max_env_var: str, default_max: int):
    """
    FastAPI dependency enforcing per-user limits for authenticated callers
    (keyed by SHA-256 hashed user ID) and per-IP throttling for unauthenticated requests.
    """
    def _dependency(
        request: Request,
        bearer_token: Optional[str] = Depends(oauth2_scheme),
        db: Session = Depends(get_db),
    ) -> None:
        client_ip = get_client_ip(request)
        try:
            user = get_current_user(request=request, bearer_token=bearer_token, db=db)
        except HTTPException as exc:
            if exc.status_code != status.HTTP_401_UNAUTHORIZED:
                raise
            _enforce_key(
                bucket_key=f"{bucket}:ip:{_hash_subject(client_ip)}",
                max_env_var=max_env_var,
                default_max=default_max,
                is_auth_sensitive=False,
            )
            raise

        _enforce_key(
            bucket_key=f"{bucket}:u:{_hash_subject(str(user.id))}",
            max_env_var=max_env_var,
            default_max=default_max,
            is_auth_sensitive=False,
        )

    return _dependency


login_rate_limit = enforce_rate_limit(
    "auth_login", "RATE_LIMIT_LOGIN_MAX", 10, is_auth_sensitive=True
)
register_rate_limit = enforce_rate_limit(
    "auth_register", "RATE_LIMIT_REGISTER_MAX", 10, is_auth_sensitive=True
)
profile_update_rate_limit = enforce_authenticated_rate_limit(
    "profile_update", "RATE_LIMIT_PROFILE_UPDATE_MAX", 20
)
upload_rate_limit = enforce_rate_limit(
    "uploads", "RATE_LIMIT_UPLOAD_MAX", 15, is_auth_sensitive=False
)

issue_create_rate_limit = enforce_authenticated_rate_limit(
    "issue_create", "RATE_LIMIT_ISSUE_CREATE_MAX", 10
)
comment_rate_limit = enforce_authenticated_rate_limit(
    "issue_comment", "RATE_LIMIT_COMMENT_MAX", 20
)
upvote_rate_limit = enforce_authenticated_rate_limit(
    "upvote", "RATE_LIMIT_UPVOTE_MAX", 30
)
issue_verify_rate_limit = enforce_authenticated_rate_limit(
    "issue_verify", "RATE_LIMIT_VERIFY_MAX", 15
)
suggestion_create_rate_limit = enforce_authenticated_rate_limit(
    "suggestion_create", "RATE_LIMIT_SUGGESTION_MAX", 10
)
staff_mutation_rate_limit = enforce_authenticated_rate_limit(
    "staff_mutation", "RATE_LIMIT_STAFF_MUTATION_MAX", 30
)
admin_mutation_rate_limit = enforce_authenticated_rate_limit(
    "admin_mutation", "RATE_LIMIT_ADMIN_MUTATION_MAX", 20
)
notification_rate_limit = enforce_authenticated_rate_limit(
    "notifications_mutation", "RATE_LIMIT_NOTIFICATION_MAX", 60
)
