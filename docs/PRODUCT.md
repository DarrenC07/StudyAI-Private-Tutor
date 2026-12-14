# StudyAI: what it does (Dec 2026)

Single source of truth for features. Planning and build threads both read this file.

## What it is
My personal learning project, built to practise LLM features, document
parsing, RAG and evals. It's an AI study tutor built on your own course material. It finds what you don't
know, makes you practise until you do, and tracks your progress with mastery
scores. It works for any subject (CS, nursing, law, business...) and runs as a
web app you can install on your phone. Studying only: not research, not
coding help.

## What I wanted to explore beyond grounded Q&A
Tools like NotebookLM already answer from your sources and make flashcards.
I wanted to go further and build an adaptive tutor that knows you and your exam: a learner profile, a study
plan paced to your exam date, real spaced repetition, application-style exam
questions and retests of concepts you missed. It doesn't rely on "learning
styles". It adapts to your measured results.

## Features today
- **Materials:** upload PDF, PowerPoint, text or Markdown. Answers cite the
  exact page. AI re-reads slides whose math comes out garbled or that have
  no text.
- **Chat tutor:** answers grounded in your slides, with tappable citations.
  Terms explained as they're used. Diagram slides appear mid-explanation;
  multi-slide examples become a step-through. Attach photos, PDFs, Word or
  PowerPoint; photo questions get a hint first. Chat history is saved.
- **Suggested prompts:** starters from your lectures, then deeper-dive,
  example and quiz suggestions after each answer. Taps are logged to learn
  how you study.
- **Create tools:** flashcards (join spaced review), one-page cheat sheet,
  timed mock exam with marking, concept map.
- **Library:** everything you've created, with search and filters. Export as
  PDF, Markdown, Anki/Quizlet CSV or PNG.
- **Practice:** ~40% understanding, ~60% application questions, written the
  way your field examines. No trivia. A second AI pass checks every answer
  key. Written answers get AI feedback. FSRS schedules reviews. A missed
  concept is retested with a new question.
- **Find my weak spots:** 10-minute diagnostic ranking topics to work on first.
- **Study now:** one mixed session of due reviews, weak spots and delayed
  retests; longer as the exam gets closer.
- **Progress:** exam readiness, 30-day trend, exam countdown, mastery per
  concept, weakest first.
- **How you learn:** per-user learner profile that adjusts practice.
- **Accounts:** Google, GitHub or email. Guests can start without an account
  and their courses move into the account they create. Courses are private.
- **Privacy:** account deletion deletes all data; data download; no pooled
  personalization; terms and privacy page.
- **Model-agnostic AI:** switching provider or model is a settings change.
- **Design:** "ink on paper", dark mode, desktop and phone.
