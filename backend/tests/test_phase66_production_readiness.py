"""
Phase 66 Tests: Production configuration hardening, PostgreSQL readiness helpers,
configurable UPLOAD_DIR, CIDR trusted-proxy validation, API docs gating, and
deployment artifact integrity checks (no secrets baked in).
"""

from pathlib import Path

import pytest

from app import config as app_config
from app import database as app_db
from app import main as app_main

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_resolve_upload_dir_honors_env_var_and_creates_dir(tmp_path, monkeypatch):
    custom_dir = tmp_path / "persistent_uploads"
    assert not custom_dir.exists()
    monkeypatch.setenv("UPLOAD_DIR", str(custom_dir))
    resolved = app_config.resolve_upload_dir(tmp_path)
    assert resolved == custom_dir
    assert custom_dir.is_dir()

    monkeypatch.delenv("UPLOAD_DIR", raising=False)
    default_dir = app_config.resolve_upload_dir(tmp_path)
    assert default_dir == tmp_path / "uploads"
    assert default_dir.is_dir()


def test_normalize_database_url_for_paas_postgres():
    assert app_config.normalize_database_url("postgres://u:p@db.example:5432/cf") == "postgresql://u:p@db.example:5432/cf"
    assert app_config.normalize_database_url("postgresql+psycopg://u:p@db:5432/cf") == "postgresql+psycopg://u:p@db:5432/cf"
    assert app_config.normalize_database_url("sqlite:///./campus_fix.db") == "sqlite:///./campus_fix.db"


def test_engine_kwargs_differentiate_sqlite_and_postgres(monkeypatch):
    sq = app_db._build_engine_kwargs("sqlite:///tmp/test.db")
    assert sq["connect_args"] == {"check_same_thread": False, "timeout": 30}
    assert sq["pool_pre_ping"] is True

    monkeypatch.setenv("DB_POOL_SIZE", "15")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "25")
    monkeypatch.setenv("DB_POOL_RECYCLE", "900")
    pg = app_db._build_engine_kwargs("postgresql+psycopg://user:pass@localhost:5432/campusfix")
    assert "connect_args" not in pg
    assert pg["pool_pre_ping"] is True
    assert pg["pool_size"] == 15
    assert pg["max_overflow"] == 25
    assert pg["pool_recycle"] == 900


def test_api_docs_gating_and_secret_validation_in_production(monkeypatch):
    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert app_config.is_api_docs_enabled() is False

    monkeypatch.setenv("ENABLE_API_DOCS", "true")
    assert app_config.is_api_docs_enabled() is True

    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "development")
    assert app_config.is_api_docs_enabled() is True

    with pytest.raises(RuntimeError):
        app_config.validate_secret_key(None, demo_mode=False)
    with pytest.raises(RuntimeError):
        app_config.validate_secret_key("too-short", demo_mode=False)
    strong = "a" * 32
    assert app_config.validate_secret_key(strong, demo_mode=False) == strong


def test_trusted_proxy_ip_supports_exact_and_cidr_and_fails_closed(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1,172.16.0.0/12,not-an-ip")
    assert app_main._is_trusted_proxy_ip("127.0.0.1") is True
    assert app_main._is_trusted_proxy_ip("172.18.0.5") is True
    assert app_main._is_trusted_proxy_ip("203.0.113.9") is False
    assert app_main._is_trusted_proxy_ip("") is False

    monkeypatch.setenv("TRUSTED_PROXY_IPS", "")
    assert app_main._is_trusted_proxy_ip("127.0.0.1") is False


def test_deployment_artifacts_exist_and_contain_no_secrets_or_db_leaks():
    dockerfile = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    dockerignore = (REPO_ROOT / "backend" / ".dockerignore").read_text(encoding="utf-8")
    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    nginx_prod = (REPO_ROOT / "deploy" / "nginx.campusfix.conf.example").read_text(encoding="utf-8")
    nginx_docker = (REPO_ROOT / "deploy" / "nginx.docker.conf").read_text(encoding="utf-8")
    env_example = (REPO_ROOT / "backend" / ".env.example").read_text(encoding="utf-8")
    deployment_md = (REPO_ROOT / "DEPLOYMENT.md").read_text(encoding="utf-8")

    # Dockerfile safety
    assert "USER campusfix" in dockerfile
    assert "AUTO_CREATE_DB_SCHEMA=false" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "UPLOAD_DIR=/data/uploads" in dockerfile

    # .dockerignore excludes local secrets, DBs, and uploads
    for pattern in (".env", "*.db", "uploads/", "tests/"):
        assert pattern in dockerignore

    # docker-compose enforces required secrets (never hardcoded) and single SLA worker
    assert "${SECRET_KEY:?" in compose
    assert "${POSTGRES_PASSWORD:?" in compose
    assert "replicas: 1" in compose
    assert "SLA_MONITOR_ENABLED: \"false\"" in compose

    # Nginx upload size matches backend 10 MB + overhead
    assert "client_max_body_size 12m;" in nginx_prod
    assert "client_max_body_size 12m;" in nginx_docker

    # Docs and env template reference current migration head 0006_seed_official_departments & UPLOAD_DIR
    assert "0006_seed_official_departments" in deployment_md
    assert "UPLOAD_DIR=" in env_example
    assert "RATE_LIMIT_NOTIFICATION_MAX=60" in env_example
    assert (REPO_ROOT / "deploy" / "backup_sqlite.py").is_file()
