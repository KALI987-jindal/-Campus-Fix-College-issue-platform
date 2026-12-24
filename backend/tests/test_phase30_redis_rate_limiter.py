"""
Phase 30 Regression Tests:
Redis-Based Distributed Rate Limiter, Backend Adapter, Atomic Lua Semantics & Failure Policies.

Uses an in-process thread-safe FakeRedisClient with server-clock simulation so tests are
completely deterministic and require no external Redis server.
"""

from concurrent.futures import ThreadPoolExecutor
import logging
import re
import threading
import pytest

from app.config import (
    get_rate_limit_backend_mode,
    is_rate_limit_fail_closed_auth,
    is_rate_limit_fail_closed_non_auth,
    sanitize_redis_url,
)
from app.models.user import User
from app.services import rate_limit_service
from app.services.auth_service import hash_password
from tests.conftest import _auth_header


class FakeRedisScript:
    """Mimics redis.commands.core.Script callable interface."""

    def __init__(self, fake_client: "FakeRedisClient", script: str):
        self.fake_client = fake_client
        self.script = script

    def __call__(self, keys=None, args=None):
        keys = keys or []
        args = args or []
        return self.fake_client.eval(self.script, len(keys), *keys, *args)


class FakeRedisClient:
    """
    Thread-safe in-memory simulation of Redis server commands required by
    RedisRateLimitBackend: PING, TIME, ZREMRANGEBYSCORE, ZCARD, ZRANGE WITHSCORES,
    ZADD, PEXPIRE, and register_script/eval.
    """

    def __init__(self, initial_time_ms: int = 1_700_000_000_000):
        self._lock = threading.Lock()
        self.server_time_ms = initial_time_ms
        self.zsets: dict[str, list[tuple[str, int]]] = {}
        self.ttls_ms: dict[str, int] = {}
        self.recorded_ttls_ms: dict[str, int] = {}
        self.unavailable = False
        self.closed = False
        self.ping_calls = 0

    def advance_ms(self, delta_ms: int) -> None:
        with self._lock:
            self.server_time_ms += delta_ms

    def ping(self) -> bool:
        with self._lock:
            self.ping_calls += 1
            if self.unavailable:
                raise ConnectionError("Simulated Redis ping failure")
            return True

    def close(self) -> None:
        with self._lock:
            self.closed = True

    def register_script(self, script: str) -> FakeRedisScript:
        # Verify the production backend uses server TIME and atomic ZSET operations
        for required_op in ("TIME", "ZREMRANGEBYSCORE", "ZCARD", "ZADD", "PEXPIRE"):
            assert required_op in script, f"Expected Redis Lua script to invoke {required_op}"
        return FakeRedisScript(self, script)

    def _purge_expired_key_locked(self, key: str) -> None:
        expires_at = self.ttls_ms.get(key)
        if expires_at is not None and self.server_time_ms >= expires_at:
            self.zsets.pop(key, None)
            self.ttls_ms.pop(key, None)

    def eval(self, script: str, numkeys: int, *keys_and_args):
        with self._lock:
            if self.unavailable:
                raise ConnectionError("Simulated Redis connection refused")

            assert numkeys == 1
            key = str(keys_and_args[0])
            max_requests = int(keys_and_args[1])
            window_ms = int(keys_and_args[2])
            member_nonce = str(keys_and_args[3])

            now_ms = self.server_time_ms
            cutoff_ms = now_ms - window_ms

            self._purge_expired_key_locked(key)

            entries = self.zsets.get(key, [])
            entries = [(m, s) for (m, s) in entries if s > cutoff_ms]
            entries.sort(key=lambda item: item[1])
            self.zsets[key] = entries

            if len(entries) >= max_requests:
                oldest_score = entries[0][1]
                remaining_ms = (oldest_score + window_ms) - now_ms
                retry_after = max(1, (remaining_ms + 999) // 1000)
                return [0, retry_after]

            # ZADD: replace if same member exists, else append
            entries = [(m, s) for (m, s) in entries if m != member_nonce]
            entries.append((member_nonce, now_ms))
            entries.sort(key=lambda item: item[1])
            self.zsets[key] = entries

            # PEXPIRE
            self.ttls_ms[key] = now_ms + window_ms
            self.recorded_ttls_ms[key] = window_ms
            return [1, 0]


def _install_fake_redis(monkeypatch, fake_redis: FakeRedisClient) -> rate_limit_service.RedisRateLimitBackend:
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("REDIS_URL", "redis://rluser:SuperSecretRedisPwd99@redis.campus.internal:6379/0")
    backend = rate_limit_service.RedisRateLimitBackend(client=fake_redis)
    backend.startup()
    rate_limit_service.set_rate_limiter_backend(backend)
    return backend


# ── 1, 2, 3. Redis Backend Allows, Rejects & Sets Valid Retry-After ──────────

def test_redis_backend_allows_below_and_rejects_above_limit_with_retry_after(
    client, monkeypatch, student_a
):
    fake_redis = FakeRedisClient()
    _install_fake_redis(monkeypatch, fake_redis)
    monkeypatch.setenv("RATE_LIMIT_LOGIN_MAX", "3")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    for _ in range(3):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
        )
        assert resp.status_code == 401

    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "wrong"},
    )
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers
    retry_after = int(blocked.headers["Retry-After"])
    assert 1 <= retry_after <= 60
    # Memory buckets must remain completely unused when Redis backend is active
    assert rate_limit_service.get_rate_limiter_stats()["bucket_count"] == 0


