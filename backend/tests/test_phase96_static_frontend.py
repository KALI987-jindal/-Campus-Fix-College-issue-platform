"""
Phase 96 Tests: Opt-In Secure Same-Origin Frontend Serving (SERVE_FRONTEND_STATIC).

Verifies:
- Default disabled mode preserves existing JSON GET / response and returns 404 for static paths.
- Enabled mode (isolated subprocess importing real app.main) serves /, all 5 allowlisted HTML pages,
  /css/*, /js/*, and /favicon.svg with security headers and CSP Report-Only (connect-src 'self').
- frontend/tests/ and arbitrary files remain unreachable (404).
- Path traversal attempts cannot read files outside frontend/css or frontend/js.
- /api/v1/health remains functional and /uploads/{filename} remains authenticated.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

from app import config as app_config
from app import main as app_main

BACKEND_DIR = Path(__file__).resolve().parent.parent

HTML_PAGES = (
    "index.html",
    "student-dashboard.html",
    "teacher-dashboard.html",
    "admin-dashboard.html",
    "technician-workboard.html",
)


def test_config_default_disabled_and_bool_parsing(monkeypatch):
    monkeypatch.delenv("SERVE_FRONTEND_STATIC", raising=False)
    assert app_config.is_serve_frontend_static_enabled() is False

    for truthy in ("1", "true", "TRUE", "yes", "on"):
        monkeypatch.setenv("SERVE_FRONTEND_STATIC", truthy)
        assert app_config.is_serve_frontend_static_enabled() is True

    for falsy in ("0", "false", "no", "off", ""):
        monkeypatch.setenv("SERVE_FRONTEND_STATIC", falsy)
        assert app_config.is_serve_frontend_static_enabled() is False


def test_default_disabled_mode_preserves_json_root_and_hides_static_assets(client, monkeypatch):
    monkeypatch.delenv("SERVE_FRONTEND_STATIC", raising=False)

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.json()["app"] == "CampusFix API"

    for static_path in (
        "/index.html",
        "/student-dashboard.html",
        "/css/style.css",
        "/js/api.js",
        "/favicon.svg",
        "/tests/test_auth_guards.test.js",
    ):
        assert client.get(static_path).status_code == 404, static_path

    health_resp = client.get("/api/v1/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "healthy"


def test_resolve_safe_frontend_file_blocks_traversal():
    with pytest.raises(Exception) as exc_info:
        app_main._resolve_safe_frontend_file(app_main.FRONTEND_DIR, "../backend/app/config.py")
    assert getattr(exc_info.value, "status_code", None) == 404

    with pytest.raises(Exception) as exc_info_tests:
        app_main._resolve_safe_frontend_file(app_main.FRONTEND_DIR, "nonexistent.html")
    assert getattr(exc_info_tests.value, "status_code", None) == 404


def test_enabled_mode_serves_allowlisted_assets_headers_and_protects_routes_in_isolation(tmp_path):
    """Import real app.main in an isolated subprocess with SERVE_FRONTEND_STATIC=true."""
    scratch_db = tmp_path / "p96_static_test.db"
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("SERVE_FRONTEND_STATIC", "CAMPUS_FIX_DEMO", "DATABASE_URL", "SECRET_KEY")
    }
    env["SERVE_FRONTEND_STATIC"] = "true"
    env["CAMPUS_FIX_DEMO"] = "0"
    env["ENVIRONMENT"] = "development"
    env["SECRET_KEY"] = secrets.token_hex(32)
    env["DATABASE_URL"] = f"sqlite:///{scratch_db.as_posix()}"

    probe_script = r"""
import json
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app

eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=eng)
Sess = sessionmaker(autocommit=False, autoflush=False, bind=eng)

def _override():
    with Sess() as s:
        yield s

app.dependency_overrides[get_db] = _override
results = {}
with TestClient(app) as client:
    for path in (
        "/",
        "/index.html",
        "/student-dashboard.html",
        "/teacher-dashboard.html",
        "/admin-dashboard.html",
        "/technician-workboard.html",
        "/favicon.svg",
        "/css/style.css",
        "/js/api.js",
        "/tests/test_auth_guards.test.js",
        "/frontend/tests/test_auth_guards.test.js",
        "/css/../tests/test_auth_guards.test.js",
        "/css/%2e%2e/tests/test_auth_guards.test.js",
        "/js/%2e%2e/index.html",
        "/css/%2e%2e/index.html",
        "/js/%2e%2e/..%2fbackend/app/config.py",
        "/api/v1/health",
        "/uploads/nonexistent.png",
        "/api/v1/admin/dashboard",
    ):
        r = client.get(path)
        results[path] = {
            "status": r.status_code,
            "content_type": r.headers.get("content-type", ""),
            "x_content_type_options": r.headers.get("x-content-type-options"),
            "x_frame_options": r.headers.get("x-frame-options"),
            "referrer_policy": r.headers.get("referrer-policy"),
            "permissions_policy": r.headers.get("permissions-policy"),
            "csp_ro": r.headers.get("content-security-policy-report-only", ""),
            "is_html_marker": "<!doctype html>" in r.text[:200].lower(),
        }
app.dependency_overrides.clear()
eng.dispose()
print("P96_JSON:" + json.dumps(results))
"""

    proc = subprocess.run(
        [sys.executable, "-c", probe_script],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    marker_lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("P96_JSON:")]
    assert len(marker_lines) == 1, proc.stdout
    data = json.loads(marker_lines[0][len("P96_JSON:") :])

    # Root and all 5 allowlisted HTML pages return 200 HTML with full security headers and strict CSP
    for page_path in ("/", *[f"/{p}" for p in HTML_PAGES]):
        entry = data[page_path]
        assert entry["status"] == 200, page_path
        assert "text/html" in entry["content_type"], page_path
        assert entry["is_html_marker"] is True, page_path
        assert entry["x_content_type_options"] == "nosniff", page_path
        assert entry["x_frame_options"] == "DENY", page_path
        assert entry["referrer_policy"] == "strict-origin-when-cross-origin", page_path
        assert entry["permissions_policy"], page_path
        assert "connect-src 'self'" in entry["csp_ro"], page_path
        assert "script-src 'self'" in entry["csp_ro"], page_path

    # Allowlisted CSS, JS, and favicon return 200 with security headers
    assert data["/favicon.svg"]["status"] == 200
    assert "svg" in data["/favicon.svg"]["content_type"]
    assert data["/css/style.css"]["status"] == 200
    assert "css" in data["/css/style.css"]["content_type"]
    assert data["/css/style.css"]["x_content_type_options"] == "nosniff"
    assert data["/js/api.js"]["status"] == 200
    assert "javascript" in data["/js/api.js"]["content_type"]
    assert data["/js/api.js"]["x_content_type_options"] == "nosniff"

    # frontend/tests/ and traversal attempts are strictly blocked (404)
    for blocked_path in (
        "/tests/test_auth_guards.test.js",
        "/frontend/tests/test_auth_guards.test.js",
        "/css/../tests/test_auth_guards.test.js",
        "/css/%2e%2e/tests/test_auth_guards.test.js",
        "/js/%2e%2e/index.html",
        "/css/%2e%2e/index.html",
        "/js/%2e%2e/..%2fbackend/app/config.py",
    ):
        assert data[blocked_path]["status"] == 404, blocked_path

    # Existing health, upload auth, and API auth protection stay intact
    assert data["/api/v1/health"]["status"] == 200
    assert data["/uploads/nonexistent.png"]["status"] == 401
    assert data["/api/v1/admin/dashboard"]["status"] == 401
