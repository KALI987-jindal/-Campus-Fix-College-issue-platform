# CampusFix Deployment & Reverse Proxy Guide

CampusFix separates its **static frontend** (`frontend/`) from its **FastAPI API server** (`backend/`). The FastAPI root route (`/`) intentionally returns API status JSON (`{"app": "CampusFix API", ...}`) rather than serving HTML pages.

In production, place a TLS-terminating reverse proxy in front of both components.

---

## 1. Recommended Architecture: Same-Origin Reverse Proxy

Serve the static `frontend/` directory at `https://portal.campus.edu/` and proxy `/api/` and `/uploads/` to FastAPI on the **same origin** (`https://portal.campus.edu`).

Why same-origin is strongly preferred:
- **Cookies & CSRF**: `HttpOnly` session cookies work cleanly with `COOKIE_SAMESITE=lax` and `COOKIE_SECURE=1`.
- **Strict CSP**: `connect-src 'self'` covers all `/api/v1/*` and protected `/uploads/*` fetches without opening external origins.
- **No direct `/uploads/` static exposure**: All requests under `/uploads/` still route through FastAPI's authenticated `GET /uploads/{filename}` authorization handler (`blob:` image rendering via `ApiClient.fetchProtectedImageBlobUrl`).

Ready-to-adapt reverse proxy templates:
- Nginx: [nginx.campusfix.conf.example](deploy/nginx.campusfix.conf.example)
- Caddy: [Caddyfile.example](deploy/Caddyfile.example)

---

## 2. Security Headers & CSP on Static HTML Responses

FastAPI's `apply_security_headers` middleware only runs for requests handled by FastAPI (`/api/*`, `/uploads/*`). When Nginx, Caddy, or a static CDN serves `frontend/*.html`, **the proxy/CDN must attach the same security headers and Report-Only CSP**:

```text
Strict-Transport-Security: max-age=31536000
X-Content-Type-Options: nosniff
Referrer-Policy: strict-origin-when-cross-origin
X-Frame-Options: DENY
Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()
Content-Security-Policy-Report-Only: default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'
```

### Font & Media Requirements
- **Google Fonts & Material Symbols Outlined** (`Plus Jakarta Sans` + icon font):
  - Stylesheets load from `https://fonts.googleapis.com` (`style-src 'self' https://fonts.googleapis.com`).
  - Font binaries load from `https://fonts.gstatic.com` (`font-src 'self' https://fonts.gstatic.com`).
- **Protected Upload Images**:
  - Frontend fetches `/uploads/{filename}` using `fetch(..., { credentials: "include" })` (governed by `connect-src`) and renders local `blob:` URLs (governed by `img-src 'self' blob:`).
- **Restrictive Directives Preserved**:
  - `script-src 'self'` (zero inline `<script>` blocks, zero `on*` event attributes)
  - `object-src 'none'`
  - `base-uri 'self'`
  - `frame-ancestors 'none'`
  - No wildcard (`*`) sources anywhere.
- **Report-Only First**:
  - Keep `Content-Security-Policy-Report-Only` in staging/initial production until live browser verification confirms zero console CSP violations, then promote the exact policy to enforcing `Content-Security-Policy`.

---

## 3. Required Production Backend Environment Settings

> **Important (`.env` is NOT auto-loaded):** `python-dotenv` is not installed, and neither FastAPI (`app.main`), Alembic, `app.sla_worker`, nor `app.bootstrap` parses `backend/.env` automatically. Inject these variables directly into the process environment via:
> - **Bash:** `export KEY=value` (or `set -a; source /path/to/secure.env; set +a`)
> - **PowerShell:** `$env:KEY = "value"`
> - **`systemd`:** `EnvironmentFile=/etc/campusfix/backend.env` in the unit file
> - **Docker Compose:** `env_file:` or `environment:` entries
> - **Cloud / Kubernetes:** Platform secret managers / Secret env injection