# ── 4 & 5. Shared Multi-Worker State & Restart Persistence ───────────────────

def test_multiple_simulated_workers_share_redis_state(monkeypatch):
    fake_redis = FakeRedisClient()
    worker_a = rate_limit_service.RedisRateLimitBackend(client=fake_redis)
    worker_b = rate_limit_service.RedisRateLimitBackend(client=fake_redis)
    worker_a.startup()
    worker_b.startup()

    bucket_key = "issue_create:u:sharedworkerhash"
    assert worker_a.check_and_hit(bucket_key, max_requests=3, window_seconds=60).allowed is True
    assert worker_b.check_and_hit(bucket_key, max_requests=3, window_seconds=60).allowed is True
    assert worker_a.check_and_hit(bucket_key, max_requests=3, window_seconds=60).allowed is True

    res_b = worker_b.check_and_hit(bucket_key, max_requests=3, window_seconds=60)
    assert res_b.allowed is False
    assert res_b.retry_after >= 1


def test_rate_limit_state_survives_backend_restart(monkeypatch):
    fake_redis = FakeRedisClient()
    old_instance = rate_limit_service.RedisRateLimitBackend(client=fake_redis)
    old_instance.startup()

    bucket_key = "auth_login:ip:restarthash"
    assert old_instance.check_and_hit(bucket_key, max_requests=2, window_seconds=60).allowed is True
    assert old_instance.check_and_hit(bucket_key, max_requests=2, window_seconds=60).allowed is True
    old_instance.close()

    # Recreate a brand-new backend instance pointing to the same Redis store
    restarted_instance = rate_limit_service.RedisRateLimitBackend(client=fake_redis)
    restarted_instance.startup()
    res = restarted_instance.check_and_hit(bucket_key, max_requests=2, window_seconds=60)
    assert res.allowed is False
    assert res.retry_after >= 1


# ── 6. Atomic Concurrent Execution ───────────────────────────────────────────

def test_atomic_concurrent_requests_never_exceed_limit():
    fake_redis = FakeRedisClient()
    worker_a = rate_limit_service.RedisRateLimitBackend(client=fake_redis)
    worker_b = rate_limit_service.RedisRateLimitBackend(client=fake_redis)

    barrier = threading.Barrier(20)

    def _hit(idx: int) -> bool:
        backend = worker_a if idx % 2 == 0 else worker_b
        barrier.wait(timeout=5)
        return backend.check_and_hit(
            "upvote:u:concurrenthash",
            max_requests=5,
            window_seconds=60,
        ).allowed

    with ThreadPoolExecutor(max_workers=20) as pool:
        outcomes = list(pool.map(_hit, range(20)))

    assert outcomes.count(True) == 5
    assert outcomes.count(False) == 15


# ── 7. Expired Redis Keys Stop Affecting New Windows ─────────────────────────

