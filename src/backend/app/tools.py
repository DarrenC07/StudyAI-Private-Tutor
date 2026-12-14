"""Study tools made from the chat's Create menu (or a plain request like "make flashcards on B+ trees"):
flashcard decks that feed spaced-repetition review, a one-page cheat sheet, a timed mock exam, and a concept map.

Each tool is one AI call, plus one to check the answer keys for flashcards and mock exams (and one to grade a mock
exam's written answers at the end), so they fit free-tier AI quotas.
"""
import json
import math
import re
import sqlite3

from . import retrieval, study
from .llm import LLM
from .quality import is_admin_page, is_meta_question
from .retrieval import Hit, format_sources
from .suggest import lecture_name

KINDS = ("flashcards", "cheatsheet", "exam", "conceptmap")
LABEL = {"flashcards": "Flashcards", "cheatsheet": "Cheat sheet", "exam": "Mock exam", "conceptmap": "Concept map"}

_TOOL = re.compile(
    r"\b(?P<kind>flash ?cards?|cheat ?sheet|crib sheet|formula sheet|summary sheet|condensed notes|"
    r"(?:mock|practice|sample|timed) (?:exam|test|midterm|final|quiz)|concept map|mind ?map)\b", re.I)
_ASK = re.compile(r"\b(make|create|generate|build|give|write|draw|prepare|set up|want|need|can i (get|have)|"
                  r"could i (get|have)|let'?s do|start)\b", re.I)


def detect(question: str) -> tuple[str, str] | None:
    """'make me flashcards on B+ trees' -> ('flashcards', 'B+ trees'). Only clear requests, not questions
    about the words themselves ("what is a concept map?")."""
    m = _TOOL.search(question)
    if not m or not _ASK.search(question):
        return None
    word = m.group("kind").lower()
    kind = ("flashcards" if "flash" in word else "conceptmap" if "map" in word
            else "exam" if re.search(r"exam|test|midterm|final|quiz", word) else "cheatsheet")
    t = re.search(r"\b(?:on|about|for|covering|of|from)\s+(.+)$", question[m.end():], re.I) or \
        re.search(r"\b(?:on|about|for|covering|of|from)\s+(.+?)\s*$", question[:m.start()], re.I)
    topic = t.group(1).strip(" .?!") if t else ""
    topic = re.sub(r"^(the|my|this|our)\s+(course|class|whole course|material|materials)$", "", topic, flags=re.I)
    return kind, topic


# ---------- choosing the pages a tool is made from ----------

_WEEKS = re.compile(r"\b(?:weeks?|wk|lectures?|lec|units?|chapters?|ch)\s*(\d+)\s*(?:-|–|to|through|and)?\s*(\d+)?", re.I)


def pick_sources(conn: sqlite3.Connection, course_id: int, topic: str, k: int) -> list[Hit]:
    """Pages to build from: the topic's best pages, or for 'weeks 1-3' / no topic, a spread across lectures.
    Agendas, summaries and reading lists are left out."""
    docs = conn.execute("SELECT id, filename FROM documents WHERE course_id = ? ORDER BY id", (course_id,)).fetchall()
    m = _WEEKS.search(topic or "")
    scope = [d[0] for d in docs]
    rest = topic
    if m:
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        scoped = [d[0] for d in docs if (w := lecture_name(d[1])[0]) is not None and lo <= w <= hi]
        if scoped:
            scope, rest = scoped, (topic[:m.start()] + topic[m.end():]).strip(" ,.-")
    words = retrieval._fts_query(rest) if rest else ""
    if words and len(scope) == len(docs) and not m:
        hits = retrieval.topic_search(conn, course_id, rest, k=k)
    else:
        per_doc = max(1, math.ceil(k / max(1, len(scope))))
        hits = []
        for doc_id in scope:
            rows = []
            if words:
                rows = retrieval.match(conn, retrieval._query(conn, "or", retrieval._terms(rest)),
                                       "c.document_id = ?", (doc_id,), per_doc * 2)
            if not rows:  # no topic words: the lecture's most substantial pages, in order
                rows = conn.execute(
                    """SELECT c.id, c.document_id, d.filename, c.page, c.text FROM chunks c
                       JOIN documents d ON d.id = c.document_id WHERE c.document_id = ?
                       ORDER BY length(c.text) DESC LIMIT ?""", (doc_id, per_doc * 3)).fetchall()
            doc_hits = [Hit(*r) for r in rows if not is_admin_page(r[4])][:per_doc]
            hits += sorted(doc_hits, key=lambda h: h.page)
    return [h for h in hits if not is_admin_page(h.text)][:max(k, 4)] or hits[:k]


