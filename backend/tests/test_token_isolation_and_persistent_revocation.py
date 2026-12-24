"""
Phase 25 Regression & Security Tests:
1. Browser login/register JSON responses never expose access_token or JWTs
2. Controlled non-browser Bearer token endpoint (POST /api/v1/auth/token) blocks browser origins
3. Persistent DB-backed session revocation (revoked_tokens) survives simulated server restarts
4. Missing/invalid jti claims fail closed with HTTP 401
5. Alembic 0003_revoked_tokens scratch DB upgrade/downgrade verification
"""

from datetime import datetime, timedelta, timezone
import jwt
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from alembic import command
from alembic.config import Config

from app.config import SECRET_KEY, ALGORITHM
from app.database import get_db
from app.main import app
from app.models.interactions import RevokedToken
from app.models.user import User


def _contains_jwt_like_value(obj) -> bool:
    """Detect whether any response JSON value looks like a signed JWT (header.payload.sig)."""
    if isinstance(obj, dict):
        return any(_contains_jwt_like_value(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_contains_jwt_like_value(v) for v in obj)
    if isinstance(obj, str) and obj.startswith("eyJ") and obj.count(".") == 2:
        return True
    return False


def test_browser_login_and_register_never_expose_access_token_in_json(client, department, student_a):
    """Browser login and registration issue HttpOnly cookies and omit access_token from JSON."""
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": student_a.email, "password": "password123"},
    )
    assert login_resp.status_code == 200
    login_data = login_resp.json()
    assert "access_token" not in login_data
    assert "token_type" not in login_data
    assert not _contains_jwt_like_value(login_data)
    assert login_data["authenticated"] is True
    assert login_data["user_id"] == student_a.id
    assert login_data["email"] == student_a.email
    assert login_data["role"] == "STUDENT"
    assert login_data["academic_department_id"] == department.id
    assert login_data["academic_department_name"] == department.name
    assert "campus_fix_session" in login_resp.cookies
    assert "campus_fix_csrf" in login_resp.cookies

    reg_resp = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Cookie Only Student",
            "email": "cookieonly@campus.edu",
            "password": "StrongPassword123",
            "role": "STUDENT",
            "academic_department_id": department.id,
        },
    )
    assert reg_resp.status_code == 200
    reg_data = reg_resp.json()
    assert "access_token" not in reg_data
    assert "token_type" not in reg_data
    assert not _contains_jwt_like_value(reg_data)
    assert reg_data["authenticated"] is True
    assert reg_data["email"] == "cookieonly@campus.edu"
    assert reg_data["role"] == "STUDENT"
    assert "campus_fix_session" in reg_resp.cookies
    assert "campus_fix_csrf" in reg_resp.cookies