Store any environment file outside the web root with restricted permissions (`0600`) and never commit it to Git:

```dotenv
CAMPUS_FIX_DEMO=0
ALLOW_STAFF_SELF_REGISTRATION=0
ALLOW_NON_BROWSER_BEARER_TOKEN=0
AUTO_CREATE_DB_SCHEMA=false

# Strong >=32-byte random secret
SECRET_KEY=<generated-64-char-hex-secret>

# Same-origin production domain
CORS_ALLOWED_ORIGINS=https://portal.campus.edu
ALLOWED_HOSTS=portal.campus.edu
TRUSTED_PROXY_IPS=127.0.0.1

# Cookie & CSRF protection (HTTPS required)
COOKIE_SECURE=1
COOKIE_SAMESITE=lax

# Shared Redis rate limiter for multi-worker deployments
RATE_LIMIT_BACKEND=redis
REDIS_URL=redis://127.0.0.1:6379/0
RATE_LIMIT_FAIL_CLOSED_AUTH=true
```

### Trusted Proxy & Host Header Rules
- Always set `ALLOWED_HOSTS` explicitly (wildcards `*` are rejected; leaving it empty fails closed outside local/demo hosts).
- Only list your reverse proxy IP(s) in `TRUSTED_PROXY_IPS`. Untrusted `X-Forwarded-Host` and `X-Forwarded-Proto` headers are ignored to prevent host spoofing and HSTS/URL confusion.
- Ensure the reverse proxy terminates TLS (HTTPS) and sets `X-Forwarded-Proto: https`, `X-Forwarded-Host`, and `X-Request-ID`.

---

## 4. Optional Cross-Origin Deployment (Separate Frontend & API Domains)

If you host `frontend/` on `https://portal.campus.edu` and the API on `https://api.campus.edu`:

1. **Frontend API base configuration**:
   Add `<meta name="campusfix-api-base" content="https://api.campus.edu">` in the `<head>` of each HTML page (or define `window.CAMPUSFIX_API_BASE_URL` in an external `'self'` config script—never inline).
2. **Backend CSP & CORS**:
   ```dotenv
   CORS_ALLOWED_ORIGINS=https://portal.campus.edu
   CSP_CONNECT_SRC_ORIGINS=https://api.campus.edu
   ALLOWED_HOSTS=api.campus.edu
   COOKIE_SECURE=1
   COOKIE_SAMESITE=none
   ```
   - `CSP_CONNECT_SRC_ORIGINS` appends validated `https://api.campus.edu` origins to `connect-src` in `Content-Security-Policy-Report-Only` while rejecting wildcards (`*`) and malformed origins.
   - Update the static HTML server's `Content-Security-Policy-Report-Only` header to match: `connect-src 'self' https://api.campus.edu;`.
   - Never use `http://` API origins from an `https://` frontend (blocked by `ApiClient.getApiOrigin()` mixed-content protection).

---

## 5. Multi-Worker Backend, Dedicated SLA Worker & Database Architecture

### Web Workers & Dedicated SLA Worker (Recommended)
To prevent duplicate background SLA evaluations across Uvicorn web workers, **do not** run SLA monitoring inside FastAPI web workers:

- On all **web workers** (`app.main:app`), leave `SLA_MONITOR_ENABLED=false` (the default). FastAPI `lifespan` checks this and will **not** start any in-process SLA background loop.
- Run **exactly one** dedicated standalone SLA worker process (`app.sla_worker`) with `SLA_WORKER_ENABLED=true`:

```bash
cd backend
SLA_WORKER_ENABLED=true python -m app.sla_worker
```