# ---------- the tools ----------

FLASH_SYSTEM = """TASK: flashcards
Write flashcards from the numbered course sources for spaced-repetition review. The course can be in any field.
- 10-15 cards. Front: a short cue (a term, a "why...?", a "what happens if...", a formula to recall, a contrast,
  or a one-line mini-scenario). Back: the answer in at most 40 words, in plain language.
- Cover the important ideas, not trivia. Never about the course itself (section numbers, slide titles, readings).
- One idea per card. No two cards with the same answer.
- Use LaTeX ($...$) for formulas. Never mention source ids or "the slides" in the card text.
Return JSON: {"title": "short deck title", "cards": [{"front", "back", "concept" (2-5 words), "sources": ["S1"]}]}"""

SHEET_SYSTEM = """TASK: cheatsheet
Write a one-page cheat sheet (condensed notes) from the numbered course sources, for revising right before an exam.
- Organize by topic with short Markdown headings. Under each: the key definitions (one line each), rules, formulas
  (LaTeX $...$), and the one example or number worth remembering. Use a small table where comparing things helps.
- End each topic with a "Watch out:" line naming a common mistake or confusion, when there is one.
- Dense and scannable: bullets and fragments are fine, no introductions or conclusions. At most about 600 words.
- Only what the sources support. No course logistics, reading lists or section numbers.
- Never mention source ids or "the slides" in the text.
Return JSON: {"title": "short title", "markdown": "...", "sources": ["S1", ...]}"""

MAP_SYSTEM = """TASK: conceptmap
Build a concept map from the numbered course sources: the main ideas and how they relate.
- 8-16 nodes. Each node: a short label (1-4 words) and a one-sentence plain-language summary.
- Edges connect related nodes with a short relation label: e.g. "is a", "part of", "uses", "requires", "causes",
  "prevents", "measured by", "contrasts with", "leads to". Every node has at least one edge. About 1-2 edges per node.
- Prefer the ideas a student must understand and connect, not every term.
- Never mention source ids or "the slides" in labels or summaries.
Return JSON: {"title": "short title", "nodes": [{"id": "n1", "label", "summary", "sources": ["S1"]}],
"edges": [{"from": "n1", "to": "n2", "label": "uses"}]}"""

GRADE_BATCH_SYSTEM = """TASK: grade_batch
Grade each numbered written exam answer against its answer key and source excerpt. Accept correct answers in
different words; give partial credit for partly right answers. Write feedback to the student as "you".
Return JSON: {"results": [{"index": number, "score": number 0-1, "feedback": "1-2 sentences"}]}"""


def _cited(ids, hits: list[Hit]) -> list[dict]:
    return study._cite(ids, hits)


def _clean(text) -> str:
    return study._strip_refs(study._as_text(text))


def make_flashcards(conn: sqlite3.Connection, llm: LLM, course_id: int, hits: list[Hit], topic: str,
                    learner_text: str = "") -> dict:
    sources = format_sources(hits, 1500)
    data = llm.json(FLASH_SYSTEM, f"TOPIC: {topic or '(the whole course)'}\n\n{_with(learner_text)}SOURCES:\n{sources}",
                    temperature=0.4)
    candidates = []
    seen = set()
    for c in (data or {}).get("cards", [])[:20]:
        if not isinstance(c, dict):
            continue
        front, back = _clean(c.get("front")), _clean(c.get("back"))
        if not front or not back or study._norm(front) in seen or is_meta_question(front):
            continue
        seen.add(study._norm(front))
        candidates.append({"type": "flashcard", "prompt": front, "answer": back,
                           "concept": study._as_text(c.get("concept"))[:60],
                           "citations": _cited(c.get("sources"), hits) or _cited(["S1"], hits)})
    # The back of a card is its answer key: it passes the same second check as practice questions, and a card
    # the checker rejects (or can't check) is never shown or scheduled.
    study._verify(llm, candidates, sources, strict=True)
    cards = []
    for c in candidates:
        if c.get("_meta") or c.get("_issue") is not None:
            continue
        cur = conn.execute(
            """INSERT INTO questions (course_id, type, prompt, answer, explanation, concept, skill, citations_json)
               VALUES (?, 'flashcard', ?, ?, '', ?, 'knowledge', ?)""",
            (course_id, c["prompt"], c["answer"], c["concept"], json.dumps(c["citations"])))
        study.schedule_new(conn, cur.lastrowid)
        cards.append({"id": cur.lastrowid, "front": c["prompt"], "back": c["answer"], "citations": c["citations"]})
    if not cards:
        raise ValueError("None of the flashcards passed the answer check. Try again or name a topic.")
    return {"title": _title(data, "Flashcards", topic), "content": {"cards": cards}}


