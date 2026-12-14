"""Exam preparation: a 10-minute diagnostic for a new course, the exam date, a "Study now" session that mixes what is
due, what is weak and what needs a delayed retest, and exam readiness over time.

The AI is only used to write questions, through the same provider-neutral calls as Practice (llm.json with plain
JSON prompts), so any model works. Everything else here is plain arithmetic on the student's own answers.
"""
import json
from datetime import date, datetime, timedelta, timezone

from . import db, learner, quality, study
from .llm import LLM, LLMError
from .retrieval import Hit, format_sources, search

DIAGNOSTIC_SIZE = 10
MASTERED = 0.8   # a concept at or above this counts as mastered
WEAK = 0.7       # below this, a concept is a weak spot (same line as the practice plan's focus)


# ---------- dates ----------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def days_left(exam_date: str | None, today: date | None = None) -> int | None:
    """Whole days from today to the exam (0 = today). None if no date is set or it can't be read."""
    if not exam_date:
        return None
    try:
        exam = date.fromisoformat(exam_date[:10])
    except ValueError:
        return None
    return (exam - (today or _now().date())).days


def _ts(text: str) -> datetime:
    """Stored timestamps: 'YYYY-MM-DD HH:MM:SS' (UTC, from the database) or ISO with an offset (review cards)."""
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


# ---------- diagnostic ----------

DIAGNOSTIC_TASK = """It is a DIAGNOSTIC: the student has just added this course and wants to find their weak topics
in about 10 minutes. Write exactly {n} questions, one per source (S1 to S{n}), each testing the single most important
idea of its own source, so every question covers a different topic.
- Each must be answerable in under a minute: at least {mcq} of them "mcq"; the rest "short" (one sentence).
- Typical exam difficulty (level 3 of 5): not trivia, not a long problem.
- Give every question a different "concept" name, specific to its source."""


def diagnostic_pages(conn: db.Conn, course_id: int, n: int = DIAGNOSTIC_SIZE) -> list[Hit]:
    """One page from each of n equal stretches of the course (lectures in upload order), so the diagnostic covers
    the whole course instead of whatever a search matches. Within a stretch the fullest page is used."""
    rows = conn.execute(
        """SELECT c.id, c.document_id, d.filename, c.page, c.text, c.figure FROM chunks c
           JOIN documents d ON d.id = c.document_id
           WHERE c.course_id = ? AND length(c.text) > 200 ORDER BY d.id, c.page""", (course_id,)).fetchall()
    pages = [Hit(*r) for r in rows if not quality.is_admin_page(r[4])] or [Hit(*r) for r in rows]
    if len(pages) <= n:
        return pages
    step = len(pages) / n
    return [max(pages[int(i * step): int((i + 1) * step)], key=lambda h: len(h.text)) for i in range(n)]


def make_diagnostic(conn: db.Conn, llm: LLM, course_id: int) -> int | None:
    """Write the diagnostic and record it. Its questions join spaced review once answered (not before), so an
    abandoned diagnostic leaves nothing due. Returns the diagnostic's id, or None if no question came back."""
    hits = diagnostic_pages(conn, course_id)
    if not hits:
        return None
    n = len(hits)
    sources = format_sources(hits, 1500)
    prompts, _ = study._existing(conn, course_id)
    user = (DIAGNOSTIC_TASK.format(n=n, mcq=max(1, n - 2)) + "\n\n"
            f"{study._profile_text(study.course_profile(conn, llm, course_id))}\n\n"
            "EXISTING QUESTIONS:\n" + ("\n".join(f"- {p}" for p in prompts) or "(none)") +
            f"\n\nSOURCES:\n{sources}")
    data = llm.json(study.GEN_SYSTEM, user, temperature=0.5)
    ids = study._store(conn, llm, course_id, data, hits, sources, prompts, n, with_cards=False, difficulty=3)
    if not ids:
        return None
    cur = conn.execute("INSERT INTO diagnostics (course_id, question_ids_json) VALUES (?, ?)",
                       (course_id, json.dumps(ids)))
    conn.commit()
    return cur.lastrowid


