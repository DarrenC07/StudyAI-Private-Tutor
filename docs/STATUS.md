# StudyAI status log

Newest first. Each change adds 2–4 lines: date · what changed · what's verified · next step.

## 2026-12-14 (README)
- Removed the "Why I built it" section from the README. Docs only; nothing to verify beyond a read-through.

## 2026-12-14 (fresh repository)
- Started this repository from the latest code, as one commit. StudyAI is now my learning project for LLM APIs, document parsing, RAG and evals. The earlier history lives in a private repo.
- Verified: pytest 62 passed / 1 skipped (Postgres, needs TEST_DATABASE_URL); oxlint 0 errors; frontend build OK.
- Docs reframed for a personal learning project: ROADMAP.md lists learning goals and experiments (no product trial, drop rule or feature freeze); CLAUDE.md and the agents follow it.
- Next: build evals/ from publishable material; benchmark models and leave the free Gemini tier.

## Before 2026-12-14 (condensed)
- 2026-12-08 · Flashcard and mock-exam answer keys must pass the second AI check (nothing is saved if the check can't run); per-user daily AI limit (`AI_CALLS_PER_DAY`, default 200, `ai_usage` table, in export and deletion) · 62 backend tests pass · Not yet run on a real model or Postgres.
- 2026-12-08 · Project docs (PRODUCT, ROADMAP, STATUS), CLAUDE.md, DESIGN.md and 5 review agents in .claude/agents · 60 tests pass; oxlint 0 errors · Known gap: no CI, so Postgres tests only run where TEST_DATABASE_URL is set.
- 2026-12-06 · Visual redesign ("ink on paper", dark mode); exam prep: diagnostic, exam date, Study now, readiness trend; model-agnostic AI layer · 60 tests pass · Try the diagnostic on a real course with a real model.
- 2026-12-04 · Learner profile; hint-first problem help; terms & privacy page; confirmed sign-ups, password reset, data export and deletion, backups · simulated students: 20/20 expected traits, no leakage between accounts · Run `python -m app.simulate --live --rounds 8` on a real model.
- 2026-12-01/02 · Accounts (email, Google, GitHub), Postgres, strict course ownership, guest courses follow the browser; study tools (flashcards, cheat sheet, mock exam, concept map), Library, exports · a test checks a second user gets 404 on every course route.
- 2026-11-30 · First real-course run: 9 lectures (445 slides); 52/54 answer keys correct (96%), the checker caught 1 of 2 wrong; past mock midterm 17/18 via chat (one reasoning miss remains). Gemini Flash's free tier allowed 20 requests a day, so Flash-Lite leads the fallback chain.
- Still open: check the weak-spots list against real exam results; watch retry and hint quality with a real model.
