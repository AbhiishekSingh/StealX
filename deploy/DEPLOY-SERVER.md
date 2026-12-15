# Steel Exchange (new web app): deploy on the Hostinger VPS

Target: **https://steelx.q1ssl.com** (Cloudflare proxied, like steel.q1ssl.com).
Code: `/var/www/steelx/StealX` (the repo you cloned; it holds `steelx-api` and `steelx-web`).
Everything below is **additive**: new packages, a new service, a new Nginx file. ERPNext, MariaDB, the
existing Node app (steel.q1ssl.com), the Flutter web app (app.q1ssl.com, `steelx-web.conf`), the
prototypes on 8082/8085 and other sites are not touched.

| Part | Where |
|---|---|
| API (FastAPI) | systemd service `steelx-api`, `127.0.0.1:7130` |
| Database | the server's existing PostgreSQL (localhost:5432): new database `steelx`, new login `steelx` |
| Uploaded documents | `/var/lib/steelx/storage` (outside the web root) |
| Web app (React build) | `/var/www/steelx/StealX/steelx-web/dist`, served by Nginx |
| Nginx | new file `/etc/nginx/conf.d/steelx-platform.conf` |

Run everything as `root` over `ssh root@46.202.164.88` unless it says "on your PC".

---

## 0. Check first (nothing changes)
```bash
cd /var/www/steelx/StealX && ls            # must show steelx-api  steelx-web  deploy
ss -ltnp | grep ':7130' || echo "port 7130 free"
ss -ltnp | grep ':5432'                     # PostgreSQL already running here: that's expected
df -h /                                     # disk was 85% full; keep >5 GB free
```
Port 7130 must be free. Port 5432 is the existing PostgreSQL, which SteelX shares (see step 2).

## 1. Cloudflare (on your PC, in the Cloudflare dashboard)
DNS → Add record: **A**, name `steelx`, IPv4 `46.202.164.88`, **Proxied (orange cloud)**.
Do not change the SSL mode (it is zone-wide and already **Full**).

## 2. Packages: Python 3.11 only (PostgreSQL is already on this server)
PostgreSQL already runs here on `127.0.0.1:5432` for another app. **Don't install it again.**
SteelX gets its own database and login on that server, and nothing else changes.
```bash
pg_lsclusters                                        # note the version (12 or newer is fine)
# If "pg_lsclusters: command not found", PostgreSQL wasn't installed with apt: send Claude the output of
#   ps -o pid,cmd -C postgres | head -3   before going on.
sudo -u postgres psql -tAc "select 1 from pg_database where datname='steelx'"   # must print nothing
sudo -u postgres psql -tAc "select 1 from pg_roles where rolname='steelx'"      # must print nothing
```
If either of the last two prints `1`, stop: the name is taken. Use `steelx_platform` for the database and
login in step 3 and in `.env` instead.

Then add Python 3.11 next to the system Python (which stays 3.10, so ERPNext is unaffected):
```bash
apt update
apt install -y software-properties-common
add-apt-repository -y ppa:deadsnakes/ppa
apt update
apt install -y python3.11 python3.11-venv
python3.11 --version
```

## 3. Database and service user
```bash
DBPASS=$(python3 -c "import secrets;print(secrets.token_urlsafe(24))"); echo "DB password: $DBPASS"
sudo -u postgres psql -c "CREATE ROLE steelx LOGIN PASSWORD '$DBPASS';"
sudo -u postgres psql -c "CREATE DATABASE steelx OWNER steelx;"

useradd --system --home /var/lib/steelx --shell /usr/sbin/nologin steelx
mkdir -p /var/lib/steelx/storage && chown -R steelx:steelx /var/lib/steelx && chmod 750 /var/lib/steelx
```
Save the DB password in your password manager.

## 4. Backend settings (.env)
```bash
cd /var/www/steelx/StealX/steelx-api
cp ../deploy/env.production.example .env
python3 -c "import secrets;print('JWT  ', secrets.token_urlsafe(48))"
python3 -c "import os,base64;print('DATA ', base64.urlsafe_b64encode(os.urandom(32)).decode())"
nano .env      # paste: DB password into STEELX_DATABASE_URL, JWT into STEELX_JWT_SECRET, DATA into STEELX_DATA_KEY
chown root:steelx .env && chmod 640 .env
```
Keep a copy of `STEELX_DATA_KEY` in your password manager. Without it, saved authenticator secrets
can't be read and everyone would need new invites.

## 5. Backend install, database tables, first Super admin
```bash
cd /var/www/steelx/StealX/steelx-api
python3.11 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
.venv/bin/alembic upgrade head
.venv/bin/python -m app.seed
.venv/bin/python -m app.create_admin --name "Your Name" --email you@q1ssl.com
```
The last command prints an **invite link** (valid 72 h, works once). Open it after step 8: set a password
and scan the QR code with Google or Microsoft Authenticator.
Do **not** run `python -m app.seed --demo` on the server. The demo accounts use a public password and
it refuses to run in production anyway.

