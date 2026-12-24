"""
Phase 49 Regression Tests:
CSP connect-src alignment, wildcard/injection rejection, reverse-proxy deployment templates,
and frontend HTML early-guard/CSP readiness.
"""

from pathlib import Path
from app import config as app_config
from tests.conftest import _auth_header


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_csp_connect_src_defaults_strict_self_and_supports_configured_api_origins(client, monkeypatch):
    """Default CSP keeps connect-src 'self', while CSP_CONNECT_SRC_ORIGINS cleanly allows explicit API origins."""
    monkeypatch.delenv("CSP_REPORT_ONLY_POLICY", raising=False)
    monkeypatch.delenv("CSP_CONNECT_SRC_ORIGINS", raising=False)

    default_resp = client.get("/api/v1/health")
    assert default_resp.status_code == 200
    csp_default = default_resp.headers.get("Content-Security-Policy-Report-Only", "")
    assert "connect-src 'self';" in csp_default
    assert "script-src 'self';" in csp_default
    assert "object-src 'none';" in csp_default
    assert "base-uri 'self';" in csp_default
    assert "frame-ancestors 'none'" in csp_default
    assert "https://fonts.googleapis.com" in csp_default
    assert "https://fonts.gstatic.com" in csp_default
    assert "img-src 'self' blob:;" in csp_default
    assert "*" not in csp_default

    monkeypatch.setenv(
        "CSP_CONNECT_SRC_ORIGINS",
        "https://api.campus.edu/, https://uploads.campus.edu, https://api.campus.edu",
    )
    cross_resp = client.get("/api/v1/health")
    assert cross_resp.status_code == 200
    csp_cross = cross_resp.headers.get("Content-Security-Policy-Report-Only", "")
    assert "connect-src 'self' https://api.campus.edu https://uploads.campus.edu;" in csp_cross
    assert "script-src 'self';" in csp_cross
    assert "object-src 'none';" in csp_cross
    assert "base-uri 'self';" in csp_cross
    assert "frame-ancestors 'none'" in csp_cross
    assert "*" not in csp_cross
    assert "'unsafe-inline'" not in csp_cross
    assert "'unsafe-eval'" not in csp_cross


def test_csp_connect_src_rejects_wildcards_paths_and_injection_attempts(client, monkeypatch):
    """Wildcards, javascript: URLs, path/query tokens, userinfo, and semicolons must never enter CSP."""
    monkeypatch.delenv("CSP_REPORT_ONLY_POLICY", raising=False)
    monkeypatch.setenv(
        "CSP_CONNECT_SRC_ORIGINS",
        "*, https://*.campus.edu, javascript:alert(1), https://api.campus.edu/api;script-src 'unsafe-inline', https://user@api.campus.edu, ftp://files.campus.edu, https://valid-api.campus.edu:8443",
    )

    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    csp = resp.headers.get("Content-Security-Policy-Report-Only", "")
    assert "connect-src 'self' https://valid-api.campus.edu:8443;" in csp
    assert "*" not in csp
    assert "javascript:" not in csp
    assert "'unsafe-inline'" not in csp
    assert "user@" not in csp


def test_reverse_proxy_templates_and_deployment_docs_cover_html_csp_and_uploads():
    """Reverse proxy templates and DEPLOYMENT.md enforce HTML CSP/security headers, HTTPS, and /api + /uploads proxying."""
    nginx_conf = (REPO_ROOT / "deploy" / "nginx.campusfix.conf.example").read_text(encoding="utf-8")
    caddy_conf = (REPO_ROOT / "deploy" / "Caddyfile.example").read_text(encoding="utf-8")
    deploy_doc = (REPO_ROOT / "DEPLOYMENT.md").read_text(encoding="utf-8")

    for name, content in [("nginx", nginx_conf), ("caddy", caddy_conf)]:
        assert "/api/" in content, f"{name} must proxy /api/"
        assert "/uploads/" in content, f"{name} must proxy /uploads/"
        assert "X-Content-Type-Options" in content
        assert "Referrer-Policy" in content
        assert "X-Frame-Options" in content
        assert "Permissions-Policy" in content
        assert "Strict-Transport-Security" in content
        assert "Content-Security-Policy-Report-Only" in content
        assert "script-src 'self'" in content
        assert "object-src 'none'" in content
        assert "base-uri 'self'" in content
        assert "frame-ancestors 'none'" in content
        assert "https://fonts.googleapis.com" in content
        assert "https://fonts.gstatic.com" in content
        assert "img-src 'self' blob:" in content
        assert "'unsafe-inline'" not in content
        assert "'unsafe-eval'" not in content
        assert "default-src *" not in content

    assert "return 301 https://" in nginx_conf
    assert "X-Forwarded-Proto" in nginx_conf
    assert "X-Forwarded-Host" in nginx_conf
    assert "X-Request-ID" in nginx_conf

    assert "CSP_CONNECT_SRC_ORIGINS" in deploy_doc
    assert "CORS_ALLOWED_ORIGINS" in deploy_doc
    assert "ALLOWED_HOSTS" in deploy_doc
    assert "TRUSTED_PROXY_IPS" in deploy_doc
    assert "COOKIE_SECURE" in deploy_doc
    assert "COOKIE_SAMESITE" in deploy_doc
    assert "X-CSRF-Token" in deploy_doc


def test_cookie_csrf_still_works_when_cross_origin_csp_configured(client, monkeypatch, student_a):
    """Cross-origin CSP alignment preserves HttpOnly cookie login, CSRF protection, and /auth/me."""
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://portal.campus.edu")
    monkeypatch.setenv("CSP_CONNECT_SRC_ORIGINS", "https://api.campus.edu")

    login = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "password123"},
        headers={"Origin": "https://portal.campus.edu"},
    )
    assert login.status_code == 200
    assert "https://api.campus.edu" in login.headers.get("Content-Security-Policy-Report-Only", "")
    csrf_tok = login.json()["csrf_token"]
    assert app_config.SESSION_COOKIE_NAME in client.cookies

    me = client.get("/api/v1/auth/me", headers={"Origin": "https://portal.campus.edu"})
    assert me.status_code == 200
    assert me.json()["role"] == "STUDENT"

    logout_no_csrf = client.post("/api/v1/auth/logout", headers={"Origin": "https://portal.campus.edu"})
    assert logout_no_csrf.status_code == 403

    logout_ok = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": "https://portal.campus.edu", "X-CSRF-Token": csrf_tok},
    )
    assert logout_ok.status_code == 200
    assert client.get("/api/v1/auth/me", headers={"Origin": "https://portal.campus.edu"}).status_code == 401
    assert client.get("/api/v1/auth/me", headers=_auth_header(student_a)).status_code == 200
