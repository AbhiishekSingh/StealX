# Steel Exchange: web (Login, System Admin, Dashboard, Option F look)

Folders:
- `steelx-api`: backend (FastAPI + PostgreSQL)
- `steelx-web`: frontend (React + Vite)

## Updating from an older copy
Replace the old `steelx-api` and `steelx-web` folders completely. Don't copy the new files over the old ones.
Copy your own `steelx-api\.env` (database password) from the old folder into the new one.
If you have no `.env` yet, copy `.env.example` to `.env` and set `DATABASE_URL` to your PostgreSQL password and the database `steelx`.

### 1. Backend (terminal 1)
```
cd D:\StealX\steelx-api
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
alembic upgrade head
python -m app.seed
uvicorn app.main:app --reload --port 8000
```
For a new, empty database, use `python -m app.seed --demo` instead of `python -m app.seed`. It loads demo companies, stock and deals.
Check: open http://localhost:8000/api/health. It should show `ok`.

### 2. Frontend (terminal 2)
```
cd D:\StealX\steelx-web
npm install
npm run dev
```
`npm install` is required. This version uses new fonts (Bricolage Grotesque and Instrument Sans).

### 3. Open
- Admin: http://localhost:5173/admin/login, signing in as `admin@steelx.dev` / `SteelX@Demo2026`, then select "Fill the current code" (test mode).
- Company: http://localhost:5173/login, mobile `9800000001`. Test mode shows the code on screen.
- Press **Ctrl + F5** once after updating.
- Light / Dark / Match device: Settings → Appearance (sidebar, or the menu behind your name).

### Quick check that you are running this version
- The sign-in page shows only "Control room." on the left, in a black-and-white design.
- After admin sign-in, the dashboard title is "Dashboard" with red "overdue" and "at risk" chips. There is no greeting or date.

Python 3.12 is recommended.