def test_non_browser_token_endpoint_works_for_api_clients_and_blocks_browser_requests(
    client, monkeypatch, student_a
):
    """POST /api/v1/auth/token issues Bearer tokens only when explicitly enabled and non-browser."""
    monkeypatch.setenv("ALLOW_NON_BROWSER_BEARER_TOKEN", "1")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://portal.campus.edu")

    # Browser requests (Origin, Referer, or Sec-Fetch-Site) must be blocked
    for hdrs in (
        {"Origin": "https://portal.campus.edu"},
        {"Referer": "https://portal.campus.edu/index.html"},
        {"Sec-Fetch-Site": "same-origin"},
    ):
        blocked = client.post(
            "/api/v1/auth/token",
            json={"email": student_a.email, "password": "password123"},
            headers=hdrs,
        )
        assert blocked.status_code == 403

    # Non-browser CLI/API call succeeds without browser headers and grants Bearer access
    tok_resp = client.post(
        "/api/v1/auth/token",
        json={"email": student_a.email, "password": "password123"},
    )
    assert tok_resp.status_code == 200
    tok_data = tok_resp.json()
    assert isinstance(tok_data["access_token"], str) and len(tok_data["access_token"]) > 10
    assert tok_data["token_type"] == "bearer"
    assert "campus_fix_session" not in tok_resp.cookies

    me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {tok_data['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["id"] == student_a.id


def test_persistent_revocation_survives_simulated_restart_on_scratch_sqlite(tmp_path, monkeypatch):
    """
    Revoking a session persists the jti in the database (revoked_tokens table),
    so replaying the cookie or Bearer token against a new DB session/worker still returns 401.
    """
    from fastapi.testclient import TestClient
    from app.database import Base
    from app.models.department import Department
    from app.services.auth_service import hash_password

    monkeypatch.setenv("CAMPUS_FIX_DEMO", "1")
    monkeypatch.setenv("ALLOW_NON_BROWSER_BEARER_TOKEN", "1")
    scratch_db = tmp_path / "persistent_revocation_scratch.db"
    engine = sa.create_engine(
        f"sqlite:///{scratch_db.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    with SessionFactory() as seed_db:
        dept = Department(name="CS", code="CS", building_name="Block 1")
        seed_db.add(dept)
        seed_db.flush()
        user = User(
            full_name="Persist User",
            email="persist@campus.edu",
            hashed_password=hash_password("StrongPassword123"),
            role="STUDENT",
            academic_department_id=dept.id,
        )
        seed_db.add(user)
        seed_db.commit()

    def _get_scratch_db():
        s = SessionFactory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _get_scratch_db
    try:
        with TestClient(app, base_url="http://127.0.0.1:8000") as c1:
            login = c1.post(
                "/api/v1/auth/login",
                json={"email": "persist@campus.edu", "password": "StrongPassword123"},
            )
            assert login.status_code == 200
            raw_cookie = login.cookies.get("campus_fix_session")
            csrf = login.cookies.get("campus_fix_csrf")
            assert raw_cookie and csrf

            # Logout cookie session
            assert c1.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200

        # Non-browser API client acquires Bearer token and logs out
        with TestClient(app, base_url="http://127.0.0.1:8000") as api_client:
            tok_resp = api_client.post(
                "/api/v1/auth/token",
                json={"email": "persist@campus.edu", "password": "StrongPassword123"},
            )
            assert tok_resp.status_code == 200
            bearer_jwt = tok_resp.json()["access_token"]
            assert (
                api_client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {bearer_jwt}"}).status_code
                == 200
            )

        # Simulate multi-worker / server restart with fresh engine pointing to the same scratch DB file
        engine.dispose()
        engine2 = sa.create_engine(
            f"sqlite:///{scratch_db.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        SessionFactory2 = sessionmaker(autocommit=False, autoflush=False, bind=engine2)

        def _get_scratch_db_2():
            s = SessionFactory2()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_db] = _get_scratch_db_2
        with SessionFactory2() as verify_db:
            assert verify_db.query(RevokedToken).count() == 2

        with TestClient(app, base_url="http://127.0.0.1:8000") as c2:
            c2.cookies.set("campus_fix_session", raw_cookie)
            assert c2.get("/api/v1/auth/me").status_code == 401
            assert (
                c2.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bearer_jwt}"}).status_code
                == 401
            )
        engine2.dispose()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("bad_jti", [None, "", "   ", 12345, True])
def test_missing_or_invalid_jti_fails_closed(client, student_a, bad_jti):
    """Any JWT lacking a valid string jti claim must fail closed with HTTP 401."""
    payload = {
        "sub": str(student_a.id),
        "role": student_a.role,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
    }
    if bad_jti is not None:
        payload["jti"] = bad_jti
    token = jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

    bearer_resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert bearer_resp.status_code == 401

    client.cookies.set("campus_fix_session", token)
    cookie_resp = client.get("/api/v1/auth/me")
    assert cookie_resp.status_code == 401


def test_alembic_0003_revoked_tokens_migration_scratch_upgrade_downgrade(tmp_path):
    """Migration 0003 creates revoked_tokens on scratch DB and downgrades cleanly back to 0002."""
    from pathlib import Path

    alembic_ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    scratch_db = tmp_path / "scratch_0003.db"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{scratch_db.as_posix()}")

    command.upgrade(cfg, "0002_upvote_uniques_and_indexes")
    command.upgrade(cfg, "head")

    engine = sa.create_engine(f"sqlite:///{scratch_db.as_posix()}")
    insp = sa.inspect(engine)
    assert "revoked_tokens" in insp.get_table_names()
    idx_names = {ix["name"] for ix in insp.get_indexes("revoked_tokens")}
    assert "ix_revoked_tokens_jti" in idx_names
    assert "ix_revoked_tokens_expires_at" in idx_names
    engine.dispose()

    command.downgrade(cfg, "0002_upvote_uniques_and_indexes")
    engine_down = sa.create_engine(f"sqlite:///{scratch_db.as_posix()}")
    assert "revoked_tokens" not in sa.inspect(engine_down).get_table_names()
    engine_down.dispose()

    command.upgrade(cfg, "head")
    engine_reup = sa.create_engine(f"sqlite:///{scratch_db.as_posix()}")
    assert "revoked_tokens" in sa.inspect(engine_reup).get_table_names()
    engine_reup.dispose()
