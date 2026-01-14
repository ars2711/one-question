# One Question

I built this little project because I wanted something that felt like a weekly ritual: one question, one honest answer, and then you get to see the collective picture.

It’s intentionally **not** a forum and **not** social media.

- No logins, no usernames
- **No raw individual responses are ever returned or displayed** — only aggregated results

## What’s inside

- Backend: Flask (Python)
- DB: SQLite
- Frontend: plain HTML/CSS/JS (mobile-first)
- Charts: Chart.js (CDN)
- Motion/time polish: anime.js, AOS, moment.js (CDN)
- Installable as an app: PWA (manifest + service worker)

## Run it (Windows / PowerShell)

1. Create + activate a virtualenv

```powershell
cd "c:\Users\arsal\Desktop\ONE QUESTION"
python -m venv .venv
\.\.venv\Scripts\Activate.ps1
```

1. Install dependencies

```powershell
pip install -r backend\requirements.txt
```

1. Start the server

Recommended:

```powershell
./run.ps1
```

Or run directly (handy if you want to tweak env vars):

```powershell
$env:FLASK_ENV = "development"
$env:ADMIN_PASSWORD = "change-me"
$env:FLASK_SECRET_KEY = "change-me-too"
python backend\app.py
```

1. Open it

- <http://127.0.0.1:5000/>

## Admin (weekly update)

- Admin panel: <http://127.0.0.1:5000/admin>
- Set `ADMIN_PASSWORD` before starting the server.

### Question Pool + Used Questions

The app now keeps a persistent **Question Pool** (future questions) and a **Used Questions** archive in SQLite.

- The pool is editable from the admin dashboard.
- When a question is selected for a week (automatic rollover or admin publish), it is removed from the pool and recorded in the used archive.

### User Ideas

- Question ideas submitted from the homepage are stored in `question_suggestions` and also mirrored into `user_ideas` with `kind='question'`.
- Non-question ideas can be submitted via `POST /api/user-ideas` with JSON like `{ "idea_text": "...", "kind": "feature" }`.

## Privacy / anonymity notes

- Responses are stored without user identity.
- Aggregation shows counts/percentages and (for free text) clustered themes + word frequencies.
- There’s no endpoint that returns raw response text back to the public UI.

## Install (PWA)

- Open <http://127.0.0.1:5000/>
- If the browser supports it, an install button appears in the header.
- Key files: [frontend/static/manifest.webmanifest](frontend/static/manifest.webmanifest) and [frontend/static/sw.js](frontend/static/sw.js)

## Preferences

- Theme + dark/light mode + language are saved in cookies (and mirrored into localStorage for compatibility).
