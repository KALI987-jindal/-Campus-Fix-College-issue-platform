# CampusFix — Multi-Faculty College Issue Platform

> A multi-role college issue and grievance resolution platform with **Academic Department Scoping**, **Faculty & Lecture-Critical workflows**, **Campus-Wide Shared Infrastructure**, persistent notifications, discussion threads, global search/filters, announcements, and CSV/PDF reporting.

---

## Six-Role Feature Overview

| Role | Key Capabilities |
| :--- | :--- |
| **Student** | Report department or campus-wide issues (optionally anonymous), upvote shared issues/suggestions, discuss tickets via comments, receive scoped notifications, search/filter/export own permitted issues, edit profile & change password. |
| **Teacher / Faculty** | All student-facing reporting plus **Lecture-Critical (15-min SLA)** disruption alerts, confidential **Faculty Room** issues (hidden from students), resolution sign-off for permitted issues, and internal staff-only notes. |
| **Department HOD** | Oversee department tickets and faculty rooms, assign technicians within department/campus scope, monitor SLA escalations, review department resolution metrics, and verify completed repairs. |
| **Maintenance Supervisor** | Campus-wide workboard dispatch, assign ground technicians by trade, publish/edit announcements, monitor SLA breaches, and export filtered CSV/PDF reports. |
| **Ground Technician** | View assigned tasks and matching trade queue (null-trade accounts fail closed to assigned tasks only), transition `IN_PROGRESS`/`RESOLVED` with validated photo proof uploads, post staff notes. |
| **Dean / Admin** | Executive command KPIs, department resolution league table, campus/department announcements (create/edit/delete), staff account provisioning (`/api/v1/admin/users`), and statutory NAAC/UGC audit exports. |

---

## Prerequisites

- **Python 3.10+** required (**Python 3.12** recommended; matches `backend/Dockerfile`).
- **Node.js 18.19+ / 20+** (optional; used only for the built-in `node --test` frontend suite — no `npm install` needed).
- **PostgreSQL driver** (optional, for multi-worker production): install `backend/requirements-postgres.txt` (`psycopg[binary]>=3.1.0`).

---

## Local Application Startup

> **Important (`.env` is NOT auto-loaded):** `python-dotenv` is not installed in `backend/requirements.txt`, and neither `app.main`, `alembic`, `app.sla_worker`, nor `app.bootstrap` reads `backend/.env` automatically. Creating `backend/.env` alone will fail with `RuntimeError: SECRET_KEY environment variable is not set`. Always export required variables in your shell session (or inject them through your process supervisor/container runtime).

### 1. Backend (FastAPI) — Normal Local HTTP Development

**PowerShell:**
```powershell
cd backend
python -m pip install -r requirements.txt

$env:SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
$env:ENVIRONMENT = "development"
$env:CAMPUS_FIX_DEMO = "0"
$env:AUTO_CREATE_DB_SCHEMA = "false"
$env:DATABASE_URL = "sqlite:///./campus_fix.db"
$env:CORS_ALLOWED_ORIGINS = "http://127.0.0.1:3000,http://localhost:3000"
$env:ALLOWED_HOSTS = "127.0.0.1:8000,localhost:8000"
$env:COOKIE_SECURE = "0"   # Plain-HTTP local loopback ONLY; never set 0 in production

# Create/upgrade schema explicitly (AUTO_CREATE_DB_SCHEMA defaults to false)
python -m alembic upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**Bash:**
```bash
cd backend
python -m pip install -r requirements.txt

export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export ENVIRONMENT=development
export CAMPUS_FIX_DEMO=0
export AUTO_CREATE_DB_SCHEMA=false
export DATABASE_URL=sqlite:///./campus_fix.db
export CORS_ALLOWED_ORIGINS=http://127.0.0.1:3000,http://localhost:3000
export ALLOWED_HOSTS=127.0.0.1:8000,localhost:8000
export COOKIE_SECURE=0   # Plain-HTTP local loopback ONLY; never set 0 in production

python -m alembic upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

*(Optional background SLA worker — run as a single separate process rather than inside multiple web workers:)*
```powershell
$env:SLA_WORKER_ENABLED = "true"
python -m app.sla_worker
```
```bash
SLA_WORKER_ENABLED=true python -m app.sla_worker
```

### 2. First Admin & Department Bootstrap (Fresh Database)

Public registration defaults to `STUDENT` only, there is no `POST /api/v1/departments` HTTP endpoint, and `POST /api/v1/admin/users` requires an existing `ADMIN`. After `python -m alembic upgrade head` (revision `0006_seed_official_departments`), bootstrap manually with `SECRET_KEY` exported in your shell:

**PowerShell:**
```powershell
cd backend
# Optional: create a department first (use uppercase [A-Z0-9_-] codes; required before TEACHER/HOD via /api/v1/admin/users)
python -m app.bootstrap create-department `
  --sqlite-path campus_fix.db `
  --name "Computer Science" `
  --code CSE `
  --building-name "Block A"

# Create the first ADMIN user (password is prompted securely via getpass; never pass --password)
python -m app.bootstrap create-admin `
  --sqlite-path campus_fix.db `
  --full-name "Dean Admin" `
  --email admin@campus.edu
```

**Bash:**
```bash
cd backend
python -m app.bootstrap create-department \
  --sqlite-path campus_fix.db \
  --name "Computer Science" \
  --code CSE \
  --building-name "Block A"

python -m app.bootstrap create-admin \
  --sqlite-path campus_fix.db \
  --full-name "Dean Admin" \
  --email admin@campus.edu