- **How to disable SLA monitoring completely**: Leave both `SLA_MONITOR_ENABLED=false` and `SLA_WORKER_ENABLED=false` (or stop the dedicated `app.sla_worker` unit/container).
- **Preventing duplicate worker instances**: Run `python -m app.sla_worker` under a single-instance process supervisor (`systemd`, Docker service with `replicas: 1`, etc.) rather than scaling it horizontally. Multi-host active/active SLA worker HA (e.g. Redis leader election) is not currently implemented.
- **Shutdown & restart considerations**: The standalone worker registers `SIGINT`/`SIGTERM` handlers, wakes cleanly from its polling sleep (`SLA_POLL_INTERVAL_SECONDS`, default `60`), finishes at most the active single-issue transaction, closes its DB session, and exits cleanly.

### SQLite vs. PostgreSQL Recommendations
- **Single-worker SQLite (`--workers 1`)**: Supported for demos, single-campus low-concurrency installations, and local development. Connections enforce `PRAGMA foreign_keys=ON` and `PRAGMA busy_timeout=30000`, and SLA passes commit per issue to minimize write lock duration. Running **1** web worker alongside **1** dedicated `app.sla_worker` is supported on local-disk SQLite (preferably `WAL` mode, never on network shares or cloud-synced folders such as OneDrive).
- **Multi-worker SQLite (`--workers > 1`)**: **Not recommended** for concurrent production write traffic because SQLite serializes all database writes through a single file lock.
- **Multi-worker production (`--workers >= 2`)**: Use **PostgreSQL** (`DATABASE_URL=postgresql+psycopg://...`, install `backend/requirements-postgres.txt`) together with **Redis** (`REDIS_URL=redis://...`, `RATE_LIMIT_BACKEND=redis`, `RATE_LIMIT_FAIL_CLOSED_AUTH=true`). Set `UPLOAD_DIR` to a mounted persistent disk path (e.g., `/data/uploads`). Note that real **PostgreSQL 16**, **Redis 7**, and **Docker** runtime integration remain pending verification in this environment (none are installed locally).

### Containerized Local Production-Like Stack
- `backend/Dockerfile` runs a non-root `python:3.12-slim` image with `ENVIRONMENT=production`, `ENABLE_API_DOCS=false`, `AUTO_CREATE_DB_SCHEMA=false`, `SLA_MONITOR_ENABLED=false`, and `UPLOAD_DIR=/data/uploads`.
- `docker-compose.yml` wires PostgreSQL 16, Redis 7, FastAPI backend, single-replica `sla-worker`, and Nginx same-origin reverse proxy (`deploy/nginx.docker.conf`) bound to `127.0.0.1:8080`.
- Backup script: `deploy/backup_sqlite.py` creates timestamped, integrity-checked SQLite backups via SQLite's online `.backup()` API without overwriting existing files. For PostgreSQL, use `pg_dump -Fc`.

---

## 6. Database Migration Rollout Runbook (0006_seed_official_departments Required)

**Important**: The current CampusFix application codebase requires Alembic revision **`0006_seed_official_departments`** (data-only seed of the 8 canonical departments `ENG`, `LAW`, `DENT`, `PHYSIO`, `SCI`, `PG`, `PHD`, `CENTRAL`, built on `0005_notifications` and `0004_upload_records`). Application startup checks schema readiness (`AUTO_CREATE_DB_SCHEMA=false`) and refuses to serve traffic against an unmigrated database. Never rely on automatic startup DDL in production.

### A. SQLite Rollout Procedure (Single-Instance Deployments)
1. **Stop application processes** before touching the database: stop Uvicorn web worker(s) and `app.sla_worker`.
2. **Run read-only preflight inspection** (does not modify the database):
   ```bash
   cd backend
   python -m app.migration_preflight --sqlite-path campus_fix.db
   ```
   *(Pass `--strict` to exit non-zero when pending migrations remain.)*
3. **Take a consistent online backup using SQLite's backup API** (never raw-copy an active WAL database; preferred helper: `python ../deploy/backup_sqlite.py --db campus_fix.db --out-dir /path/outside/repo/backups`):
   ```bash
   cd backend
   python -c "import sqlite3; src=sqlite3.connect('file:campus_fix.db?mode=ro', uri=True); dst=sqlite3.connect('campus_fix_pre_0005.backup.db'); src.backup(dst); dst.close(); src.close()"
   ```