def make_cheatsheet(conn: sqlite3.Connection, llm: LLM, course_id: int, hits: list[Hit], topic: str,
                    learner_text: str = "") -> dict:
    data = llm.json(SHEET_SYSTEM, f"TOPIC: {topic or '(the whole course)'}\n\n{_with(learner_text)}SOURCES:\n{format_sources(hits, 1800)}",
                    temperature=0.3, reasoning="low")
    md = _clean(data.get("markdown"))
    if not md:
        raise ValueError("The AI didn't return a cheat sheet. Try again.")
    used = [int(n) for n in re.findall(r"\bS(\d+)\b", study._as_text(data.get("markdown")))]
    cites = _cited([f"S{n}" for n in used] + list(data.get("sources") or []), hits)
    return {"title": _title(data, "Cheat sheet", topic), "content": {"markdown": md, "citations": cites}}


def make_conceptmap(conn: sqlite3.Connection, llm: LLM, course_id: int, hits: list[Hit], topic: str,
                    learner_text: str = "") -> dict:
    data = llm.json(MAP_SYSTEM, f"TOPIC: {topic or '(the whole course)'}\n\n{_with(learner_text)}SOURCES:\n{format_sources(hits, 1200)}",
                    temperature=0.3, reasoning="low")
    nodes, ids = [], set()
    for n in (data or {}).get("nodes", [])[:20]:
        if not isinstance(n, dict) or not n.get("label"):
            continue
        nid = str(n.get("id") or f"n{len(nodes) + 1}")
        if nid in ids:
            continue
        ids.add(nid)
        nodes.append({"id": nid, "label": study._as_text(n["label"])[:40], "summary": _clean(n.get("summary")),
                      "citations": _cited(n.get("sources"), hits)})
    edges = []
    for e in (data or {}).get("edges", [])[:40]:
        if isinstance(e, dict) and str(e.get("from")) in ids and str(e.get("to")) in ids and e.get("from") != e.get("to"):
            edges.append({"from": str(e["from"]), "to": str(e["to"]), "label": study._as_text(e.get("label"))[:30]})
    if len(nodes) < 3:
        raise ValueError("The AI didn't return a usable concept map. Try again or name a topic.")
    linked = {e["from"] for e in edges} | {e["to"] for e in edges}
    nodes = [n for n in nodes if n["id"] in linked] or nodes
    return {"title": _title(data, "Concept map", topic), "content": {"nodes": nodes, "edges": edges}}


def make_exam(conn: sqlite3.Connection, llm: LLM, course_id: int, hits: list[Hit], topic: str,
              learner_text: str = "", n: int = 10) -> dict:
    # Questions are written now but kept out of Practice until the exam is handed in, so nothing is spoiled.
    # Not adapted to the student: a mock exam should feel like the real one (typical difficulty and mix).
    # strict: an exam marks your answers against its keys, so only keys that passed the second check are used.
    ids = study.generate_questions(conn, llm, course_id, hits, n, with_cards=False, strict=True)
    if not ids:
        raise ValueError("No exam questions passed the answer check. Try again.")
    minutes = max(5, round(sum(1.0 if t == "mcq" else 2.5 for (t,) in conn.execute(
        f"SELECT type FROM questions WHERE id IN ({','.join('?' * len(ids))})", ids))))
    title = f"Mock exam: {topic}" if topic else "Mock exam"
    return {"title": title, "content": {"question_ids": ids, "minutes": minutes, "submitted": None}}


MAKERS = {"flashcards": make_flashcards, "cheatsheet": make_cheatsheet, "conceptmap": make_conceptmap,
          "exam": make_exam}
SOURCE_COUNT = {"flashcards": 10, "cheatsheet": 14, "conceptmap": 14, "exam": 10}


def _with(learner_text: str) -> str:
    return f"{learner_text}\n\n" if learner_text else ""


def _title(data: dict, fallback: str, topic: str) -> str:
    t = study._as_text((data or {}).get("title")).strip()
    return (t or (f"{fallback}: {topic}" if topic else fallback))[:80]


