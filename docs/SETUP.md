# StudyAI setup in detail

The [README](../README.md) has the quick start. This page covers everything else: AI providers, Windows
setup, Postgres, accounts and sign-in, deployment, data handling and backups.

## AI models
Set in `src/backend/.env`:

| `LLM_PROVIDER` | Notes |
|---|---|
| `gemini` (default) | Google AI Studio free tier. Free key: https://aistudio.google.com/apikey. Can read images (slides, photos). Free-tier prompts may be used by Google to improve its products. |
| `groq` | Free tier, fast, doesn't train on your data. Free key: https://console.groq.com/keys. Text only, so photos and figures are skipped. |
| `openrouter` | Many models behind one key; `:free` models have low daily caps. Set `LLM_VISION=true` if you pick a model that reads images. |
| `openai` | OpenAI's API; set `LLM_MODEL`. |
| any other name | Any OpenAI-compatible service: set `LLM_BASE_URL` and `LLM_MODEL` (and `LLM_VISION=true` if it reads images). |
| `ollama` | Fully local and private; needs a capable PC. |
| `mock` | No key; canned replies. For trying the UI offline. |

**Fallback:** `LLM_MODEL` takes a comma-separated chain. When a model is busy (503) or out of
quota (429), the next one is tried, then the whole chain once more after a short wait.
Gemini's default chain is `gemini-flash-lite-latest,gemma-4-31b-it,gemini-flash-latest`:
Flash-Lite first because Flash's free tier allowed only 20 requests a day in testing.

**Switching models is configuration only.** No feature is written for one model: every prompt asks for plain
JSON (parsed leniently, code fences and stray LaTeX escapes included), images go as standard data URLs, and two
optional request fields, a thinking budget (`reasoning_effort`) and JSON mode (`response_format`), are sent to
every model and dropped automatically, per model, the first time one rejects them. `LLM_VISION` says whether the
model reads images (default per provider); `LLM_REASONING=off` never sends the thinking budget.

## Getting started (Windows)

Needs Python 3.11+ and Node 20+. Run these in PowerShell from the `StudyAI` folder.

**First time only**
```powershell
cd src\backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
copy .env.example .env        # then edit src\backend\.env: set LLM_API_KEY
cd ..\frontend
npm install
```
The `.env` file goes in `src\backend\`, not in `src\backend\app\`.

**Each time: start it** (two terminals)
```powershell
# Terminal 1: API
cd src\backend
.venv\Scripts\activate
uvicorn app.main:app --reload

# Terminal 2: web app
cd src\frontend
npm run dev
```
Open http://localhost:5173. On your phone (same Wi-Fi), run `npm run dev -- --host` instead
and open the "Network" address it prints.

**Quit:** press `Ctrl+C` in each terminal, then run `deactivate` in the API terminal.

**After pulling new code:** rerun `pip install -r requirements-dev.txt` (with the venv active)
and `npm install`, in case dependencies changed.

macOS/Linux: same steps, but use `source .venv/bin/activate` and `cp` instead of `copy`.

**Tests:** `cd src\backend` then `pytest`. To run them on Postgres too, set `TEST_DATABASE_URL` to an
empty database you don't need (its tables are dropped), e.g.
`$env:TEST_DATABASE_URL="postgresql://studyai:<your password>@localhost:5432/studyai_test"` (create it first:
`docker compose exec db createdb -U studyai studyai_test`).

## Database: SQLite or Postgres
**SQLite (default):** nothing to install. Everything is in `src/backend/data/studyai.db`.

**Postgres** (what a hosted, multi-device setup uses). Easiest on Windows with
[Docker Desktop](https://www.docker.com/products/docker-desktop/):
```powershell
# from the StudyAI folder: pick your own password (letters and digits are simplest)
Set-Content .env "STUDYAI_DB_PASSWORD=pick-a-long-password"
docker compose up -d db
```
Then in `src\backend\.env` set
`DATABASE_URL=postgresql://studyai:pick-a-long-password@localhost:5432/studyai` and restart the API.
The database accepts connections from this computer only, not from other devices on your Wi-Fi.
(Started it before with the old built-in password? `docker compose down -v` deletes that empty database so
the new password takes effect; your SQLite data is untouched and is copied over again.)
(Without Docker: install Postgres 16 from postgresql.org, create a database, and point `DATABASE_URL` at it.)

