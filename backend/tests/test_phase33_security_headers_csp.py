"""
Phase 33 Regression Tests:
HTTP Security Headers, Report-Only CSP, Production-Only HSTS, CORS & Auth Compatibility.
"""

import io
from fastapi.testclient import TestClient
import pytest

from app import config as app_config
from app import main as app_main
from tests.conftest import _auth_header

VALID_PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


def _assert_baseline_security_headers(headers):
    assert headers.get("X-Content-Type-Options") == "nosniff"
    assert headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert headers.get("X-Frame-Options") == "DENY"
    assert headers.get("Permissions-Policy") == (
        "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    )
    csp_ro = headers.get("Content-Security-Policy-Report-Only", "")
    assert "default-src 'self'" in csp_ro
    assert "script-src 'self'" in csp_ro
    assert "style-src 'self' https://fonts.googleapis.com" in csp_ro
    assert "font-src 'self' https://fonts.gstatic.com" in csp_ro
    assert "img-src 'self' blob:" in csp_ro
    assert "'unsafe-inline'" not in csp_ro
    assert "'unsafe-eval'" not in csp_ro
    assert "*" not in csp_ro
    assert "Content-Security-Policy" not in headers


# ── 1 & 2. Normal and Error Responses Include Security Headers ───────────────

def test_security_headers_present_on_normal_responses(client):
    """Normal API endpoints return baseline security headers and Report-Only CSP."""
    for path in ("/", "/api/v1/health", "/api/v1/departments"):
        resp = client.get(path)
        assert resp.status_code == 200
        _assert_baseline_security_headers(resp.headers)


def test_security_headers_present_on_error_responses(client, monkeypatch, student_a):
    """401, 404, 422, and middleware 400/403 responses all include security headers."""
    # 401 unauthorized
    r_401 = client.get("/api/v1/auth/me")
    assert r_401.status_code == 401
    _assert_baseline_security_headers(r_401.headers)

    # 404 non-existent issue
    r_404 = client.get("/api/v1/issues/999999", headers=_auth_header(student_a))
    assert r_404.status_code == 404
    _assert_baseline_security_headers(r_404.headers)

    # 422 validation error
    r_422 = client.post("/api/v1/auth/login", json={"email": "only@email"})
    assert r_422.status_code == 422
    _assert_baseline_security_headers(r_422.headers)

    # 403 CSRF untrusted origin (caught inside csrf_and_origin_protection)
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://campusfix.edu")
    r_403 = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "password123"},
        headers={"Origin": "https://evil.example.com"},
    )
    assert r_403.status_code == 403
    _assert_baseline_security_headers(r_403.headers)

    # 400 Untrusted host (caught inside csrf_and_origin_protection)
    monkeypatch.setenv("ALLOWED_HOSTS", "portal.campus.edu")
    r_400 = client.get("/api/v1/health", headers={"Host": "evil.example.com"})
    assert r_400.status_code == 400
    _assert_baseline_security_headers(r_400.headers)


# ── 3. CSP Configuration & Toggle ────────────────────────────────────────────

def test_csp_report_only_configuration_and_toggle(client, monkeypatch):
    """CSP_REPORT_ONLY_POLICY and SECURITY_HEADERS_ENABLED respect explicit configuration."""
    custom_csp = "default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'"
    monkeypatch.setenv("CSP_REPORT_ONLY_POLICY", custom_csp)
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.headers.get("Content-Security-Policy-Report-Only") == custom_csp

    monkeypatch.setenv("SECURITY_HEADERS_ENABLED", "false")
    disabled_resp = client.get("/api/v1/health")
    assert disabled_resp.status_code == 200
    assert "Content-Security-Policy-Report-Only" not in disabled_resp.headers
    assert "X-Frame-Options" not in disabled_resp.headers


# ── 4 & 5. HSTS Local HTTP Absence vs. Production HTTPS Presence ─────────────

def test_hsts_absent_in_local_http_demo_and_spoofed_proxy_modes(client, monkeypatch):
    """HSTS must never be sent over local HTTP, in demo mode, or on spoofed forwarded headers."""
    # Default HTTP testclient
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    assert "Strict-Transport-Security" not in resp.headers

    # Localhost / 127.0.0.1 over https scheme in test still stays non-HSTS
    with TestClient(app_main.app, base_url="https://127.0.0.1:8000") as local_client:
        local_resp = local_client.get("/api/v1/health")
        assert local_resp.status_code == 200
        assert "Strict-Transport-Security" not in local_resp.headers

    # Untrusted peer spoofing X-Forwarded-Proto: https must NOT trigger HSTS
    monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
    spoof_resp = client.get(
        "/api/v1/health",
        headers={"Host": "portal.campus.edu", "X-Forwarded-Proto": "https"},
    )
    assert spoof_resp.status_code == 200
    assert "Strict-Transport-Security" not in spoof_resp.headers

    # Demo mode must never emit HSTS even behind https host
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    with TestClient(app_main.app, base_url="https://portal.campus.edu") as demo_client:
        demo_resp = demo_client.get("/api/v1/health")
        assert demo_resp.status_code == 200
        assert "Strict-Transport-Security" not in demo_resp.headers


