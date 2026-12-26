"""
Phase 29 Regression Tests:
In-Memory Rate Limiter Hardening & Mutation Route Coverage.

Covers:
A. Memory cleanup & bounded bucket capacity (eviction of empty/expired keys, active buckets kept)
B. Right-to-left X-Forwarded-For proxy chain parsing & spoofed header protection
C. Rate limiting across all 12 sensitive issue/suggestion/staff/admin mutation routes
D. Dual IP (unauthenticated) + hashed user-ID (authenticated) isolation behind shared NAT IPs
E. HTTP 429 + positive integer Retry-After + preserved 401/403 authorization/scoping
"""

import time
import pytest

from app.models.department import Department
from app.models.interactions import BroadcastNotice
from app.models.issue import Issue
from app.models.suggestion import Suggestion
from app.services import rate_limit_service
from tests.conftest import _auth_header


# ── A. Memory Cleanup & Bounded Capacity ─────────────────────────────────────

def test_stale_buckets_are_evicted_while_active_buckets_remain_intact(
    client, monkeypatch, student_a
):
    """Expired timestamps are cleared, empty buckets are evicted, and active buckets are preserved."""
    fake_now = [1000.0]
    monkeypatch.setattr(rate_limit_service.time, "monotonic", lambda: fake_now[0])
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "testclient")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "10")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_MAX", "5")
    monkeypatch.setenv("RATE_LIMIT_MAX_BUCKETS", "50")

    # Send 30 unique IP requests at t=1000s
    for i in range(30):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Forwarded-For": f"198.51.100.{i + 1}"},
        )
        assert resp.status_code == 401

    assert rate_limit_service.get_rate_limiter_stats()["bucket_count"] == 30

    # Advance past 10s window, then send 4 hits for one active IP at t=1015s
    fake_now[0] = 1015.0
    for _ in range(4):
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": student_a.email, "password": "wrong"},
                headers={"X-Forwarded-For": "203.0.113.99"},
            ).status_code
            == 401
        )

    # Trigger deterministic sweep / cleanup via additional unique request at t=1026s (or cap enforcement)
    fake_now[0] = 1016.0
    stats = rate_limit_service.get_rate_limiter_stats()
    # Old 30 stale buckets should have been evicted or reduced below max once swept; trigger full sweep via new request
    for i in range(25):
        client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Forwarded-For": f"192.0.2.{i + 1}"},
        )

    stats_after = rate_limit_service.get_rate_limiter_stats()
    assert stats_after["bucket_count"] <= 50

    # Active bucket 203.0.113.99 must STILL retain its 4 hits and reject on the 6th total attempt
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Forwarded-For": "203.0.113.99"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Forwarded-For": "203.0.113.99"},
        ).status_code
        == 429
    )


def test_bucket_count_stays_strictly_bounded_under_burst_of_unique_ips(client, monkeypatch, student_a):
    """Under a flood of unique IPs within a single window, total tracked buckets stays <= RATE_LIMIT_MAX_BUCKETS."""
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "testclient")
    monkeypatch.setenv("RATE_LIMIT_MAX_BUCKETS", "12")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_MAX", "5")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    for i in range(40):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Forwarded-For": f"198.18.0.{i + 1}"},
        )
        assert resp.status_code == 401

    assert rate_limit_service.get_rate_limiter_stats()["bucket_count"] <= 12


# ── B. Right-to-Left X-Forwarded-For & Proxy Security ────────────────────────

def test_right_to_left_xff_blocks_attacker_injected_leftmost_ip(client, monkeypatch, student_a):
    """Rotating leftmost spoofed IPs in X-Forwarded-For must not bypass limit when real client IP is appended on right."""
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "testclient, 10.0.0.5")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_MAX", "2")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    for spoof in ("1.1.1.1", "2.2.2.2"):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Forwarded-For": f"{spoof}, 203.0.113.42, 10.0.0.5"},
        )
        assert resp.status_code == 401

    # Even with a brand new spoofed leftmost IP, right-to-left parsing resolves 203.0.113.42 -> 429
    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "wrong"},
        headers={"X-Forwarded-For": "9.9.9.9, 203.0.113.42, 10.0.0.5"},
    )
    assert blocked.status_code == 429


def test_x_real_ip_honored_only_behind_trusted_proxy(client, monkeypatch, student_a):
    monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
    monkeypatch.setenv("RATE_LIMIT_LOGIN_MAX", "1")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Real-IP": "203.0.113.10"},
        ).status_code
        == 401
    )
    # Rotating X-Real-IP without trusted proxy hits the same socket peer bucket -> 429
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Real-IP": "203.0.113.11"},
        ).status_code
        == 429
    )

    rate_limit_service.reset_rate_limiter()
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "testclient")
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Real-IP": "203.0.113.10"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": student_a.email, "password": "wrong"},
            headers={"X-Real-IP": "203.0.113.11"},
        ).status_code
        == 401
    )