```

When using `--database-url` with PostgreSQL, percent-encode reserved characters (such as `@`, `:`, `/`, `?`, `#`, `%`) inside the password component. `app.bootstrap` requires an explicit `--sqlite-path` or `--database-url`, accepts only SQLite or PostgreSQL dialects, verifies Alembic revision `0006_seed_official_departments` read-only, displays the masked target, asks for interactive `[y/N]` confirmation, refuses duplicate emails/department codes, and never runs automatically during app startup.

### 3. Frontend (Static HTML/CSS/JS)
```powershell
cd frontend
python -m http.server 3000 --bind 127.0.0.1
```
Open `http://127.0.0.1:3000/index.html`.

### 4. Fresh vs. Demo vs. Production Databases

| Mode | Database Target | Notes |
| :--- | :--- | :--- |
| **Fresh local dev (`CAMPUS_FIX_DEMO=0`)** | `backend/campus_fix.db` (or `DATABASE_URL`) | Created empty by `python -m alembic upgrade head`. Bootstrap your own admin/departments via `app.bootstrap`. A fresh Git clone contains **no** SQLite DB files or uploads. |
| **Local demo (`CAMPUS_FIX_DEMO=1`)** | `backend/campus_fix_demo.db` | Contains **fictional sample data created solely for local testing and demonstrations** — not real campus complaint data. Not tracked in Git; defaults `CORS_ALLOWED_ORIGINS`, `ALLOWED_HOSTS`, and `COOKIE_SECURE=0` for local loopback. Refuses `DATABASE_URL` pointing at `campus_fix.db`. Demo credentials (if created locally) live in Git-ignored `DEMO_CREDENTIALS.md` and must never be used in production. |
| **Production (`CAMPUS_FIX_DEMO=0`)** | PostgreSQL (`DATABASE_URL=postgresql+psycopg://...`) recommended | Requires `ENVIRONMENT=production`, `COOKIE_SECURE=1`, strong `SECRET_KEY` (>=32 bytes), explicit `CORS_ALLOWED_ORIGINS` and `ALLOWED_HOSTS`, `AUTO_CREATE_DB_SCHEMA=false`, and Redis rate limiting for multi-worker deployments. |

Public registration defaults to `STUDENT` only unless staff self-registration is explicitly enabled via `ALLOW_STAFF_SELF_REGISTRATION`.

---

## Database Setup, Migrations & Backups

- Current Alembic schema head: **`0006_seed_official_departments`** (linear chain: `0001_initial_schema` → `0002_upvote_uniques_and_indexes` → `0003_revoked_tokens` → `0004_upload_records` → `0005_notifications` → `0006_seed_official_departments`).
- Read-only preflight check (SQLite):
  ```powershell
  cd backend
  python -m app.migration_preflight --sqlite-path campus_fix.db --strict
  ```
- Read-only upload reconciliation audit (SQLite):
  ```powershell
  cd backend
  python -m app.audit_uploads --sqlite-path campus_fix.db --uploads-dir uploads --json
  ```
- **Online SQLite backup (WAL-safe, never overwrites existing backups):**
  ```powershell
  python deploy/backup_sqlite.py --db backend/campus_fix.db --out-dir C:\path\outside\repo\backups
  ```
  Verify the emitted manifest reports `"integrity_check": ["ok"]` and `"foreign_key_check": []`. To restore, stop all backend/worker processes and copy the verified backup back over the target SQLite path using SQLite's `.backup()` API (removing stale `-wal`/`-shm` sidecars only while stopped).
- **PostgreSQL (recommended for multi-worker production):** Install `backend/requirements-postgres.txt`, set `DATABASE_URL=postgresql+psycopg://...`, run `alembic upgrade head`, and back up/restore using `pg_dump -Fc` / `pg_restore`.

---

## Automated Tests

```powershell
# Backend tests (uses isolated in-memory / tmp_path SQLite databases)
python -m pytest backend/tests -q

# Frontend tests (Node built-in test runner)
node --test --test-concurrency=1 frontend/tests/*.test.js
```

---

## Known Limitations & Infrastructure Status

- **Unverified external runtimes locally:** Docker (`Dockerfile`, `docker-compose.yml`), live PostgreSQL 16 integration, and live Redis 7 Lua sliding-window rate limiting could not be executed on the local Windows dev host because Docker, WSL, PostgreSQL, Redis, and Nginx are not installed there. Run those checks on a Docker host or private staging VPS before public launch.
- **Announcements model:** Supports active campus-wide and department-code notices (`CAMPUS_WIDE` or department code). Expiry timestamps and role-targeted announcement columns are not yet implemented (would require an approved Alembic migration).
- **External fonts & icons:** All five HTML pages load `Plus Jakarta Sans` from Google Fonts (`https://fonts.googleapis.com`), and `frontend/index.html` also loads `Material Symbols Outlined` alongside offline-safe inline SVGs (`favicon.svg`, brand shield logo). External stylesheets fail gracefully to local system fonts when offline.
- **Notifications materialization:** Notification rows persist durably in the `notifications` table (`0005_notifications`) and are materialized idempotently when each user loads/polls notifications (`sync-on-read`).
- **CSP mode:** Security headers ship with `Content-Security-Policy-Report-Only` until staging browser verification confirms zero violations; promote to enforcing `Content-Security-Policy` afterward.

---

## Documentation Links
- [DEPLOYMENT.md](DEPLOYMENT.md) — Production configuration, reverse-proxy templates, PostgreSQL/Redis architecture, and migration rollout runbook.
- [FINAL_SYSTEM_DESIGN.md](FINAL_SYSTEM_DESIGN.md) — System architecture, academic faculties, workflows, ER diagram, and API overview.
- [FEATURES.md](FEATURES.md) — Feature matrix and service categories.
- [REQUIREMENTS.md](REQUIREMENTS.md) — Software Requirements Specification (SRS).