def diagnostic_summary(conn: db.Conn, course_id: int) -> dict | None:
    """The course's latest diagnostic: questions still to answer, and per-topic results so far."""
    d = conn.execute("SELECT * FROM diagnostics WHERE course_id = ? ORDER BY id DESC LIMIT 1", (course_id,)).fetchone()
    if not d:
        return None
    ids = json.loads(d["question_ids_json"])
    if not ids:
        return None
    marks = ",".join("?" * len(ids))
    qs = {r["id"]: r for r in conn.execute(f"SELECT * FROM questions WHERE id IN ({marks})", ids)}
    first = {}  # the diagnostic measures the first answer, before any practice
    for r in conn.execute(f"SELECT question_id, score, created_at FROM attempts WHERE question_id IN ({marks}) "
                          "ORDER BY id", ids):
        first.setdefault(r["question_id"], r)
    results, remaining = [], []
    for qid in ids:
        q = qs.get(qid)
        if q is None:
            continue  # its document was deleted
        cite = (json.loads(q["citations_json"]) or [{}])[0]
        if qid in first:
            results.append({"question_id": qid, "concept": q["concept"] or "General", "score": first[qid]["score"],
                            "filename": cite.get("filename", ""), "page": cite.get("page"),
                            "document_id": cite.get("document_id")})
        else:
            remaining.append(qid)
    finished = not remaining
    answered_at = [first[i]["created_at"] for i in first]
    return {
        "id": d["id"], "created_at": d["created_at"], "total": len(results) + len(remaining),
        "answered": len(results), "remaining": remaining, "finished": finished,
        "finished_at": max(answered_at) if finished and answered_at else None,
        "score": round(sum(r["score"] for r in results) / len(results), 3) if results else None,
        "weak": sorted([r for r in results if r["score"] < WEAK], key=lambda r: r["score"]),
        "strong": [r for r in results if r["score"] >= WEAK],
    }


# ---------- study now ----------

def session_size(left: int | None) -> int:
    """Longer sessions as the exam gets close."""
    if left is None or left < 0 or left > 21:
        return 10
    return 15 if left > 7 else 20


def retest_after(left: int | None) -> timedelta:
    """How long a concept rests before it is retested with a fresh question: 2 days normally, 1 in exam week."""
    return timedelta(days=1 if left is not None and 0 <= left <= 7 else 2)


def _interleave(groups: list[list[dict]]) -> list[dict]:
    """Round-robin across concepts, so two questions on the same idea don't come back to back."""
    out, i = [], 0
    while any(groups):
        g = groups[i % len(groups)]
        if g:
            out.append(g.pop(0))
        i += 1
    return out