# ── C, D, E. Mutation Coverage, User/IP Isolation, and HTTP 429 + Retry-After ─

def _assert_429_with_retry_after(resp):
    assert resp.status_code == 429
    assert "Retry-After" in resp.headers
    retry_after = int(resp.headers["Retry-After"])
    assert retry_after >= 1


def test_nat_shared_ip_gives_independent_user_buckets_and_no_pii_in_keys(
    client, monkeypatch, department, student_a, student_b
):
    """Two users sharing one campus NAT IP get independent counters, and bucket keys never expose emails."""
    monkeypatch.setenv("RATE_LIMIT_ISSUE_CREATE_MAX", "2")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    payload = {
        "title": "Projector flicker",
        "description": "Screen blinking",
        "scope": "DEPARTMENT_ONLY",
        "academic_department_id": department.id,
        "service_trade": "IT",
        "priority": "MEDIUM",
        "location_room_or_block": "Room 102",
    }

    for _ in range(2):
        assert client.post("/api/v1/issues", json=payload, headers=_auth_header(student_a)).status_code == 200

    blocked_a = client.post("/api/v1/issues", json=payload, headers=_auth_header(student_a))
    _assert_429_with_retry_after(blocked_a)

    # Student B from the exact same NAT IP still succeeds independently
    ok_b = client.post("/api/v1/issues", json=payload, headers=_auth_header(student_b))
    assert ok_b.status_code == 200

    # Bucket keys must never expose emails or raw personal identifiers
    raw_keys = list(rate_limit_service._BUCKETS.keys())
    for key in raw_keys:
        assert student_a.email not in key
        assert student_b.email not in key
        assert "Student A" not in key


def test_unauthenticated_requests_stay_401_then_hit_ip_429(client, monkeypatch):
    """Unauthenticated mutation requests fail with 401 first, then 429 once IP threshold is reached."""
    monkeypatch.setenv("RATE_LIMIT_ISSUE_CREATE_MAX", "2")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    payload = {
        "title": "Unauth",
        "description": "Unauth",
        "scope": "DEPARTMENT_ONLY",
        "academic_department_id": 1,
        "service_trade": "IT",
        "priority": "LOW",
        "location_room_or_block": "R1",
    }
    assert client.post("/api/v1/issues", json=payload).status_code == 401
    assert client.post("/api/v1/issues", json=payload).status_code == 401
    _assert_429_with_retry_after(client.post("/api/v1/issues", json=payload))