def test_expired_redis_keys_clear_for_new_window_and_use_server_clock():
    fake_redis = FakeRedisClient(initial_time_ms=1_700_000_000_000)
    backend = rate_limit_service.RedisRateLimitBackend(client=fake_redis)

    bucket_key = "issue_create:u:expiryhash"
    assert backend.check_and_hit(bucket_key, max_requests=2, window_seconds=10).allowed is True
    assert backend.check_and_hit(bucket_key, max_requests=2, window_seconds=10).allowed is True

    blocked = backend.check_and_hit(bucket_key, max_requests=2, window_seconds=10)
    assert blocked.allowed is False
    assert blocked.retry_after == 10

    full_redis_key = f"cf:rl:{bucket_key}"
    assert fake_redis.recorded_ttls_ms[full_redis_key] == 10_000

    # Advance Redis server time (worker local monotonic clock untouched)
    fake_redis.advance_ms(10_500)
    assert backend.check_and_hit(bucket_key, max_requests=2, window_seconds=10).allowed is True


# ── 8 & 9. Failure Policies (Auth Fail-Closed 503 vs Non-Auth Policy) ────────

def test_redis_auth_failure_follows_fail_closed_policy_and_hides_credentials(
    client, monkeypatch, department, student_a, caplog
):
    fake_redis = FakeRedisClient()
    _install_fake_redis(monkeypatch, fake_redis)
    monkeypatch.setenv("RATE_LIMIT_FAIL_CLOSED_AUTH", "true")

    fake_redis.unavailable = True

    with caplog.at_level(logging.WARNING):
        login_resp = client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "password123"},
        )
        register_resp = client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Blocked Reg",
                "email": "blocked_reg@campus.edu",
                "password": "Password123!",
                "role": "STUDENT",
                "academic_department_id": department.id,
            },
        )

    assert login_resp.status_code == 503
    assert register_resp.status_code == 503
    assert rate_limit_service.get_rate_limiter_backend().name == "redis"
    assert rate_limit_service.get_rate_limiter_stats()["bucket_count"] == 0

    # Credentials must never leak into API responses or logs
    combined_output = login_resp.text + register_resp.text + caplog.text
    assert "SuperSecretRedisPwd99" not in combined_output
    assert "rluser" not in combined_output

    # Explicit opt-out RATE_LIMIT_FAIL_CLOSED_AUTH=false follows config without downgrading backend
    monkeypatch.setenv("RATE_LIMIT_FAIL_CLOSED_AUTH", "false")
    opt_out_resp = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "wrong"},
    )
    assert opt_out_resp.status_code == 401
    assert rate_limit_service.get_rate_limiter_backend().name == "redis"


def test_redis_non_auth_failure_policy_and_no_silent_backend_downgrade(
    client, monkeypatch, department, student_a
):
    fake_redis = FakeRedisClient()
    _install_fake_redis(monkeypatch, fake_redis)
    fake_redis.unavailable = True

    payload = {
        "title": "Outage check",
        "description": "Testing non-auth policy",
        "scope": "DEPARTMENT_ONLY",
        "academic_department_id": department.id,
        "service_trade": "IT",
        "priority": "MEDIUM",
        "location_room_or_block": "Room 301",
    }

    # Default RATE_LIMIT_FAIL_CLOSED_NON_AUTH=false: preserves availability for authenticated users
    # while unauthenticated requests still get HTTP 401 and backend never downgrades to memory.
    monkeypatch.delenv("RATE_LIMIT_FAIL_CLOSED_NON_AUTH", raising=False)
    assert is_rate_limit_fail_closed_non_auth() is False

    unauth_resp = client.post("/api/v1/issues", json=payload)
    assert unauth_resp.status_code == 401

    auth_resp = client.post("/api/v1/issues", json=payload, headers=_auth_header(student_a))
    assert auth_resp.status_code == 200
    assert rate_limit_service.get_rate_limiter_backend().name == "redis"
    assert rate_limit_service.get_rate_limiter_stats()["bucket_count"] == 0

    # Explicit RATE_LIMIT_FAIL_CLOSED_NON_AUTH=true: fails closed with HTTP 503
    monkeypatch.setenv("RATE_LIMIT_FAIL_CLOSED_NON_AUTH", "true")
    assert is_rate_limit_fail_closed_non_auth() is True

    strict_resp = client.post("/api/v1/issues", json=payload, headers=_auth_header(student_a))
    assert strict_resp.status_code == 503