4. **Verify backup integrity** read-only before migrating:
   ```bash
   cd backend
   python -m app.migration_preflight --sqlite-path campus_fix_pre_0005.backup.db --json
   ```
   Confirm `"sqlite_integrity": "ok"` and `"foreign_key_ok": true`. Move or store the backup outside the web root/repository.
5. **Run Alembic upgrade as an explicit step**:
   ```bash
   cd backend
   python -m alembic upgrade head
   ```
6. **Verify target revision, integrity, and upload reconciliation**:
   ```bash
   cd backend
   python -m app.migration_preflight --sqlite-path campus_fix.db --strict
   python -m app.audit_uploads --sqlite-path campus_fix.db --uploads-dir uploads
   ```
   *(Existing legacy upload files in `uploads/` do not need to be moved, renamed, or manually inserted into `upload_records`.)*
7. **Start application processes** (`uvicorn` first or concurrently with the single `python -m app.sla_worker`), then verify `/api/v1/health` (`schema_ready: true`, `alembic_tracked: true`) and an end-to-end authenticated upload/issue link/download check.

### B. PostgreSQL Rollout Procedure (Multi-Worker Production)
1. **Drain / stop** Uvicorn workers and the standalone `app.sla_worker` unit (or perform a maintenance window / rolling release strictly compatible with schema additions).
2. **Create and verify a logical/physical PostgreSQL backup** (`pg_dump -Fc` to a verified artifact, tested via `pg_restore --list` or staging restore).
3. **Inspect current revision and apply migrations**:
   ```bash
   cd backend
   python -m alembic current
   python -m alembic upgrade head
   python -m alembic check
   ```
4. **Start web workers and the single dedicated SLA worker**, then verify `/api/v1/health` (`schema_ready: true`, `alembic_tracked: true`) and upload/download flows.