def create(conn: sqlite3.Connection, llm: LLM, course_id: int, kind: str, topic: str, learner_text: str = "") -> dict:
    hits = pick_sources(conn, course_id, topic, SOURCE_COUNT[kind])
    if not hits:
        raise LookupError("No matching material. Upload documents first, or try a different topic.")
    made = MAKERS[kind](conn, llm, course_id, hits, topic, learner_text)
    cur = conn.execute("INSERT INTO study_items (course_id, kind, title, topic, content_json) VALUES (?, ?, ?, ?, ?)",
                       (course_id, kind, made["title"], topic, json.dumps(made["content"])))
    conn.commit()
    return {"id": cur.lastrowid, "kind": kind, "title": made["title"], "topic": topic, **made["content"]}


def summary(item: dict) -> str:
    """The chat's one-line reply when a tool is made."""
    k = item["kind"]
    if k == "flashcards":
        return (f"I made **{len(item['cards'])} flashcards**. They're also in your Practice review queue, "
                "so they'll come back on a spaced schedule.")
    if k == "cheatsheet":
        return "Here's your **cheat sheet**. Open it to read or print."
    if k == "exam":
        return (f"Your **mock exam** is ready: {len(item['question_ids'])} questions, {item['minutes']} minutes. "
                "The timer starts when you press Start.")
    return f"Here's a **concept map** with {len(item['nodes'])} ideas. Tap an idea to see what it is and ask about it."


# ---------- the mock exam ----------

def exam_view(conn: sqlite3.Connection, content: dict, out_fn) -> list[dict]:
    ids = content["question_ids"]
    rows = {r["id"]: r for r in conn.execute(
        f"SELECT * FROM questions WHERE id IN ({','.join('?' * len(ids))})", ids)}
    show = content.get("submitted") is not None
    return [out_fn(rows[i], with_answer=show) for i in ids if i in rows]


def grade_exam(conn: sqlite3.Connection, llm: LLM, content: dict, answers: dict[str, str]) -> dict:
    ids = content["question_ids"]
    rows = {r["id"]: r for r in conn.execute(
        f"SELECT * FROM questions WHERE id IN ({','.join('?' * len(ids))})", ids)}
    results: dict[int, dict] = {}
    written = []
    for qid in ids:
        q = rows.get(qid)
        if q is None:
            continue
        response = (answers.get(str(qid)) or "").strip()
        if not response:
            results[qid] = {"score": 0.0, "feedback": "No answer given."}
        elif q["type"] == "mcq":
            ok = study._norm(response) == study._norm(q["answer"])
            results[qid] = {"score": 1.0 if ok else 0.0, "feedback": "Correct." if ok else f"The answer is: {q['answer']}"}
        else:
            written.append((qid, q, response))
    if written:
        listing = []
        for i, (qid, q, response) in enumerate(written):
            cites = json.loads(q["citations_json"])
            src = " ".join(r[0] for c in cites for r in conn.execute(
                "SELECT text FROM chunks WHERE document_id = ? AND page = ?", (c["document_id"], c["page"])))[:1500]
            listing.append(f"[{i}] QUESTION: {q['prompt']}\nANSWER KEY: {q['answer']}\nSOURCE: {src}\n"
                           f"STUDENT ANSWER: {response}")
        try:
            data = llm.json(GRADE_BATCH_SYSTEM, "\n\n".join(listing), temperature=0, reasoning="low")
        except Exception:
            data = {}
        for r in (data or {}).get("results", []):
            try:
                qid = written[int(r.get("index"))][0]
                results[qid] = {"score": max(0.0, min(1.0, float(r.get("score", 0) or 0))),
                                "feedback": study._as_text(r.get("feedback"))}
            except (TypeError, ValueError, IndexError):
                continue
        for qid, q, _ in written:  # grading failed for these: compare with the key yourself
            results.setdefault(qid, {"score": 0.0, "feedback": "Couldn't be graded automatically; compare with the key."})
    # Every exam answer counts as practice: logged, and the question joins spaced review.
    for qid, r in results.items():
        rating = study.rating_for(r["score"])
        study.schedule(conn, qid, rating)
        conn.execute("INSERT INTO attempts (question_id, response, score, correct, feedback, rating) VALUES (?, ?, ?, ?, ?, ?)",
                     (qid, (answers.get(str(qid)) or "").strip(), r["score"], int(r["score"] >= 0.9), r["feedback"],
                      int(rating)))
    total = sum(r["score"] for r in results.values())
    return {"score": round(total / max(1, len(ids)), 3), "results": {str(k): v for k, v in results.items()},
            "answers": answers}