def study_now(conn: db.Conn, llm: LLM, user_id: int, course_id: int, exam_date: str | None) -> dict:
    """One mixed session: reviews that are due, extra questions on weak concepts, and a fresh question on concepts
    that have rested a few days (a delayed retest checks the idea is still there, not that one question was
    remembered). Interleaved by concept. Returns the questions in order, each with why it is in the session."""
    left = days_left(exam_date)
    size = session_size(left)
    now = _now()
    picked: dict[int, dict] = {}

    def add(rows, reason: str, limit: int) -> None:
        for r in rows:
            if len(picked) >= limit:
                return
            if r["id"] not in picked:
                picked[r["id"]] = {"row": r, "reason": reason}

    # 1. Due reviews (FSRS): the most overdue first.
    add(conn.execute(
        """SELECT q.* FROM questions q JOIN review_cards r ON r.question_id = q.id
           WHERE q.course_id = ? AND r.due <= ? ORDER BY r.due LIMIT ?""",
        (course_id, now.isoformat(), size)).fetchall(), "due", size)

    # 2. Weak concepts: questions not yet due, weakest concept first. In the last week before the exam they are
    # pulled forward even if they were answered recently.
    mastery = study.concept_mastery(conn, course_id)
    weak = [c for c in mastery if c["mastery"] is not None and c["mastery"] < WEAK]
    for c in weak:
        add(conn.execute(
            """SELECT q.* FROM questions q JOIN review_cards r ON r.question_id = q.id
               WHERE q.course_id = ? AND q.concept = ? ORDER BY r.due LIMIT 3""",
            (course_id, c["concept"] if c["concept"] != "General" else "")).fetchall(), "weak", size)

    # 3. Delayed retest: concepts not practised for a couple of days that aren't already in the session.
    in_session = {p["row"]["concept"] for p in picked.values()}
    rest = retest_after(left)
    rested = [c for c in mastery if c["last_practiced"] and c["concept"] != "General"
              and c["concept"] not in in_session and now - _ts(c["last_practiced"]) >= rest]
    rested.sort(key=lambda c: (c["mastery"] if c["mastery"] is not None else 1, c["last_practiced"]))
    retest_ids: list[int] = []
    room = min(3, size - len(picked)) if len(picked) < size else 1
    if rested and room > 0:
        try:
            retest_ids = fresh_questions(conn, llm, user_id, course_id, [c["concept"] for c in rested[:room]])
        except LLMError:
            retest_ids = []  # no AI right now: the session still runs on existing questions
    if retest_ids:
        rows = conn.execute(f"SELECT * FROM questions WHERE id IN ({','.join('?' * len(retest_ids))})",
                            retest_ids).fetchall()
        add(rows, "retest", size + len(rows))

    # 4. Still room: questions coming due soonest, so a short session is still a full one.
    if len(picked) < size:
        add(conn.execute(
            """SELECT q.* FROM questions q JOIN review_cards r ON r.question_id = q.id
               WHERE q.course_id = ? ORDER BY r.due LIMIT ?""", (course_id, size * 2)).fetchall(), "ahead", size)

    order = {c["concept"]: i for i, c in enumerate(mastery)}
    groups: dict[str, list[dict]] = {}
    for p in picked.values():
        groups.setdefault(p["row"]["concept"] or "General", []).append(p)
    ordered = _interleave([groups[k] for k in sorted(groups, key=lambda k: order.get(k, len(order)))])
    counts = {k: sum(1 for p in ordered if p["reason"] == k) for k in ("due", "weak", "retest", "ahead")}
    return {"items": ordered, "size": len(ordered), "days_left": left, "counts": counts,
            "weak_concepts": [c["concept"] for c in weak[:5]]}


RETEST_TASK = """It is a DELAYED RETEST: the student practised each concept under RETEST CONCEPTS a few days ago.
Write exactly one NEW question per concept, in the order listed, with "concept" set to that exact name. Use a new
scenario, example or numbers: someone who memorised the earlier questions must gain nothing from it."""


def fresh_questions(conn: db.Conn, llm: LLM, user_id: int, course_id: int, concepts: list[str]) -> list[int]:
    """One new question per concept, written at this student's level, in one AI call."""
    hits: list[Hit] = []
    for c in concepts:
        # The pages the concept was practised from, then a search for it (another page may give a new angle).
        cited = conn.execute("SELECT citations_json FROM questions WHERE course_id = ? AND concept = ? "
                             "ORDER BY id DESC LIMIT 1", (course_id, c)).fetchone()
        found = [Hit(*r) for cite in (json.loads(cited[0]) if cited else [])[:1] for r in conn.execute(
            """SELECT ch.id, ch.document_id, d.filename, ch.page, ch.text, ch.figure FROM chunks ch
               JOIN documents d ON d.id = ch.document_id WHERE ch.document_id = ? AND ch.page = ?""",
            (cite["document_id"], cite["page"]))]
        found += search(conn, course_id, c, k=2)
        known = {h.chunk_id for h in hits}
        hits += [h for h in found[:2] if h.chunk_id not in known]
    if not hits:
        return []
    me = learner.profile(conn, user_id)
    plan = learner.practice_plan(conn, user_id, course_id, me)
    prompts, _ = study._existing(conn, course_id)
    sources = format_sources(hits, 1500)
    user = (RETEST_TASK + "\n\nRETEST CONCEPTS:\n" + "\n".join(f"- {c}" for c in concepts) + "\n\n"
            f"{study._profile_text(study.course_profile(conn, llm, course_id))}\n\n"
            f"{learner.practice_prompt(plan, me)}\n\n"
            "EXISTING QUESTIONS:\n" + ("\n".join(f"- {p}" for p in prompts) or "(none)") +
            f"\n\nSOURCES:\n{sources}")
    data = llm.json(study.GEN_SYSTEM, user, temperature=0.8)
    return study._store(conn, llm, course_id, data, hits, sources, prompts, len(concepts), with_cards=True,
                        difficulty=plan["level"])