## 6. API service
```bash
cp /var/www/steelx/StealX/deploy/steelx-api.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now steelx-api
systemctl status steelx-api --no-pager
curl -s http://127.0.0.1:7130/api/health          # expect {"ok":true}
```
If it doesn't start: `journalctl -u steelx-api -n 50 --no-pager`. An "Unsafe settings for production"
message means a value in `.env` is still a placeholder.

## 7. Web app build (Node 20 from nvm, same as the existing steelx app)
```bash
export NVM_DIR="$HOME/.nvm"; . "$NVM_DIR/nvm.sh"; nvm use 20
cd /var/www/steelx/StealX/steelx-web
npm ci
npm run build              # uses .env.production (test mode off) and writes dist/
chmod -R o+rX dist
```

## 8. Nginx (new file only)
`steelx-web.conf` already exists on this server for the Flutter app (app.q1ssl.com). Don't touch it.
```bash
ls /etc/nginx/conf.d/steelx-platform.conf 2>/dev/null && echo "STOP: file exists" || echo "ok to add"
cp /var/www/steelx/StealX/deploy/steelx-platform.conf /etc/nginx/conf.d/steelx-platform.conf
nginx -t && systemctl reload nginx
curl -sk -o /dev/null -w "%{http_code}\n" --resolve steelx.q1ssl.com:443:127.0.0.1 https://steelx.q1ssl.com/   # expect 200
```
Then open **https://steelx.q1ssl.com/admin/login** and use your invite link.

## 9. Background jobs and nightly backup (one time)
Jobs (stock cutoff, reminders, quote expiry, delivery auto-accept, document expiry, commission) run every minute
from a systemd timer; failures retry with a growing wait and then alert all Super admins. The database is backed
up every night at 02:30 India time to `/var/backups/steelx` (14 days kept).
```bash
cd /var/www/steelx/StealX
cp deploy/steelx-jobs.service deploy/steelx-jobs.timer deploy/steelx-backup.service deploy/steelx-backup.timer /etc/systemd/system/
mkdir -p /var/backups/steelx && chown postgres:postgres /var/backups/steelx && chmod 700 /var/backups/steelx
chmod +x deploy/steelx-backup.sh
systemctl daemon-reload
systemctl enable --now steelx-jobs.timer steelx-backup.timer
systemctl list-timers 'steelx-*'                        # both listed with a next run time
systemctl start steelx-backup.service && journalctl -u steelx-backup -n 5 --no-pager   # first backup now: "Backup OK"
```
Backups on the same disk don't survive a lost server: copy `/var/backups/steelx` elsewhere regularly.

**Row-level security needs a normal database role.** The app's role must own the tables and must not be a
superuser (a superuser skips the company filter). Check once:
```bash
sudo -u postgres psql -Atc "SELECT rolname, rolsuper FROM pg_roles WHERE rolname = 'steelx'"   # expect: steelx|f
```

## Update to a new version (after every `git push` from your PC)
```bash
cd /var/www/steelx/StealX && git pull
cd steelx-api && .venv/bin/pip install -r requirements.txt && .venv/bin/alembic upgrade head && .venv/bin/python -m app.seed && cd ..
systemctl restart steelx-api
export NVM_DIR="$HOME/.nvm"; . "$NVM_DIR/nvm.sh"; nvm use 20
cd steelx-web && npm ci && npm run build && chmod -R o+rX dist
```
No Nginx reload is needed for updates.

## Operations
| Task | Command |
|---|---|
| API logs | `journalctl -u steelx-api -f` |
| Restart API | `systemctl restart steelx-api` |
| Health | `curl -s http://127.0.0.1:7130/api/health` |
| Database shell | `sudo -u postgres psql steelx` |
| Backup database now | `systemctl start steelx-backup.service` (nightly by timer; files in `/var/backups/steelx`) |
| Jobs log | `journalctl -u steelx-jobs -n 50 --no-pager` · System health page shows each job |
| Run one job now | `cd steelx-api && sudo -u steelx .venv/bin/python -m app.jobs stock_reminder` |
| Add another admin | In the app: Admin team (needs a second Super admin's approval) |

## Not live yet (by design)
- **Company (stockist / buyer) sign-in by SMS OTP** waits for the SMS provider decision. Until then,
  company users can't receive codes in production. Admin and NBFC sign-in (password + authenticator) work.
- **GST / PAN lookup** uses the test provider until the real provider is chosen.

## Remove completely
```bash
systemctl disable --now steelx-api steelx-jobs.timer steelx-backup.timer
rm /etc/systemd/system/steelx-api.service /etc/systemd/system/steelx-jobs.* /etc/systemd/system/steelx-backup.* && systemctl daemon-reload
rm /etc/nginx/conf.d/steelx-platform.conf && nginx -t && systemctl reload nginx
sudo -u postgres psql -c "DROP DATABASE steelx;" -c "DROP ROLE steelx;"   # only SteelX's own; the PostgreSQL server stays
rm -rf /var/lib/steelx /var/www/steelx
```
