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

## Local Application Startup

### 1. Backend (FastAPI)
```powershell
cd backend
python -m pip install -r requirements.txt
Copy-Item .env.example .env
# Generate a strong secret and paste it into SECRET_KEY inside backend/.env
python -c "import secrets; print(secrets.token_hex(32))"
```
Run Alembic migrations (explicitly required — `AUTO_CREATE_DB_SCHEMA` defaults to `false`):
```powershell
python -m alembic upgrade head
```
Start the backend server:
```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

*(Optional background SLA worker — run as a single separate process rather than inside multiple web workers:)*
```powershell
$env:SLA_WORKER_ENABLED = "true"
python -m app.sla_worker
```

### 2. Frontend (Static HTML/CSS/JS)
```powershell
cd frontend
python -m http.server 3000 --bind 127.0.0.1
```
Open `http://127.0.0.1:3000/index.html`.

### 3. Local Demo Mode (Sample Data Only)
> **Important:** Demo databases and demo accounts contain **fictional sample data created solely for local testing and demonstrations** — they are **not** verified real campus complaint data. Demo credentials are stored locally in Git-ignored `DEMO_CREDENTIALS.md` and must never be used or enabled in production.

Set `CAMPUS_FIX_DEMO=1` only for isolated local demos/presentations (`CAMPUS_FIX_DEMO=0` is required for production). Public registration defaults to `STUDENT` only unless staff self-registration is explicitly enabled via `ALLOW_STAFF_SELF_REGISTRATION`.

---

## Database Setup, Migrations & Backups

- Current Alembic schema head: **`0005_notifications`** (linear chain: `0001_initial_schema` → `0002_upvote_uniques_and_indexes` → `0003_revoked_tokens` → `0004_upload_records` → `0005_notifications`).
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
python -m pytest backend/tests --ignore=backend/tests/test_demo_environment.py -q

# Frontend tests (Node built-in test runner)
node --test --test-concurrency=1 frontend/tests/*.test.js
```

---

## Known Limitations & Infrastructure Status

- **Unverified external runtimes locally:** Docker (`Dockerfile`, `docker-compose.yml`), live PostgreSQL 16 integration, and live Redis 7 Lua sliding-window rate limiting could not be executed on the local Windows dev host because Docker, WSL, PostgreSQL, Redis, and Nginx are not installed there. Run those checks on a Docker host or private staging VPS before public launch.
- **Announcements model:** Supports active campus-wide and department-code notices (`CAMPUS_WIDE` or department code). Expiry timestamps and role-targeted announcement columns are not yet implemented (would require an approved Alembic migration).
- **Offline font assets:** External Google Fonts stylesheets fail gracefully to local system fonts when offline; UI icons use offline-safe inline SVGs.
- **Notifications materialization:** Notification rows persist durably in the `notifications` table (`0005_notifications`) and are materialized idempotently when each user loads/polls notifications (`sync-on-read`).
- **CSP mode:** Security headers ship with `Content-Security-Policy-Report-Only` until staging browser verification confirms zero violations; promote to enforcing `Content-Security-Policy` afterward.

---

## Documentation Links
- [DEPLOYMENT.md](DEPLOYMENT.md) — Production configuration, reverse-proxy templates, PostgreSQL/Redis architecture, and migration rollout runbook.
- [FINAL_SYSTEM_DESIGN.md](FINAL_SYSTEM_DESIGN.md) — System architecture, academic faculties, workflows, ER diagram, and API overview.
- [FEATURES.md](FEATURES.md) — Feature matrix and service categories.
- [REQUIREMENTS.md](REQUIREMENTS.md) — Software Requirements Specification (SRS).
