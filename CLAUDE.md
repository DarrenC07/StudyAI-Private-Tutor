# StudyAI

My personal learning project: an AI study tutor built on the student's own
course material. I use it to practise LLM features, document parsing, RAG and evals.
What it does: docs/PRODUCT.md · Learning goals and next steps: docs/ROADMAP.md
Recent work and next steps: docs/STATUS.md (read it first)
Setup in detail (Windows, Postgres, accounts, deploy, backups): docs/SETUP.md

## Read before working
- Check docs/ROADMAP.md. If a task isn't on it, say so before writing code.
- UI work: follow DESIGN.md and use the frontend-design skill.
- Tell me whenever a change needs `pip install`, `npm install` or a restart.

## Commands
I run Windows (PowerShell). macOS/Linux: `source .venv/bin/activate`
instead of `.venv\Scripts\activate`, and `cp` instead of `copy`.

Backend (Python 3.11+, run in `src/backend`):
- Install: `python -m venv .venv` → `.venv\Scripts\activate` → `pip install -r requirements-dev.txt`
  → `copy .env.example .env` (then set `LLM_API_KEY`; without it `LLM_PROVIDER` defaults to `mock`)
- Dev server: `uvicorn app.main:app --reload` (API on http://localhost:8000, `/api/health`)
- Tests: `pytest` (no .env or API key needed: the AI is mocked. The Postgres test
  skips unless `TEST_DATABASE_URL` is set)
- No Python linter is configured.

Frontend (Node 20+, run in `src/frontend`):
- Install: `npm install` (`npm ci` for a clean install from the lockfile)
- Dev server: `npm run dev` → http://localhost:5173 (`npm run dev -- --host` to open it on a phone)
- Lint: `npm run lint` (oxlint; currently 5 React warnings, 0 errors)
- Typecheck: `npx tsc -b`
- Build: `npm run build` (typecheck + Vite build + PWA service worker into `dist/`)

Whole app: `docker build .` builds one container serving API + web app (root
`Dockerfile`). `docker compose up -d db` starts a local Postgres (needs
`STUDYAI_DB_PASSWORD` in a root `.env`).

Run tests and lint before calling any task done.

## Running in a cloud thread
Threads run in a fresh cloud sandbox, not on my laptop.
- There is no .env here. Tests must pass without real secrets: mock AI
  providers and external services. If a task truly needs a key, say so and
  stop; don't invent one.
- Package installs may be blocked. If a dependency is missing, report it
  rather than working around it.
- Nothing persists between threads except the repo. Commit work to a branch
  (never main) and note it in docs/STATUS.md.

## Architecture
- Frontend: React 19 + TypeScript + Vite in `src/frontend`, react-router,
  react-markdown with KaTeX for math, installable PWA (vite-plugin-pwa),
  desktop + phone. Pages in `src/pages/` (course tabs in `src/pages/course/`),
  shared UI in `src/components/`, API client in `src/api.ts`, design tokens
  at the top of `src/index.css`.
- Backend: Python FastAPI in `src/backend/app`. Routes in `main.py`
  (account routes in `account.py`, sign-in in `auth.py`). Ingestion
  `ingest.py` (PDF, PPTX, TXT, MD) + `vision.py` (AI re-read of garbled
  slides) + `figures.py`; retrieval `retrieval.py` (full-text search);
  practice, grading and answer-key check `study.py`; diagnostic, Study now and
  readiness `plan.py`; Create tools `tools.py`; learner profile `learner.py`;
  suggested prompts `suggest.py`; chat attachments `attachments.py`.
  Admin CLIs: `python -m app.users`, `app.claim`, `app.transfer`, `app.backup`,
  `app.simulate`.
- Database: SQLite by default (`src/backend/data/studyai.db`); Postgres when
  `DATABASE_URL` is set (psycopg, `docker-compose.yml` for local). Schema in
  `db.py`. Uploaded files live under `DATA_DIR`.
- Auth: Google, GitHub, email. Guest sessions migrate into new accounts.
  `ALLOWED_EMAILS` limits who can sign up.
- AI: model-agnostic provider layer in `llm.py` (any OpenAI-compatible API;
  presets for gemini, groq, openrouter and others). Switching provider/model
  is a settings change only (`LLM_PROVIDER`, `LLM_MODEL`, `LLM_BASE_URL`,
  `LLM_VISION`). Never call a provider SDK directly from feature code.
- Spaced repetition: FSRS (`fsrs` package, one card per question).

## Rules that must not break
- **Grounding:** tutor answers and generated questions come from the user's
  uploaded material and cite the page. No uncited claims presented as course
  content.
- **Answer keys:** every generated answer key passes the second AI check
  before it's shown or used for marking.
- **Privacy:** courses are private to their owner. Personalization is never
  pooled across users. Account deletion removes all of a user's data,
  everywhere; data export includes all of it. Any new table, bucket or cache
  holding user data must be added to both deletion and export
  (`account.py`).
- **No "learning styles":** adapt to measured results only.
- **Costs:** every AI call path respects per-user usage limits.
- Secrets live in .env only (`src/backend/.env`). Never print, log or commit them.

## Agents
- code-reviewer: review diffs before merge
- eval-runner: benchmark models, weak-spot accuracy, answer-key checks (evals/)
- privacy-auditor: check deletion/export coverage when the data model changes
- critic: strongest objections to a plan or design
- market-scout: how other study tools build a feature, writes to research/

## End of task
Append 2–4 lines to docs/STATUS.md: date, what changed, what's verified,
next step.
