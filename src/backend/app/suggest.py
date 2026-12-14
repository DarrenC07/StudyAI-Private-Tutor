"""Suggested prompts shown above the chat box.

Starters (before the first message) come from the course's own lecture names and slide headings, so they cost no
AI calls. Follow-ups after each answer come back in the same AI call as the answer (see study.ANSWER_SYSTEM).
"""
import random
import re
import sqlite3

KINDS = {"deeper", "example", "quiz", "guide", "teach", "attempt", "other"}

_GENERIC = re.compile(
    r"^(overview|summary|outline|agenda|introduction( to)?|questions\??|references|readings|comparison of results|"
    r"what are the takeaways\??|example|examples|recap|review)$|week \d|part \d", re.I)


def lecture_name(filename: str) -> tuple[int | None, str]:
    """'week3-sorting-part1 - Copy.pdf' -> (3, 'Sorting Part 1')"""
    stem = re.sub(r"\.[a-z0-9]+$", "", filename, flags=re.I)
    stem = re.sub(r"\s*-\s*copy(\s*\(\d+\))?$", "", stem, flags=re.I)
    m = re.search(r"(?:week|wk|lecture|lec|ch(?:apter)?|unit|module)[\s_-]*(\d+)", stem, re.I)
    week = int(m.group(1)) if m else None
    if m:
        stem = stem[:m.start()] + stem[m.end():]
    stem = re.sub(r"part[\s_-]*(\d+)", r"part \1", stem, flags=re.I)
    words = [w for w in re.split(r"[\s_\-]+", stem) if w]
    name = " ".join(w if w.isupper() else w.capitalize() for w in words)
    return week, name or filename


def _clean_title(t: str) -> str:
    t = re.sub(r"\s*\((example|examples|cont(inued)?\.?|\d+)\)\s*$", "", t.strip(), flags=re.I)
    if ":" in t and len(t.split(":")[0]) >= 4:  # "ARIES: Redo", "ARIES: Undo" -> "ARIES"
        t = t.split(":")[0]
    return t.rstrip(":?").strip()


def course_topics(conn: sqlite3.Connection, course_id: int, n: int = 20) -> list[str]:
    """Slide headings that recur (a topic taught over several slides), most covered first."""
    counts: dict[str, int] = {}
    for (title,) in conn.execute("SELECT title FROM chunks WHERE course_id = ? AND title != ''", (course_id,)):
        t = _clean_title(title)
        if 4 <= len(t) <= 60 and not _GENERIC.search(t) and not t.lower().startswith(("why ", "how to ", "what is in")):
            counts[t] = counts.get(t, 0) + 1
    ranked = sorted((t for t, c in counts.items() if c >= 2), key=lambda t: -counts[t])
    return ranked[:n]


def starters(conn: sqlite3.Connection, course_id: int, seed: int | None = None) -> list[dict]:
    docs = [r[0] for r in conn.execute("SELECT filename FROM documents WHERE course_id = ? ORDER BY id", (course_id,))]
    if not docs:
        return []
    rnd = random.Random(seed)
    lectures = sorted((lecture_name(f) for f in docs), key=lambda x: (x[0] is None, x[0] or 0, x[1]))
    out: list[dict] = []
    weeks = [w for w, _ in lectures if w is not None]
    if len(weeks) >= 2:
        first, last = weeks[0], weeks[min(2, len(weeks) - 1)]
        out.append({"text": f"Create a study guide for weeks {first}–{last}", "kind": "guide"})
    elif len(lectures) >= 2:
        out.append({"text": f"Create a study guide for {lectures[0][1]} to {lectures[-1][1]}", "kind": "guide"})
    else:
        out.append({"text": f"Create a study guide for {lectures[0][1]}", "kind": "guide"})
    topics = course_topics(conn, course_id)
    picks = rnd.sample(topics, k=min(3, len(topics)))
    if picks:
        out.append({"text": f"Teach me about {picks[0]}", "kind": "teach"})
    if len(picks) > 1:
        out.append({"text": f"Explain {picks[1]} with an example from the slides", "kind": "example"})
    if len(picks) > 2:
        out.append({"text": f"Quiz me on {picks[2]}", "kind": "quiz", "topic": picks[2]})
    elif not picks:
        out.append({"text": "What are the main topics in this course?", "kind": "teach"})
    return out


def clean_followups(raw) -> list[dict]:
    """Normalise the tutor's "next" list: at most 3 short suggestions, one of each kind where possible."""
    out: list[dict] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict):
            continue
        text = " ".join(str(item.get("text", "")).split())[:90]
        if len(text) < 4 or any(o["text"].lower() == text.lower() for o in out):
            continue
        kind = str(item.get("kind", "other")).lower()
        s = {"text": text, "kind": kind if kind in KINDS else "other"}
        if s["kind"] == "quiz":
            s["topic"] = " ".join(str(item.get("topic") or re.sub(r"^quiz me (on|about)\s+", "", text, flags=re.I))
                                  .split())[:80]
        out.append(s)
    return out[:3]