# ── 10. Zero Raw PII, User IDs, Emails, or IPs in Redis Keys ─────────────────

def test_no_raw_user_ids_emails_or_ips_in_redis_keys(client, db, monkeypatch, department):
    fake_redis = FakeRedisClient()
    _install_fake_redis(monkeypatch, fake_redis)
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "testclient")

    # Create user with distinct multi-digit ID so numeric ID substring check is decisive
    user = User(
        id=98765,
        full_name="Distinct Student",
        email="distinct_privacy@campus.edu",
        hashed_password=hash_password("Password123!"),
        role="STUDENT",
        academic_department_id=department.id,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": "wrong"},
        headers={"X-Forwarded-For": "203.0.113.77"},
    )
    client.post(
        "/api/v1/issues",
        json={
            "title": "Privacy key test",
            "description": "Ensure hashed Redis keys",
            "scope": "DEPARTMENT_ONLY",
            "academic_department_id": department.id,
            "service_trade": "IT",
            "priority": "LOW",
            "location_room_or_block": "Room 101",
        },
        headers={**_auth_header(user), "X-Forwarded-For": "198.51.100.88"},
    )
    # Unauthenticated mutation also records hashed IP key
    client.post(
        "/api/v1/issues",
        json={"title": "Anon"},
        headers={"X-Forwarded-For": "198.51.100.99"},
    )

    keys = list(fake_redis.zsets.keys())
    assert len(keys) == 3

    key_pattern = re.compile(r"^cf:rl:[a-z_]+:(u|ip):[0-9a-f]{24}$")
    for key in keys:
        assert key_pattern.match(key), f"Unexpected Redis key format: {key}"
        assert "203.0.113.77" not in key
        assert "198.51.100.88" not in key
        assert "198.51.100.99" not in key
        assert "distinct_privacy@campus.edu" not in key
        assert "98765" not in key


# ── Startup Config Validation & No Silent Downgrade ──────────────────────────

def test_auto_and_redis_modes_never_silently_downgrade_on_startup(monkeypatch):
    # Invalid mode fails fast
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "invalid_store")
    with pytest.raises(ValueError):
        get_rate_limit_backend_mode()

    # RATE_LIMIT_BACKEND=redis requires REDIS_URL
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.delenv("REDIS_URL", raising=False)
    with pytest.raises(RuntimeError):
        rate_limit_service.initialize_rate_limiter()

    # RATE_LIMIT_BACKEND=auto with REDIS_URL set must fail startup when Redis is down (no downgrade!)
    broken_redis = FakeRedisClient()
    broken_redis.unavailable = True
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "auto")
    monkeypatch.setenv("REDIS_URL", "redis://user:TopSecretPass@127.0.0.1:6399/0")
    monkeypatch.setattr(
        rate_limit_service,
        "_build_redis_client_from_url",
        lambda url: broken_redis,
    )
    with pytest.raises(RuntimeError) as exc_info:
        rate_limit_service.initialize_rate_limiter()
    assert "TopSecretPass" not in str(exc_info.value)

    # URL sanitizer strips credentials safely
    assert sanitize_redis_url("redis://admin:Secret123@redis.prod:6379/2") == "redis://***:***@redis.prod:6379/2"
    assert sanitize_redis_url("rediss://:OnlyPass@redis.prod:6380/0") == "rediss://***:***@redis.prod:6380/0"

    # Explicit memory mode works even if REDIS_URL exists
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "memory")
    backend = rate_limit_service.initialize_rate_limiter()
    assert backend.name == "memory"

    # Default fail-closed auth flag is True
    monkeypatch.delenv("RATE_LIMIT_FAIL_CLOSED_AUTH", raising=False)
    assert is_rate_limit_fail_closed_auth() is True


# ── 11. Memory Backend Remains Intact ────────────────────────────────────────

def test_memory_backend_remains_intact(client, monkeypatch, student_a):
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "memory")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_MAX", "2")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")
    backend = rate_limit_service.initialize_rate_limiter()
    assert backend.name == "memory"

    for _ in range(2):
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": student_a.email, "password": "wrong"},
            ).status_code
            == 401
        )
    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "wrong"},
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert rate_limit_service.get_rate_limiter_stats()["bucket_count"] == 1