**Your local data comes along.** The first time the API starts on an empty Postgres database, it copies
everything from `data/studyai.db` (same ids, so uploaded files and citations still match) and prints what
it copied. Your SQLite file is left untouched, so you can switch back by clearing `DATABASE_URL`. To copy
by hand: `python -m app.transfer [path\to\studyai.db]`.

Uploaded files stay in `data/uploads/` either way.

## Accounts
Email and password work with no setup: tap **Guest** at the bottom of the sidebar, then *Create an account*.

**Courses from before accounts** (your existing local data) have no owner, so nobody sees them, not even
the first person to sign up. To make them yours, create your account, then run once, in `src\backend` with
the venv active: `python -m app.claim you@example.com`. Only someone who can run commands on the computer or
server can do this. The API prints a reminder at start-up while any such courses are left.

**Google sign-in** (optional):
1. Go to https://console.cloud.google.com/apis/credentials (create a project if asked).
2. *OAuth consent screen*: User type **External**, fill in the app name and your email, and add
   yourself as a test user.
3. *Credentials → Create credentials → OAuth client ID*, type **Web application**.
4. Under *Authorized redirect URIs* add `http://localhost:5173/api/auth/google/callback`
   (and later `https://<your domain>/api/auth/google/callback` when deployed).
5. Put the client ID and secret in `src\backend\.env` as `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`,
   then restart the API. The Google button appears on the sign-in page.

**GitHub sign-in** (optional):
1. Go to https://github.com/settings/developers → *OAuth Apps* → *New OAuth App*.
2. Homepage URL `http://localhost:5173`; Authorization callback URL
   `http://localhost:5173/api/auth/github/callback`. (A GitHub OAuth app has one callback URL, so make a
   second app for the deployed site.)
3. *Generate a new client secret*, then set `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET` in `.env` and
   restart the API.

Locally, open the app at `http://localhost:5173` (not 127.0.0.1) so the callback address matches.

**Email (SMTP)** (optional locally; needed for email + password sign-up on a deployed site):
with an SMTP service set, new email + password accounts get a confirmation link and only work once it's opened,
and *Forgot your password?* sends a reset link. Any SMTP provider works (Brevo, Resend, Mailgun, Amazon SES, or
Gmail with an app password). In `.env`: `SMTP_HOST`, `SMTP_PORT` (587, or 465), `SMTP_USER`, `SMTP_PASSWORD`,
`SMTP_FROM` (e.g. `StudyAI <no-reply@yourdomain>`), and set `PUBLIC_URL` so the links point at your site.