def test_all_12_mutation_routes_enforce_configurable_rate_limits_without_bypassing_auth(
    client, db, monkeypatch, department, student_a, student_b, technician_user, hod_user, admin_user
):
    """Verify every Phase 29 mutation route enforces 429 with Retry-After while keeping RBAC intact."""
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RATE_LIMIT_ISSUE_CREATE_MAX", "1")
    monkeypatch.setenv("RATE_LIMIT_COMMENT_MAX", "1")
    monkeypatch.setenv("RATE_LIMIT_UPVOTE_MAX", "1")
    monkeypatch.setenv("RATE_LIMIT_VERIFY_MAX", "1")
    monkeypatch.setenv("RATE_LIMIT_SUGGESTION_MAX", "1")
    monkeypatch.setenv("RATE_LIMIT_STAFF_MUTATION_MAX", "1")
    monkeypatch.setenv("RATE_LIMIT_ADMIN_MUTATION_MAX", "1")

    # 1. POST /api/v1/issues
    issue_payload = {
        "title": "Water Cooler Leak",
        "description": "Corridor puddle",
        "scope": "DEPARTMENT_ONLY",
        "academic_department_id": department.id,
        "service_trade": "PLUMBING",
        "priority": "MEDIUM",
        "location_room_or_block": "Block A",
    }
    r1 = client.post("/api/v1/issues", json=issue_payload, headers=_auth_header(student_a))
    assert r1.status_code == 200
    issue_id = r1.json()["id"]
    _assert_429_with_retry_after(client.post("/api/v1/issues", json=issue_payload, headers=_auth_header(student_a)))

    # 2. POST /api/v1/issues/{id}/comments
    assert (
        client.post(
            f"/api/v1/issues/{issue_id}/comments",
            json={"message": "First comment"},
            headers=_auth_header(student_a),
        ).status_code
        == 200
    )
    _assert_429_with_retry_after(
        client.post(
            f"/api/v1/issues/{issue_id}/comments",
            json={"message": "Spam comment"},
            headers=_auth_header(student_a),
        )
    )

    # 3. POST /api/v1/issues/{id}/upvote
    assert client.post(f"/api/v1/issues/{issue_id}/upvote", headers=_auth_header(student_a)).status_code == 200
    _assert_429_with_retry_after(client.post(f"/api/v1/issues/{issue_id}/upvote", headers=_auth_header(student_a)))

    # 4. POST /api/v1/issues/{id}/verify (set issue RESOLVED cleanly via DB for test setup)
    issue_obj = db.query(Issue).filter(Issue.id == issue_id).first()
    issue_obj.status = "RESOLVED"
    db.commit()
    assert (
        client.post(
            f"/api/v1/issues/{issue_id}/verify",
            json={"action": "REOPEN", "feedback_comment": "Still leaking"},
            headers=_auth_header(student_a),
        ).status_code
        == 200
    )
    _assert_429_with_retry_after(
        client.post(
            f"/api/v1/issues/{issue_id}/verify",
            json={"action": "REOPEN", "feedback_comment": "Flood"},
            headers=_auth_header(student_a),
        )
    )

    # 5. POST /api/v1/suggestions
    s_ok = client.post(
        "/api/v1/suggestions",
        json={"title": "Quiet Zone", "description": "Library quiet zone", "category": "ACADEMIC"},
        headers=_auth_header(student_a),
    )
    assert s_ok.status_code == 200
    sug_id = s_ok.json()["id"]
    _assert_429_with_retry_after(
        client.post(
            "/api/v1/suggestions",
            json={"title": "Spam", "description": "Spam", "category": "ACADEMIC"},
            headers=_auth_header(student_a),
        )
    )

    # 6. POST /api/v1/suggestions/{id}/upvote (student_b has fresh upvote budget, then 429 on 2nd)
    assert client.post(f"/api/v1/suggestions/{sug_id}/upvote", headers=_auth_header(student_b)).status_code == 200
    _assert_429_with_retry_after(
        client.post(f"/api/v1/suggestions/{sug_id}/upvote", headers=_auth_header(student_b))
    )

    # 7. PUT /api/v1/suggestions/{id}/status (student stays 403; hod allowed once then 429)
    assert (
        client.put(
            f"/api/v1/suggestions/{sug_id}/status",
            json={"status": "ACCEPTED"},
            headers=_auth_header(student_b),
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"/api/v1/suggestions/{sug_id}/status",
            json={"status": "ACCEPTED"},
            headers=_auth_header(hod_user),
        ).status_code
        == 200
    )
    _assert_429_with_retry_after(
        client.put(
            f"/api/v1/suggestions/{sug_id}/status",
            json={"status": "DECLINED"},
            headers=_auth_header(hod_user),
        )
    )

    # 8 & 9. PUT /api/v1/staff/issues/{id}/assign & /status (admin vs tech)
    assert (
        client.put(
            f"/api/v1/staff/issues/{issue_id}/assign",
            json={"assigned_technician_id": technician_user.id},
            headers=_auth_header(admin_user),
        ).status_code
        == 200
    )
    _assert_429_with_retry_after(
        client.put(
            f"/api/v1/staff/issues/{issue_id}/assign",
            json={"assigned_technician_id": technician_user.id},
            headers=_auth_header(admin_user),
        )
    )
    assert (
        client.put(
            f"/api/v1/staff/issues/{issue_id}/status",
            json={"status": "IN_PROGRESS"},
            headers=_auth_header(technician_user),
        ).status_code
        == 200
    )
    _assert_429_with_retry_after(
        client.put(
            f"/api/v1/staff/issues/{issue_id}/status",
            json={"status": "IN_PROGRESS"},
            headers=_auth_header(technician_user),
        )
    )

    # 10, 11, 12. Admin endpoints (student stays 403; admin uses 1-per-window admin_mutation budget)
    assert (
        client.post(
            "/api/v1/admin/users",
            json={
                "full_name": "Blocked",
                "email": "blocked_stu@campus.edu",
                "password": "StrongPassword123",
                "role": "TEACHER",
                "academic_department_id": department.id,
            },
            headers=_auth_header(student_a),
        ).status_code
        == 403
    )

    rate_limit_service.reset_rate_limiter()
    assert (
        client.post(
            "/api/v1/admin/users",
            json={
                "full_name": "New Sup",
                "email": "newsup@campus.edu",
                "password": "StrongPassword123",
                "role": "SUPERVISOR",
            },
            headers=_auth_header(admin_user),
        ).status_code
        == 201
    )
    _assert_429_with_retry_after(
        client.post(
            "/api/v1/admin/users",
            json={
                "full_name": "New Sup 2",
                "email": "newsup2@campus.edu",
                "password": "StrongPassword123",
                "role": "SUPERVISOR",
            },
            headers=_auth_header(admin_user),
        )
    )

    rate_limit_service.reset_rate_limiter()
    bc = client.post(
        "/api/v1/admin/broadcasts",
        json={"title": "Alert", "message": "Power check", "scope": "CAMPUS_WIDE"},
        headers=_auth_header(admin_user),
    )
    assert bc.status_code == 200
    bc_id = bc.json()["id"]
    _assert_429_with_retry_after(
        client.post(
            "/api/v1/admin/broadcasts",
            json={"title": "Alert 2", "message": "Power check 2", "scope": "CAMPUS_WIDE"},
            headers=_auth_header(admin_user),
        )
    )

    rate_limit_service.reset_rate_limiter()
    assert client.delete(f"/api/v1/admin/broadcasts/{bc_id}", headers=_auth_header(admin_user)).status_code == 200
    _assert_429_with_retry_after(
        client.delete(f"/api/v1/admin/broadcasts/{bc_id}", headers=_auth_header(admin_user))
    )


