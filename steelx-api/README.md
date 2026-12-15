# steelx-api — Steel Exchange backend

FastAPI + PostgreSQL 16 · SQLAlchemy 2 + Alembic · Modules: **1 Login**, **2 System Admin**

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                     # edit the database URL
createdb steelx                                          # or create it in pgAdmin
alembic upgrade head
python -m app.seed --demo                                # prints demo accounts + an invite link
uvicorn app.main:app --reload --port 8000                # API docs: http://localhost:8000/api/docs
```

## Tests

```bash
createdb steelx_test
STEELX_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/steelx_test pytest -q
```
Each test rebuilds the database from the migrations, so tests never touch your dev data. 152 tests (login, system admin,
stockist, buyer, jobs, item master, company pages, sign-up).

Row-level security (migration 0007) is skipped by PostgreSQL superusers, so run the suite once as an ordinary role
that owns the test database, as on the server:

```bash
psql -c "CREATE ROLE steelx_app LOGIN" -c "CREATE DATABASE steelx_rls OWNER steelx_app"
STEELX_DATABASE_URL="postgresql+psycopg://steelx_app@/steelx_rls?host=/tmp/pg" pytest -q
```

## Demo accounts (`--demo`, development only)

| Who | Sign in with |
|---|---|
| Super admin | admin@steelx.dev |
| Verification officer | officer@steelx.dev |
| NBFC | nbfc@steelx.dev |
| Stockist owner / admin | 98000 00001 / 98000 00002 |
| Buyer owner / Purchase manager | 98000 00003 / 98000 00004 |
| Company pending approval | 98000 00005 |
| Suspended company | 98000 00006 |
| App-only user (blocked on web) | 98000 00007 |
| Second Super admin (approves money/privileged changes) | admin2@steelx.dev |
| Limited officer (can't create officers) | officer2@steelx.dev |
| More stockists / buyers / pending sign-ups | 98000 00011–17 / 00021–25 / 00031–34 |

Staff password: `SteelX@Demo2026`. In test mode the OTP is shown on screen and the web page
can fill the authenticator code for you.

## What's in this module

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/auth/otp/request` · `/otp/verify` | Phone + OTP sign-in (stockists, buyers) |
| `POST /api/v1/auth/password/login` · `/mfa/verify` | Email + password + authenticator (admin, NBFC) |
| `GET /api/v1/auth/invite/{token}` · `POST /invite/accept` · `/mfa/enroll/confirm` | First-time set-up for invited staff |
| `POST /api/v1/auth/password/forgot` · `/password/reset` | Password reset (ends all sessions) |
| `POST /api/v1/auth/refresh` · `/logout` | Rotating refresh; logout revokes at once |
| `GET /api/v1/auth/sessions` · `POST /sessions/{id}/revoke` | Your signed-in devices |
| `GET /api/v1/me` · `/me/permissions` | Who am I; permission list that drives the menus |
| `POST /api/v1/admin/users/{id}/force-logout` | End all of a user's sessions (`user.force_logout`) |

## Rules the code follows
1. Permissions, never role names (`require("user.force_logout")`). Even sign-in portals are permissions.
2. Every action writes one audit event in the same transaction. `audit_events` is hash-chained and
   the database blocks UPDATE/DELETE/TRUNCATE.
3. The server decides; the web hides menus only for convenience.
4. Secrets: Argon2id passwords, HMAC'd OTPs and backup codes, AES-GCM-encrypted TOTP secrets,
   httpOnly cookies + CSRF double-submit on the web, bearer tokens on the app.
5. `STEELX_OTP_DEV_MODE` / `STEELX_DEV_TOOLS` and weak secrets stop the API from starting in staging/production.

## Module 2: System Admin (`/api/v1/admin/*`, ~120 endpoints)

| Area | What it covers |
|---|---|
| Dashboard | Needs-attention queues with age, today's figures, rates by location (▲/▼ vs yesterday), biggest movers, recent activity |
| Sign-up approvals | Queue (self / added by admin / bulk), automatic checks (GST active, PAN↔GSTIN, name match, duplicate GSTIN/PAN/phone, mandatory documents), approve / ask for more / reject, round history |
| Companies | Filters + search; 10-tab company page (details, warehouses & team, stock, price history, requirements, negotiations, deals & orders, credit, NBFC leads, activity); suspend / reactivate / deactivate / send back / link NBFC; masked GSTIN/PAN with logged reveal; add stockist / buyer / NBFC; bulk add from Excel |
| Users & Admin team | D13 filters; person page with every right and where it comes from, per-person give/remove with expiry, roles, login channel, sign-ins, sessions; suspend, force logout, reset password / OTP device / MFA; officers with module rights (equal-or-lesser rule), Super admins |
| Roles & access | The confirmed table as dropdowns, login row, create / clone / rename / deactivate roles, second-Super-admin approvals for money and privileged changes, access history, alerts to all Super admins, last-Super-admin guard |
| Documents | Queues (new, re-uploaded, expiring, expired, NBFC-requested), inline preview, versions with SHA-256, approve / reject / re-upload / expiry; expired mandatory documents pause trading |
| Masters & Settings | Versioned item master, categories, document types, reason lists, business types, states, NBFC criteria fields; 18 versioned settings incl. optional dispute limits (D7) |
| Market | Market board, price history (per location, 7d–1y or custom, Excel), not-updated list, product approvals monitor with reminders, requirements monitor + stockist response report |
| Trade | Negotiations (view only), escalation queue with remind / approve-or-reject on behalf (marked "by escalation"), orders pipeline, payments & retries, ledger, cancellations, disputes (ask, decide Replace/Credit/Return, linked corrections), commission rules (every C1–C6 option), accrual, invoices, summary |
| Reports & Audit | 13 reports with date filters and logged Excel/CSV export; searchable audit trail (officers: own actions), security alerts, export log, hash-chain verify |
| Support | Notification templates per event/channel with placeholders, delivery log, announcements; read-only time-limited View as user; consents, data requests (anonymise, blocked by legal hold), legal holds, retention (O4); System health jobs (run / retry) and integrations |
| Owners' staff | `/api/v1/company/staff`: owners add / suspend / remove their own Stockist admins or Purchase managers (D3) |

Background jobs: `python -m app.jobs [stock_cutoff|quote_expiry|approver_reminders|delivery_auto_accept|doc_expiry|commission_accrue]`.

## Not yet in these modules
- Real SMS provider (decision N7): `app/sms.py` has the interface; development logs the code.
- Email sending for invites and resets (notification service, Sprint 2).
- Redis permission cache with pub/sub (the in-process cache is invalidated by `perm_version`).
- Row-Level Security on business tables (arrives with the company-side modules that write to them).
- Real GST/PAN, SMS, WhatsApp and email providers (N7); malware scanning of uploads (files are type-sniffed and fingerprinted).
- CI pipeline and Terraform for AWS.