**Who can sign up.** With `ALLOWED_EMAILS` set, an email + password account has to prove it owns its address
before it works (otherwise anyone could register a friend's approved email before they do). If the server can
send email, that's the confirmation link. If it can't, new accounts come through Google or GitHub only, and an
older unconfirmed password account can't sign in until its owner signs in with Google/GitHub on the same email
or you vouch for it: `python -m app.users verify you@example.com`. `python -m app.users list` shows every
account and whether it's confirmed; `python -m app.users password <email>` sets a password from the server.

**Terms & privacy.** `/privacy` (linked from sign-in and Settings) says what StudyAI stores, that uploads and
chats go to the AI provider, how deletion and backups work, and who to contact about copyright or privacy. Set
`CONTACT_EMAIL` to the address you want shown there. Google's OAuth consent screen asks for a privacy policy URL:
use `https://<your domain>/privacy`.

Sessions last 30 days (`SESSION_DAYS`) in an HttpOnly cookie; apps without cookies can send the same token
as `Authorization: Bearer <token>`. Passwords are hashed with scrypt (N=2^17; older hashes are upgraded at the
next sign-in), at most two at a time so a burst of sign-ins can't use up memory. 10 wrong passwords lock that
email for 15 minutes, and one network gets 30 sign-in/sign-up/reset requests per 15 minutes (counted per app
process; add a limit at your proxy too when you run several). Wrong-password answers are the same whether or not
the account exists. Changing or resetting a password signs out every other device.

## Deploy
The root `Dockerfile` builds one container that serves the API and the web app. Set as environment
variables on the host: `LLM_PROVIDER`, `LLM_API_KEY`, `DATABASE_URL` (Neon or Supabase have free
Postgres), `PUBLIC_URL` (the https address of the app, used for sign-in callbacks), the Google/GitHub keys
with that address's callback URLs, and **`ALLOWED_EMAILS`** (only these emails can create an account, so
strangers can't use your AI quota). For email + password accounts, also the `SMTP_*` settings (see Accounts).
`AI_CALLS_PER_DAY` (default 200, 0 = no limit) caps how many AI requests each person can make per UTC day;
over it, AI features answer "limit reached" while reviewing, answering multiple choice and uploads keep working.
Mount a persistent disk at `/data` for uploaded files, and set up backups (see Backups).
Free hosts: Render, Fly.io, Railway or Hugging Face Spaces.

## Your data
Course files live in `src/backend/data/` (set by `DATA_DIR`), and so does the database unless you use
Postgres. That folder and `.env` are git-ignored, so course material and keys never reach GitHub.

Each person can download everything StudyAI holds about them (Settings → *Download my data*: a ZIP with their
uploaded files and their courses' questions, answers, review schedule, chats and study tools as JSON) and delete
their account (*Delete my account*), which removes every course, file and session. Deleting a document removes
its file and slide images too; questions that cited only that document are removed, or, if you've answered them,
kept for your progress but taken out of review.

Everything that personalizes StudyAI (chat history, answers and mastery, the review schedule, the suggestion log
of how someone likes to learn, the learning profile and its signals, each course's inferred field) belongs to one
person; nothing
is pooled across users, and account deletion removes all of it (a test checks every table is empty afterwards).
Backups are the one exception: a deleted account stays in older backup archives until they roll off
(`BACKUP_KEEP` days with daily backups, 14 by default), so say that in your privacy policy.

## Backups
`python -m app.backup` (in `src\backend`, venv active) writes one archive with the database and the uploaded
files to `backups/` (`BACKUP_DIR`), keeping the newest 14 (`BACKUP_KEEP`). It's safe while the app runs.
To put one back, stop the app and run `python -m app.backup restore backups\studyai-backup-<time>.tar.gz --yes`.

- **SQLite** needs nothing else. **Postgres** needs `pg_dump`/`pg_restore` of the server's major version (16 for
  the docker-compose database: `docker compose exec db pg_dump ...` works too). On a hosted database (Neon,
  Supabase, Render), turn on its own automatic backups as well; the archive then mainly protects the files.
- Schedule it: Windows Task Scheduler (daily, program `python`, arguments `-m app.backup`, start in
  `...\src\backend`), or cron on a server: `0 3 * * * cd /app && python -m app.backup`.
- Copy the archives somewhere other than the same disk (a synced folder, or object storage), and restore one
  into a scratch `DATA_DIR` once to be sure it works.

## Project layout
```
src/backend/app/     FastAPI app: main.py (routes), ingest.py (file text), vision.py (slide re-read),
                     attachments.py (chat files), retrieval.py (search), study.py (questions, grading,
                     mastery), llm.py (AI providers and fallback), db.py (schema; SQLite or Postgres),
                     auth.py (accounts, sign-in, email links), mail.py (SMTP), account.py (export, delete
                     account), backup.py (backup/restore), users.py (owner's account commands),
                     transfer.py (SQLite → Postgres copy), learner.py (learning profile and practice
                     plan), simulate.py (simulated-student evaluation)
src/backend/tests/   pytest suite
src/frontend/src/    React app: pages/course/*Tab.tsx (one per tab), pages/SignInPage.tsx, api.ts, auth.tsx, drafts.ts
docker-compose.yml   Postgres for local development
CLAUDE.md, DESIGN.md how to work on the code; the look
docs/                PRODUCT.md (what it does), ROADMAP.md (learning goals, next steps), STATUS.md (work log)
research/            notes on other study tools and learning science
```