### C. Recovery Considerations
- **Before deploying the new application code or if `0006_seed_official_departments` (or an earlier revision) fails mid-upgrade**: stop processes and restore the verified pre-migration backup (`sqlite3` `.backup()` restore or `pg_restore`) alongside the previous application artifact.
- **Note on downgrading**:
  - `python -m alembic downgrade 0005_notifications` is intentionally a non-destructive no-op that retains all department records.
  - `python -m alembic downgrade 0004_upload_records` drops the `notifications` table and its indexes (safe only if no post-upgrade notification/read-receipt data must be retained).
  - `python -m alembic downgrade 0003_revoked_tokens` drops **both** `notifications` and `upload_records` and their indexes (safe only if neither table's post-upgrade rows must be retained).
  - Never delete legacy upload files in `uploads/` during recovery.

---

### D. Secure First-Admin & Department Bootstrap (After Migrations, Before Traffic)

Run `python -m app.bootstrap` **after** `python -m alembic upgrade head` reaches revision `0006_seed_official_departments` and **before** exposing the site to users. Ensure `SECRET_KEY` is already injected into the shell environment.

`app.bootstrap` enforces an explicit target (`--sqlite-path` or `--database-url`, never reading `DATABASE_URL`), accepts only SQLite or PostgreSQL dialects, verifies revision `0006_seed_official_departments` read-only, displays the target (PostgreSQL username visible, password and non-allowlisted query values masked), requires interactive `[y/N]` confirmation, collects admin passwords strictly via hidden `getpass` prompts (no `--password` flag), refuses duplicates/role escalation, and never runs on server startup. Use uppercase `[A-Z0-9_-]` department codes (for clean compatibility with broadcast scopes) and percent-encode reserved characters (`@`, `:`, `/`, `?`, `#`, `%`) in PostgreSQL DSN passwords.

**SQLite example (single-instance deployment — Bash):**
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

**PostgreSQL example (multi-worker production — Bash; staging/live runtime verification required):**
```bash
cd backend
python -m app.bootstrap create-department \
  --database-url "$DATABASE_URL" \
  --name "Computer Science" \
  --code CSE \
  --building-name "Block A"

python -m app.bootstrap create-admin \
  --database-url "$DATABASE_URL" \
  --full-name "Dean Admin" \
  --email admin@campus.edu
```

**PowerShell note (`$env:DATABASE_URL`):**
```powershell
cd backend
python -m app.bootstrap create-department `
  --database-url $env:DATABASE_URL `
  --name "Computer Science" `
  --code CSE `
  --building-name "Block A"

python -m app.bootstrap create-admin `
  --database-url $env:DATABASE_URL `
  --full-name "Dean Admin" `
  --email admin@campus.edu
```

*(Once the first `ADMIN` exists, provision additional `TEACHER`, `HOD`, `SUPERVISOR`, `TECHNICIAN`, and `ADMIN` accounts through authenticated `POST /api/v1/admin/users`. Create departments first because `TEACHER` and `HOD` require `academic_department_id`.)*

---

## 7. Pre-Deployment Checklist

1. Run read-only migration preflight, back up the database, and execute `python -m alembic upgrade head` from `backend/`.
2. Bootstrap the initial `ADMIN` user (and any required departments) with `python -m app.bootstrap` before serving traffic.
3. Start backend web workers behind the reverse proxy without `--reload` (`SLA_MONITOR_ENABLED=false`):
   ```bash
   cd backend
   python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 2
   ```
4. Start the **single** dedicated SLA worker process (`SLA_WORKER_ENABLED=true`):
   ```bash
   cd backend
   SLA_WORKER_ENABLED=true python -m app.sla_worker
   ```
5. Verify `/api/v1/health` returns `schema_ready: true` and `alembic_tracked: true`.
6. Verify HTTPS redirect, `Strict-Transport-Security`, `Content-Security-Policy-Report-Only`, `X-Request-ID`, cookie login, `X-CSRF-Token` mutations, and protected `/uploads/` blob viewing in a live browser before switching CSP from Report-Only to Enforcing.

---

## 8. Isolated Public Demo Sandbox Deployment (Render Free)

CampusFix supports a **separate, isolated public demo deployment** using `PUBLIC_DEMO_MODE=true`. Never enable `PUBLIC_DEMO_MODE` or `CAMPUS_FIX_DEMO` on the production backend service (`https://campusfix-backend-11kn.onrender.com`).

### Production vs. Demo Isolation Guarantees
- **Separate Render Web Service:** e.g., `https://campusfix-demo.onrender.com` (serves standalone HTML/API same-origin via `SERVE_FRONTEND_STATIC=true`, AND serves the Netlify same-page demo via `frontend/_redirects`).
- **Netlify Same-Page Proxy (`frontend/_redirects`):**
  ```text
  /demo-api/*  https://campusfix-demo.onrender.com/:splat  200
  ```
  - Set Netlify's **Publish Directory** to `frontend` so `frontend/_redirects` deploys at site root.
  - Clicking **Start Demo** on `https://campusfix-kali.netlify.app` opens a same-page 6-role modal (`#demoRoleModal`) without leaving Netlify or opening a new tab.
  - `frontend/js/config.js` sets `window.CAMPUSFIX_API_BASE_URL = "https://campusfix-backend-11kn.onrender.com"` (production, unchanged) and `window.CAMPUSFIX_DEMO_API_BASE_URL = "https://campusfix-kali.netlify.app/demo-api"` (demo proxy) **only** on `campusfix-kali.netlify.app`. On all other hosts, `#startDemoBtn` stays hidden.
  - Demo API routing (`campus_fix_demo_session`) and demo user display metadata (`campus_fix_demo_user`) are strictly **tab-scoped in `sessionStorage`** so they never contaminate `localStorage["campus_fix_user"]` in a simultaneous production tab. Normal Login and Register always pass `apiMode: "production"` and clear demo tab state; logout and `401` expiry also clear demo tab state without wiping production tab metadata.
  - Proxied demo cookies (`HttpOnly`, `Secure`, `SameSite=Lax`) stay **first-party** on `https://campusfix-kali.netlify.app`, avoiding cross-site third-party cookie blocking and keeping `campus_fix_csrf` readable by `document.cookie`.
- **Zero Production Database or Redis Access:** Uses an isolated ephemeral SQLite file (`sqlite:////tmp/campus_fix_demo.db`) and isolated uploads directory (`UPLOAD_DIR=/tmp/campus_fix_demo_uploads`). Startup fails closed if `DATABASE_URL` is non-SQLite, targets `campus_fix.db`, or sets `REDIS_URL` / `RATE_LIMIT_BACKEND=redis`.
- **Fail-Closed Startup Validation:** Rejects `PUBLIC_DEMO_MODE=true` if `ENVIRONMENT` is `production`/`prod`/blank, `CAMPUS_FIX_DEMO=1` is also set, `SECRET_KEY` is under 32 bytes, `ALLOWED_HOSTS` is missing or contains `*`, `CORS_ALLOWED_ORIGINS` is missing/empty/malformed/contains `*`/mismatches `ALLOWED_HOSTS`, `COOKIE_SAMESITE` is not `lax` (rejects `none` and `strict`), `COOKIE_SECURE` is disabled, `ALLOW_STAFF_SELF_REGISTRATION=1`, `ALLOW_NON_BROWSER_BEARER_TOKEN=1`, or `PUBLIC_DEMO_ALLOWED_PROXY_ORIGINS` contains any value other than exact approved HTTPS origin `https://campusfix-kali.netlify.app` (no wildcards, HTTP, ports, subdomains, or paths).
- **Unchanged Local Demo Mode:** Local `CAMPUS_FIX_DEMO=1` loopback-only checks remain strictly untouched and mutually exclusive with `PUBLIC_DEMO_MODE=true`.

### Environment Variable Separation (Production vs. Demo Render Services)

| Setting | Production Render Service (`campusfix-backend-11kn.onrender.com`) | Isolated Demo Render Service (`campusfix-demo.onrender.com`) |
| :--- | :--- | :--- |
| `ENVIRONMENT` | `production` | `demo` |
| `PUBLIC_DEMO_MODE` | `0` (unset/disabled) | `true` |
| `CAMPUS_FIX_DEMO` | `0` | `0` |
| `PUBLIC_DEMO_ALLOWED_PROXY_ORIGINS` | **Leave unset** (ignored in production) | `https://campusfix-kali.netlify.app` |
| `DATABASE_URL` | Render PostgreSQL (`postgresql+psycopg://...`) | `sqlite:////tmp/campus_fix_demo.db` |
| `SECRET_KEY` | Production secret (≥32 bytes) | **Separate unique secret** (≥32 bytes) |
| `ALLOWED_HOSTS` | `campusfix-backend-11kn.onrender.com` (or unset) | `campusfix-demo.onrender.com` |
| `CORS_ALLOWED_ORIGINS` | `https://campusfix-kali.netlify.app` | `https://campusfix-demo.onrender.com` |
| `COOKIE_SECURE` / `COOKIE_SAMESITE` | `1` / `none` (cross-origin Netlify ↔ Render) | `1` / `lax` (first-party via Netlify proxy / same-origin) |
| `SERVE_FRONTEND_STATIC` | `0` | `true` |
| `RATE_LIMIT_BACKEND` | `redis` (with `REDIS_URL`) | `memory` (**no** `REDIS_URL`) |

### Exact Render Free Web Service Setup

Create a **new Web Service** connected to the GitHub repository (`main` branch):

- **Name:** `campusfix-demo` (expected URL: `https://campusfix-demo.onrender.com`)
- **Runtime:** Python 3
- **Root Directory:** *(leave empty — repo root is required so both `backend/` and `frontend/` are present)*
- **Build Command:**
  ```bash
  pip install -r backend/requirements.txt
  ```
- **Start Command:**
  ```bash
  cd backend && python -m alembic upgrade head && python scripts/seed_public_demo.py && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1
  ```
- **Health Check Path:** `/api/v1/health`

### Required Environment Variables (Demo Service Only)

```dotenv
ENVIRONMENT=demo
PUBLIC_DEMO_MODE=true
CAMPUS_FIX_DEMO=0
AUTO_CREATE_DB_SCHEMA=false
SERVE_FRONTEND_STATIC=true
ALLOW_STAFF_SELF_REGISTRATION=0
ALLOW_NON_BROWSER_BEARER_TOKEN=0
ENABLE_API_DOCS=false
SLA_MONITOR_ENABLED=false
DATABASE_URL=sqlite:////tmp/campus_fix_demo.db
UPLOAD_DIR=/tmp/campus_fix_demo_uploads
SECRET_KEY=<generate-new-unique-64-char-hex-secret>
ALLOWED_HOSTS=campusfix-demo.onrender.com
CORS_ALLOWED_ORIGINS=https://campusfix-demo.onrender.com
PUBLIC_DEMO_ALLOWED_PROXY_ORIGINS=https://campusfix-kali.netlify.app
COOKIE_SECURE=1
COOKIE_SAMESITE=lax
RATE_LIMIT_BACKEND=memory
RATE_LIMIT_LOGIN_MAX=20
RATE_LIMIT_WINDOW_SECONDS=60
```

> Generate a unique `SECRET_KEY` for the demo service (`python -c "import secrets; print(secrets.token_hex(32))"`) — never reuse the production `SECRET_KEY`.

### Free-Plan Limitations & Reset Behavior
- **Shared 750 free instance hours/month** across free web services; idle services spin down after ~15 minutes and incur a ~30–60s cold-start wake-up.
- **Ephemeral filesystem reset:** `/tmp/campus_fix_demo.db` and `/tmp/campus_fix_demo_uploads` are reset on every redeploy, restart, or instance recycle. On startup, `alembic upgrade head` ensures revision `0006_seed_official_departments` (including the 8 canonical departments), and `backend/scripts/seed_public_demo.py` transactionally and idempotently reconciles fictional sample data without `drop_all()`/`create_all()`, hardcoded passwords, or broken upload references.
- **Single worker (`--workers 1`):** Required for SQLite write safety and Render Free memory limits.
- **Shared proxy IP rate limiting:** Because `TRUSTED_PROXY_IPS` is unset, all demo visitors share the proxy peer IP bucket (`RATE_LIMIT_LOGIN_MAX=20` per 60s).

### Demo Login Behavior (Six Fixed Roles)
The login page and all four authenticated dashboards display **"Public Demo Sandbox — Fictional Data. Changes may reset."** and enable passwordless 1-click demo login (`POST /api/v1/auth/demo-login`, requiring a valid same-origin `Origin` or `Referer` header) strictly for:
- `student` (`STUDENT`)
- `teacher` (`TEACHER`)
- `hod` (`HOD`)
- `supervisor` (`SUPERVISOR`)
- `technician` (`TECHNICIAN`)
- `admin` (`ADMIN`)

Existing HttpOnly `Secure` `SameSite=Lax` cookies, CSRF protection, and rate limiting stay active. Password changes (`POST /api/v1/auth/change-password`), profile edits (`PATCH /api/v1/auth/me`), admin user provisioning (`POST /api/v1/admin/users`), admin broadcast mutations (`POST`/`PUT`/`DELETE /api/v1/admin/broadcasts`), and staff self-registration are disabled (HTTP `403`) in `PUBLIC_DEMO_MODE=true`. All seeded demo accounts receive an unguessable CSPRNG password hash generated per run (never hardcoded or logged).
