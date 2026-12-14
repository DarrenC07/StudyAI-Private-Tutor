# StudyAI

An AI study tutor that works from your own lecture slides. It answers questions with page-level citations, finds the concepts you're weak on, and builds practice around them.

## Why I built it

I wanted to learn how AI apps work end to end: calling LLM APIs, building retrieval-augmented generation (RAG), parsing real documents, and measuring whether the output is any good. A study tutor for my own courses was a good test bed, because I could check its answers against real exams.

## Features

- **Grounded chat tutor:** answers come only from your uploaded slides, with tappable [S1] citations. When a slide has a diagram, the tutor shows it inline, and an example that runs over several slides becomes one step-through viewer.
- **Document ingestion:** course materials can be PDF, PPTX, TXT or Markdown, kept page by page so every answer can cite a page. Slides with garbled math or no text layer are re-read by a vision model. In chat you can also attach phone photos (including HEIC), PDF, PPTX, DOCX, text and code files.
- **Practice and review:** generated questions mix about 40% understanding and 60% application, written the way the course's field examines (cost problems for CS, priority scenarios for nursing, fact patterns for law). Answer keys are checked by a second AI pass. Reviews are scheduled with FSRS spaced repetition, and a missed concept is retested with a new question, never the same one.
- **Exam prep:** a 10-question diagnostic, a "Study now" session paced to your exam date, and a readiness trend.
- **Study tools:** flashcards, a one-page cheat sheet, a timed mock exam, and a concept map, each from one request. Exports to PDF, Markdown, Anki/Quizlet CSV, or PNG.
- **Learner profile:** adapts explanation style, difficulty, and practice format from how you actually study. You can see and override every trait.
- **Hint-first problem help:** gives a hint and reveals worked steps one at a time.
- **Accounts and privacy:** email, Google and GitHub sign-in. Courses are private to their owner, nothing is pooled across users, and deleting an account deletes all of its data.

## Results

I ran every eval with free Gemini models or a mock AI, on one real university course (9 lectures, 445 slides). There's no real-user data yet.

| Eval | Setup | Result |
| --- | --- | --- |
| Midterm benchmark | 18 questions from a past mock midterm, answer key removed, lectures only | 12/18 (67%) → 16/18 (89%) after reasoning fixes → 17/18 (94%) after retrieval changes |
| Answer-key accuracy | 54 generated questions, reviewed by hand | 52/54 correct (96%); every citation pointed at the right slide |
| Vision repair | Slides whose math fonts broke on PDF export | 169 of 445 (38%) garbled; all recovered except blank closing slides |
| Learner profile | Simulated students (`python -m app.simulate`), 4 personas, 30 sessions each, mock AI | 20/20 expected traits found; no cross-account leakage |
| Data isolation | Automated test over every course route | A second user gets 404 on all of them |

## How it works

```
question
  → full-text search over the course's pages (BM25, slide titles weighted 4x)
  → flag pages that contain diagrams
  → build the prompt: sources + learner profile + chat history
  → LLM call (fallback chain across models, per-user daily limit)
  → answer with [S#] citations, inline [FIG] slide images, and 3 follow-up suggestions from the same call
```

**Cost control:** one LLM call per tool (plus one for the answer-key check), follow-up suggestions returned in the same call as the answer, starter prompts built with no AI call at all, and a per-user daily call limit tracked in an `ai_usage` table.

**Model-agnostic:** every AI call goes through one wrapper over any OpenAI-compatible API (Gemini, Groq, OpenRouter, OpenAI, Ollama), so changing the model is a config change.

## Tech stack

| Layer | Tools |
| --- | --- |
| Backend | Python 3.11+, FastAPI, Pydantic |
| Frontend | React 19, TypeScript, Vite, installable PWA, KaTeX |
| Ingestion | pypdf, pypdfium2, python-pptx, python-docx, Pillow (with pillow-heif) |
| Retrieval | SQLite FTS5 (BM25) or Postgres full-text search (ts_rank) |
| Learning engine | FSRS spaced repetition (`fsrs` package), custom mastery and learner-profile code |
| Data | SQLite (default) or PostgreSQL 16 |
| Auth | Email and password (scrypt), Google and GitHub OAuth |
| Ops and testing | Docker, docker-compose (local Postgres), pytest (AI mocked), oxlint |

## Getting started

Needs Python 3.11+ and Node 20+. Two terminals, from the repo root:

```bash
# Terminal 1: API on http://localhost:8000
cd src/backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env             # Windows: copy; then set LLM_API_KEY (or LLM_PROVIDER=mock to try it without a key)
uvicorn app.main:app --reload

# Terminal 2: web app on http://localhost:5173
cd src/frontend
npm install
npm run dev
```

Or as one container serving the API and the web app:

```bash
docker build -t studyai .
docker run -p 8000:8000 -v studyai-data:/data -e LLM_PROVIDER=gemini -e LLM_API_KEY=your-key studyai
```

Main settings (in `src/backend/.env`): `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL` (a comma-separated fallback chain), `LLM_VISION`, `AI_CALLS_PER_DAY`, `DATABASE_URL` (blank = SQLite).

Providers, Postgres, Google/GitHub sign-in, deployment and backups are covered in [docs/SETUP.md](docs/SETUP.md).

## Testing

```bash
cd src/backend
pytest   # 62 tests pass with the AI mocked, so no API keys are needed; 1 Postgres test runs only with TEST_DATABASE_URL set
```

## How I built it

I built StudyAI solo over 9 days, using Claude Code as an AI pair programmer. I was the product owner and engineer. I decided what to build and the rules it had to follow (answers grounded in sources only, answer keys checked before they're shown, no data shared between users). I wrote the specs for each feature, ran every eval above, and reviewed each change (8 pull requests in the original private repo) before moving on. I also set up AI review agents (code review, eval runner, privacy audit) to check later changes.

## Roadmap

- [ ] Benchmark models and switch away from the free Gemini tier
- [ ] Semantic search (pgvector) next to full-text search, and compare against concept-graph retrieval
- [ ] Prerequisite links between concepts, to find the root cause of repeated mistakes
- [ ] Continuous integration (CI) with Postgres tests

## License

All rights reserved.