def test_hsts_enabled_only_in_production_https_and_without_subdomains_or_preload(monkeypatch):
    """Production HTTPS emits Strict-Transport-Security without includeSubDomains or preload."""
    monkeypatch.delenv("CAMPUS_FIX_DEMO", raising=False)
    monkeypatch.delenv("HSTS_ENABLED", raising=False)

    # Direct production HTTPS request
    with TestClient(app_main.app, base_url="https://portal.campus.edu") as https_client:
        resp = https_client.get("/api/v1/health")
        assert resp.status_code == 200
        hsts = resp.headers.get("Strict-Transport-Security", "")
        assert hsts == "max-age=31536000"
        assert "includeSubDomains" not in hsts
        assert "preload" not in hsts

        # Explicit HSTS_ENABLED=false disables HSTS cleanly
        monkeypatch.setenv("HSTS_ENABLED", "false")
        disabled_resp = https_client.get("/api/v1/health")
        assert "Strict-Transport-Security" not in disabled_resp.headers

    # Trusted proxy terminating TLS forwarding X-Forwarded-Proto: https
    monkeypatch.delenv("HSTS_ENABLED", raising=False)
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "testclient")
    with TestClient(app_main.app) as proxied_client:
        proxied_resp = proxied_client.get(
            "/api/v1/health",
            headers={
                "X-Forwarded-Proto": "https",
                "X-Forwarded-Host": "portal.campus.edu",
            },
        )
        assert proxied_resp.status_code == 200
        assert proxied_resp.headers.get("Strict-Transport-Security") == "max-age=31536000"


# ── 6, 7, 8. CORS, Cookies, CSRF, Bearer & Core Endpoints Compatibility ───────

def test_cors_and_cookie_csrf_bearer_and_upload_workflows_preserved(
    client, monkeypatch, tmp_path, department, student_a
):
    """Security headers middleware preserves CORS preflight, cookie+CSRF auth, Bearer auth, and uploads."""
    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://portal.campus.edu")
    monkeypatch.setattr(app_config, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(app_main, "UPLOAD_DIR", tmp_path)

    # CORS allowed preflight preserves CORS headers + adds security headers
    preflight_ok = client.options(
        "/api/v1/issues",
        headers={
            "Origin": "https://portal.campus.edu",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type, X-CSRF-Token",
        },
    )
    assert preflight_ok.status_code == 200
    assert preflight_ok.headers.get("access-control-allow-origin") == "https://portal.campus.edu"
    _assert_baseline_security_headers(preflight_ok.headers)

    # Disallowed CORS origin remains blocked
    preflight_bad = client.options(
        "/api/v1/issues",
        headers={
            "Origin": "https://attacker.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert preflight_bad.status_code == 400
    assert "access-control-allow-origin" not in preflight_bad.headers
    _assert_baseline_security_headers(preflight_bad.headers)

    # Browser Cookie Login -> Authenticated Upload (with CSRF) -> Logout
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "password123"},
        headers={"Origin": "https://portal.campus.edu"},
    )
    assert login_resp.status_code == 200
    _assert_baseline_security_headers(login_resp.headers)
    csrf_token = login_resp.json()["csrf_token"]
    assert app_config.SESSION_COOKIE_NAME in client.cookies

    upload_resp = client.post(
        "/api/v1/uploads",
        files={"file": ("evidence.png", io.BytesIO(VALID_PNG_BYTES), "image/png")},
        headers={"Origin": "https://portal.campus.edu", "X-CSRF-Token": csrf_token},
    )
    assert upload_resp.status_code == 200
    _assert_baseline_security_headers(upload_resp.headers)

    logout_resp = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": "https://portal.campus.edu", "X-CSRF-Token": csrf_token},
    )
    assert logout_resp.status_code == 200
    _assert_baseline_security_headers(logout_resp.headers)

    # Bearer authentication continues working normally
    me_bearer = client.get("/api/v1/auth/me", headers=_auth_header(student_a))
    assert me_bearer.status_code == 200
    _assert_baseline_security_headers(me_bearer.headers)
