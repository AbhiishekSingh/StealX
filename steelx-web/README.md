# steelx-web — Steel Exchange web app

React 18 + Vite + TypeScript · Modules: **1 Login**, **2 System Admin**

```bash
npm install
npm run dev          # http://localhost:5173  (proxies /api to http://127.0.0.1:8000)
npm run build        # production build in dist/
npm run build -- --mode testing   # build for a test server, with test-mode helpers on
```
Start `steelx-api` first.

## Pages
| Path | Who |
|---|---|
| `/login` | Stockists and buyers: phone → OTP |
| `/admin/login` | Super admin / Verification officer: email + password → authenticator |
| `/nbfc/login` | NBFC: email + password → authenticator |
| `/invite/:token` | Invited staff: password → authenticator → backup codes |
| `/forgot-password`, `/reset-password/:token` | Admin and NBFC password reset |
| `/home` | Company workspace: sections shown from `/me/permissions`; signed-in devices |
| `/team` | Owners manage their own staff |
| `/admin/*` | System Admin panel: 24 screens, sidebar driven by module rights |
| `/support-view` | Read-only "view as user" tab opened by an admin |

## Design: "Tempered"
Slate `#17181C` and gunmetal `#202227` surfaces, chalk `#ECE8E0` text, straw `#D8B566` for actions.
The heat-tint colours steel takes on when tempered (220–320 °C) appear only in the hero bar,
which tints once as the page loads (and stays still when the user prefers reduced motion).
Type: Big Shoulders Display (headlines, code boxes) and IBM Plex Sans, self-hosted.