# ---------- readiness ----------

def _mastery(scores: list[float]) -> float:
    """Recency-weighted, like Progress: scores newest first."""
    weights = [study.RECENCY_DECAY**i for i in range(len(scores))]
    return sum(w * s for w, s in zip(weights, scores)) / sum(weights)


def readiness(conn: db.Conn, course_id: int, exam_date: str | None, days: int = 30) -> dict:
    """How ready the student is: the average mastery over every concept the course has questions on so far
    (concepts never practised count as 0), per day for the last `days` days with any activity, plus today."""
    concepts_made = conn.execute(
        """SELECT concept, min(created_at) AS first FROM questions WHERE course_id = ? AND type != 'flashcard'
           GROUP BY concept""", (course_id,)).fetchall()
    attempts = conn.execute(
        """SELECT q.concept, a.score, a.created_at FROM attempts a JOIN questions q ON q.id = a.question_id
           WHERE q.course_id = ? AND q.type != 'flashcard' ORDER BY a.id""", (course_id,)).fetchall()
    # Concepts that only exist as unanswered mock-exam or diagnostic questions don't count yet.
    live = {r["concept"] for r in conn.execute(
        """SELECT DISTINCT q.concept FROM questions q LEFT JOIN review_cards r ON r.question_id = q.id
           WHERE q.course_id = ? AND q.type != 'flashcard' AND (r.question_id IS NOT NULL OR EXISTS
             (SELECT 1 FROM attempts a WHERE a.question_id = q.id))""", (course_id,))}
    first_seen = {r["concept"]: r["first"] for r in concepts_made if r["concept"] in live}

    def at(day_end: str) -> dict:
        scores: dict[str, list[float]] = {}
        for a in attempts:
            if a["created_at"] <= day_end:
                scores.setdefault(a["concept"], []).insert(0, a["score"])
        names = [c for c, t in first_seen.items() if t <= day_end] or list(scores)
        vals = {c: (_mastery(scores[c]) if c in scores else 0.0) for c in names}
        n = len(vals)
        return {"readiness": round(sum(vals.values()) / n, 3) if n else 0.0, "concepts": n,
                "mastered": sum(1 for v in vals.values() if v >= MASTERED),
                "practised": sum(1 for c in names if c in scores)}

    today = _now().date()
    active_days = sorted({a["created_at"][:10] for a in attempts if a["created_at"][:10] >=
                          (today - timedelta(days=days)).isoformat()})
    trend = [{"date": d, **at(f"{d} 23:59:59")} for d in active_days if d != today.isoformat()]
    now = at("9999")
    trend.append({"date": today.isoformat(), **now})
    diag = diagnostic_summary(conn, course_id)
    return {**now, "exam_date": exam_date, "days_left": days_left(exam_date), "trend": trend,
            "diagnostic": None if not diag else {k: diag[k] for k in ("id", "finished", "score", "answered", "total",
                                                                        "finished_at")}}