# ── F. CIDR Trusted Proxy Support & Isolated Profile/Register Buckets ───────

def test_cidr_trusted_proxy_isolates_register_clients_and_blocks_spoofing(monkeypatch):
    """CIDR entries in TRUSTED_PROXY_IPS isolate real client IPs safely right-to-left."""
    from starlette.requests import Request
    from app import config

    monkeypatch.setenv("TRUSTED_PROXY_IPS", "10.0.0.0/8, 172.16.0.0/12")
    assert config.is_ip_trusted_proxy("10.42.0.5") is True
    assert config.is_ip_trusted_proxy("172.20.1.9") is True
    assert config.is_ip_trusted_proxy("203.0.113.55") is False
    assert config.is_ip_trusted_proxy("invalid-ip") is False

    def _make_req(peer_ip: str, xff: str | None = None) -> Request:
        headers = [(b"x-forwarded-for", xff.encode("latin-1"))] if xff else []
        return Request(
            {
                "type": "http",
                "http_version": "1.1",
                "method": "POST",
                "scheme": "https",
                "path": "/api/v1/auth/register",
                "raw_path": b"/api/v1/auth/register",
                "query_string": b"",
                "headers": headers,
                "client": (peer_ip, 44321),
                "server": ("example.com", 443),
            }
        )

    # Trusted proxy CIDR chain skips internal proxy hops and ignores spoofed leftmost IP
    assert rate_limit_service.get_client_ip(
        _make_req("10.1.2.3", "9.9.9.9, 198.51.100.10, 172.16.0.4")
    ) == "198.51.100.10"
    assert rate_limit_service.get_client_ip(
        _make_req("10.1.2.3", "198.51.100.20, 10.9.9.9")
    ) == "198.51.100.20"
    # Untrusted direct peer cannot spoof X-Forwarded-For
    assert rate_limit_service.get_client_ip(
        _make_req("198.51.100.77", "203.0.113.99")
    ) == "198.51.100.77"


def test_profile_update_does_not_consume_register_rate_limit_and_retry_after_exposed(
    client, monkeypatch, department, student_a
):
    """PATCH /auth/me uses its own bucket and never blocks legitimate POST /auth/register."""
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://campusfix-kali.netlify.app")
    monkeypatch.setenv("RATE_LIMIT_REGISTER_MAX", "1")
    monkeypatch.setenv("RATE_LIMIT_PROFILE_UPDATE_MAX", "1")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    # Exhaust profile update bucket first
    assert (
        client.patch(
            "/api/v1/auth/me",
            json={"designation": "Final Year"},
            headers=_auth_header(student_a),
        ).status_code
        == 200
    )
    _assert_429_with_retry_after(
        client.patch(
            "/api/v1/auth/me",
            json={"designation": "Final Year 2"},
            headers=_auth_header(student_a),
        )
    )

    # Registration must still succeed with its independent quota
    reg_ok = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Legit New Student",
            "email": "legit_new_student@campus.edu",
            "password": "StrongPassword123!",
            "role": "STUDENT",
            "academic_department_id": department.id,
        },
        headers={"Origin": "https://campusfix-kali.netlify.app"},
    )
    assert reg_ok.status_code == 200
    assert "retry-after" in (reg_ok.headers.get("access-control-expose-headers") or "").lower()

    # Actual abuse on registration is still throttled with Retry-After
    reg_blocked = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Second Student",
            "email": "second_student@campus.edu",
            "password": "StrongPassword123!",
            "role": "STUDENT",
            "academic_department_id": department.id,
        },
        headers={"Origin": "https://campusfix-kali.netlify.app"},
    )
    _assert_429_with_retry_after(reg_blocked)
    assert "retry-after" in (reg_blocked.headers.get("access-control-expose-headers") or "").lower()
