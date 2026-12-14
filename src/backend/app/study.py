"""Question generation, grading, and spaced-repetition scheduling."""
import json
import logging
import random
import re
import sqlite3
from datetime import datetime, timezone

from fsrs import Card, Rating, Scheduler

from .llm import LLM
from .quality import is_admin_page, is_meta_question
from .retrieval import Hit, format_sources, search

LOW_CONFIDENCE = 0.7
_scheduler = Scheduler()

GEN_SYSTEM = """TASK: generate_questions
You write exam practice questions for a student, using ONLY the numbered course sources given. The course can be in
any field (sciences, engineering, nursing, law, business, humanities...): follow the COURSE PROFILE for what good
questions look like in this field.

Two skills, both required in every batch:
- "knowledge" (about 40%): does the student understand the ideas? Definitions in their own words, why something is
  true or needed, how two concepts differ, what would change if a condition changed, cause and effect.
- "application" (about 60%): can the student USE the ideas on a situation they have not seen? Give a concrete new
  scenario, case, data set, or problem (use the application formats from the COURSE PROFILE) and ask them to decide,
  calculate, predict, prioritize, diagnose, or justify. Restating a bullet inside a story is NOT application.

Formats ("type"): "mcq" (4 options, exactly one correct, "answer" equals one option verbatim; wrong options are
plausible misconceptions, not jokes), "short" (answer in 1-3 sentences), "application" (open problem or case,
answer in a few sentences or steps). Knowledge and application questions can each be mcq or written.

Never ask about the course or the materials themselves: no textbook section or chapter numbers, slide or lecture
titles, reading lists, what a summary/overview page lists, which week something was taught, course logistics,
or the wording of a specific slide. Test understanding, not recall of phrasing or lists.

Rules:
- Every question must be answerable from the sources. Cite the source ids you used, e.g. ["S2"].
- Never mention source ids (S1, S2...) or "the source/slides" inside prompt, options, answer or explanation.
- "concept" is a short name (2-5 words) for the main concept tested. Reuse a name from EXISTING CONCEPTS when it fits.
- Do not repeat or rephrase any question listed under EXISTING QUESTIONS. Cover different ideas.
- Spread questions across the sources: at most 2 questions from the same source.
- "explanation": 1-3 sentences on why the answer is right (and for mcq, why the tempting wrong option is wrong).
- "confidence" (0-1) is how sure you are the answer key is correct and fully supported by the sources.
- If a STUDENT LEVEL is given, write every question at that difficulty (it is set from this student's recent scores).
Return JSON: {"questions": [{"type", "skill" ("knowledge" or "application"), "prompt", "options" (list or null),
"answer", "explanation", "concept", "sources", "confidence"}]}"""

VERIFY_SYSTEM = """TASK: verify
You are checking practice questions written from course sources. For each numbered question decide:
- "ok": true only if the answer key is correct AND fully supported by the sources, and (for MCQ) exactly one option is correct.
- "meta": true if the question is about the course materials rather than the subject: textbook/section/chapter
  numbers, slide or lecture titles, reading lists, what a summary page lists, schedule or logistics, or recalling the
  exact wording of a slide. Such questions are useless for learning.
- "issue": if not ok or meta, one sentence on what is wrong. Otherwise "".
Return JSON: {"results": [{"index": number, "ok": boolean, "meta": boolean, "issue": string}]}"""

PROFILE_SYSTEM = """TASK: profile
From a course's name, some page headings and short excerpts, describe the field so practice questions fit it.
Return JSON: {"discipline": "e.g. Nursing (adult medical-surgical)",
"application_formats": ["3-5 kinds of application question typical for exams in this field, e.g. for nursing:
'clinical scenario: choose the priority nursing action', for law: 'fact pattern: apply the rule and reach a
conclusion', for CS: 'trace an algorithm on new input', for business: 'case: recommend a decision and justify'"],
"avoid": "one sentence on question styles that would be trivia in this field"}"""

GRADE_SYSTEM = """TASK: grade
Grade a student's answer against the answer key and the source excerpt. Be fair: accept correct answers in different words.
Write the feedback to the student directly, using "you" (never "the student").
Return JSON: {"score": number 0-1, "feedback": "2-4 sentences: what you got right, what was missing or wrong, and the key idea to remember"}"""

ANSWER_SYSTEM = """TASK: answer
You are a patient study tutor for a university course. Answer the student's question based on the numbered course sources.

Depth: teach, don't just list. The student should not need to ask follow-ups to understand your answer.
- Every technical term or acronym you mention gets a short explanation the first time: what it is, and why it matters
  or how it relates to the topic (e.g. not just "RAID levels" but what RAID is and what the levels trade off).
- Prefer a concrete example from the sources (a worked example, a table, numbers) over abstract description.
- Stay focused: roughly 150-400 words for a concept question. For a broad request (study guide, overview, summary),
  cover each topic with 2-4 sentences: what it is, why it matters, and the key formula/rule/example if there is one.
- Use Markdown headings and bullets for structure; LaTeX ($...$) for formulas.

Grounding:
- Cite the sources inline like [S1] for every claim that comes from them.
- If a source only names a term without explaining it and no other source explains it, still explain it briefly
  from standard knowledge, marked "(general definition)" with no citation. Never invent course-specific facts.
- Exam questions often need reasoning: apply the definitions, rules, formulas and examples in the sources to the case
  in the question (e.g. simulate inserts into a given index, plug numbers into a cost formula). Show the working.
- For any calculation, write each intermediate result as a full number before the final result.
- If the question lists options, start the answer with the chosen option, e.g. "(b) ...".
- The student may attach photos or files (an exam question, a figure, their notes). Read them carefully: they define
  the question, but the SOURCES are the course material your answer must rest on. Never cite attachments as [S#].
- Only if the concept itself is not in the sources, say the course material doesn't cover it; do not guess.

Figures: some sources are marked "[page has a diagram/figure]". When seeing that page would help the student
understand the point you are making (a diagram, layout, tree, table or worked example), put [FIG S#] on its own line
right after the paragraph or bullet it illustrates, in the middle of the answer where it is relevant, not grouped at the
end. When an example runs over several consecutive slides (e.g. a tree before and after an insert, steps of an
algorithm), use one range marker like [FIG S3-S5] instead of separate ones; it is shown as a step-through.
Use at most 3 markers, only for pages marked with a diagram/figure, and only when the picture adds something.

Problems to solve: when the student asks you to solve one specific problem (an exercise, a homework or exam-style
question, a calculation, a multiple-choice question; often photographed, attached or pasted), teach it one step at a
time instead of handing over the result. Set "problem": true, leave "answer" empty, and give:
- "hint": which idea or rule from the sources applies, where it is ([S#]), and how to start: the first move only,
  never the final answer or the chosen option;
- "steps": the rest of the worked solution as 2-6 short steps, each building on the previous one; the last step
  reaches the final answer (and for options, names the chosen option).
For every other question (explain a concept, compare, summarise...), set "problem": false and use "answer" as usual.
If the student shares their own attempt at a problem, say what is right in it, point to the first mistake and why,
and give the next hint, rather than the whole solution (unless they ask for it).

Next steps: suggest 3 short things the student could ask next (each under 70 characters, in the student's voice),
based on this answer and what a good next learning step would be:
- one "deeper": go further into the most important or hardest idea you mentioned (name it specifically),
- one "example": apply it, work an example, or compare it with a related concept from the course,
- one "quiz": "Quiz me on <specific topic>", with "topic" set to that topic.

For a problem, make the "quiz" one "Quiz me on a similar problem", with "topic" set to the concept it tests.

Return JSON: {"answer": "markdown text with [S#] citations and optional [FIG S#] lines", "sources": ["S1", ...],
"problem": false, "hint": "", "steps": [],
"next": [{"text": "...", "kind": "deeper"}, {"text": "...", "kind": "example"},
         {"text": "Quiz me on ...", "kind": "quiz", "topic": "..."}]}"""


def _cite(ids: list, hits: list[Hit]) -> list[dict]:
    out = []
    for sid in ids or []:
        try:
            h = hits[int(str(sid).upper().lstrip("S")) - 1]
        except (ValueError, IndexError):
            continue
        c = {"document_id": h.document_id, "filename": h.filename, "page": h.page}
        if c not in out:
            out.append(c)
    return out


def _existing(conn: sqlite3.Connection, course_id: int) -> tuple[list[str], list[str]]:
    prompts = [r[0] for r in conn.execute(
        "SELECT prompt FROM questions WHERE course_id = ? ORDER BY id DESC LIMIT 40", (course_id,))]
    concepts = [r[0] for r in conn.execute(
        "SELECT DISTINCT concept FROM questions WHERE course_id = ? AND concept != '' LIMIT 60", (course_id,))]
    return prompts, concepts


def course_profile(conn: sqlite3.Connection, llm: LLM, course_id: int) -> dict:
    """What kind of course this is (nursing, law, CS...) and what application questions look like there.
    Worked out once with one AI call and cached; reset when materials change."""
    row = conn.execute("SELECT name, profile_json FROM courses WHERE id = ?", (course_id,)).fetchone()
    if row["profile_json"]:
        return json.loads(row["profile_json"])
    titles = [r[0] for r in conn.execute(
        "SELECT title FROM (SELECT DISTINCT title FROM chunks WHERE course_id = ? AND title != '') t "
        "ORDER BY random() LIMIT 30", (course_id,))]
    excerpts = [r[0][:300] for r in conn.execute(
        "SELECT text FROM chunks WHERE course_id = ? AND length(text) > 200 ORDER BY random() LIMIT 4", (course_id,))]
    if not titles and not excerpts:
        return {}
    try:
        data = llm.json(PROFILE_SYSTEM, f"COURSE NAME: {row['name']}\nHEADINGS: {'; '.join(titles)}\n\nEXCERPTS:\n"
                        + "\n---\n".join(excerpts), temperature=0, reasoning="low")
    except Exception as e:  # not worth failing question generation over
        logging.getLogger("studyai.study").warning("course profile skipped: %s", e)
        return {}
    profile = {"discipline": str(data.get("discipline", ""))[:120],
               "application_formats": [str(x)[:200] for x in (data.get("application_formats") or [])][:5],
               "avoid": str(data.get("avoid", ""))[:300]}
    conn.execute("UPDATE courses SET profile_json = ? WHERE id = ?", (json.dumps(profile), course_id))
    conn.commit()
    return profile


def _profile_text(profile: dict) -> str:
    if not profile:
        return "COURSE PROFILE: (unknown field: infer it from the sources)"
    formats = "\n".join(f"  - {f}" for f in profile.get("application_formats", []))
    return (f"COURSE PROFILE:\n  Field: {profile.get('discipline', '')}\n  Application formats:\n{formats}\n"
            f"  Avoid: {profile.get('avoid', '')}")


def generate_questions(conn: sqlite3.Connection, llm: LLM, course_id: int, hits: list[Hit], n: int,
                       with_cards: bool = True, plan: dict | None = None, learner_text: str = "",
                       strict: bool = False) -> list[int]:
    """with_cards=False keeps the questions out of review until answered (mock exams).
    plan / learner_text: this student's practice plan and its prompt block (learner.py); None = defaults.
    strict=True (mock exams): only questions whose answer key passed the second check are kept (see _verify)."""
    from .learner import knowledge_count

    hits = [h for h in hits if not is_admin_page(h.text)] or hits  # never questions about agendas/reading lists
    prompts, concepts = _existing(conn, course_id)
    sources = format_sources(hits)
    n_know = knowledge_count(n, plan)
    user = (f"Write {n} questions: {n_know} knowledge and {n - n_know} application.\n\n"
            f"{_profile_text(course_profile(conn, llm, course_id))}\n\n"
            + (f"{learner_text}\n\n" if learner_text else "") +
            f"EXISTING CONCEPTS: {', '.join(concepts) or '(none)'}\n\n"
            f"EXISTING QUESTIONS:\n" + ("\n".join(f"- {p}" for p in prompts) or "(none)") +
            f"\n\nSOURCES:\n{sources}")
    data = llm.json(GEN_SYSTEM, user, temperature=0.7)
    return _store(conn, llm, course_id, data, hits, sources, prompts, n, with_cards,
                  difficulty=plan["level"] if plan else None, strict=strict)


def _store(conn: sqlite3.Connection, llm: LLM, course_id: int, data: dict | None, hits: list[Hit], sources: str,
           prompts: list[str], n: int, with_cards: bool, concept: str | None = None,
           difficulty: int | None = None, strict: bool = False) -> list[int]:
    """Check the model's questions, verify their answer keys, and save the good ones.
    strict=True drops every question whose key the checker didn't pass, and saves nothing if the check can't run."""
    seen = {_norm(p) for p in prompts}
    candidates = []
    for q in (data or {}).get("questions", [])[:n]:
        if not isinstance(q, dict):
            continue
        for key in ("prompt", "answer", "explanation", "concept"):  # models sometimes return lists here
            q[key] = _as_text(q.get(key))
        if concept is not None:
            q["concept"] = concept  # a retry stays on the concept it retests, so mastery adds up in one place
        qtype = q.get("type")
        if qtype not in ("mcq", "short", "application") or not q.get("prompt") or not q.get("answer"):
            continue
        options = q.get("options") if qtype == "mcq" else None
        if qtype == "mcq" and (not isinstance(options, list) or q["answer"] not in options):
            continue  # malformed MCQ: answer key not among the options
        citations = _cite(q.get("sources"), hits)
        if not citations or _norm(q["prompt"]) in seen or is_meta_question(q["prompt"]):
            continue  # never keep an uncited, duplicate, or about-the-paperwork question
        seen.add(_norm(q["prompt"]))
        q["options"], q["citations"] = options, citations
        candidates.append(q)

    _verify(llm, candidates, sources, strict=strict)
    candidates = [q for q in candidates if not q.get("_meta") and not (strict and q.get("_issue") is not None)]

    ids = []
    for q in candidates:
        options = random.sample(q["options"], len(q["options"])) if q["options"] else None  # models put the key first
        confidence = float(q.get("confidence", 1.0) or 0)
        explanation = _strip_refs(q.get("explanation", ""))
        if q.get("_issue") is not None:
            confidence = min(confidence, 0.3)
            explanation = f"{explanation}\n\nChecker note: {q['_issue']}".strip()
        cur = conn.execute(
            """INSERT INTO questions (course_id, type, prompt, options_json, answer, explanation, concept,
                                      citations_json, confidence, flagged, skill, difficulty)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                course_id, q["type"], q["prompt"], json.dumps(options) if options else None, q["answer"],
                explanation, q.get("concept", ""), json.dumps(q["citations"]), confidence,
                int(confidence < LOW_CONFIDENCE),
                _skill(q),
                difficulty,
            ),
        )
        qid = cur.lastrowid
        if with_cards:
            schedule_new(conn, qid)
        ids.append(qid)
    conn.commit()
    return ids


# A missed question is never asked again word for word: answering it the second time would only show you remember
# that question. The retry tests the same concept from a new angle, in a different format where that fits.
_RETRY_FORMAT = {
    ("mcq", "knowledge"): "short",
    ("mcq", "application"): "application",
    ("short", "knowledge"): "mcq",
    ("short", "application"): "application",
    ("application", "knowledge"): "mcq",
    ("application", "application"): "mcq",
}


def needs_retry(conn: sqlite3.Connection, question_id: int) -> bool:
    """True when the question's latest answer was a miss and it is still in review (not yet swapped for a new one)."""
    row = conn.execute(
        """SELECT q.type, (SELECT score FROM attempts WHERE question_id = q.id ORDER BY id DESC LIMIT 1) AS last,
                  (SELECT count(*) FROM review_cards WHERE question_id = q.id) AS cards
           FROM questions q WHERE q.id = ?""", (question_id,)).fetchone()
    return bool(row and row["type"] != "flashcard" and row["cards"] and row["last"] is not None and row["last"] < 0.9)


def retry_question(conn: sqlite3.Connection, llm: LLM, question_id: int, learner_text: str = "") -> int | None:
    """Write one new question on the concept the student just missed, and hand it the missed question's place in
    spaced review (the review card moves over, so the concept keeps its schedule). The missed question stays in the
    history but is not asked again. Returns the new question's id, or None if no usable question came back."""
    q = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
    last = conn.execute("SELECT response FROM attempts WHERE question_id = ? ORDER BY id DESC LIMIT 1",
                        (question_id,)).fetchone()
    course_id, concept = q["course_id"], q["concept"] or ""
    skill = q["skill"] or _skill({"type": q["type"]})
    fmt = _RETRY_FORMAT.get((q["type"], skill), "short")

    # The pages the missed question came from, plus other pages on the same concept for a fresh angle.
    hits: list[Hit] = []
    for c in json.loads(q["citations_json"]):
        for r in conn.execute(
            """SELECT c.id, c.document_id, d.filename, c.page, c.text FROM chunks c
               JOIN documents d ON d.id = c.document_id WHERE c.document_id = ? AND c.page = ?""",
            (c["document_id"], c["page"]),
        ):
            hits.append(Hit(*r))
    if concept:
        known = {h.chunk_id for h in hits}
        hits += [h for h in search(conn, course_id, concept, k=4) if h.chunk_id not in known]
    hits = hits[:6]
    if not hits:
        return None

    same = [r[0] for r in conn.execute(
        "SELECT prompt FROM questions WHERE course_id = ? AND concept = ? ORDER BY id DESC LIMIT 20",
        (course_id, q["concept"]))]
    prompts, _ = _existing(conn, course_id)
    sources = format_sources(hits)
    missed = (f"({q['type']}) {q['prompt']}\n" +
              (f"Options: {json.loads(q['options_json'])}\n" if q["options_json"] else "") +
              f"Answer key: {q['answer']}\nStudent's answer: {(last['response'] if last else '')[:600] or '(blank)'}")
    user = (f"Write 1 question. It is a RETRY: the student just got the question under MISSED QUESTION wrong.\n"
            f"- Test the same concept, \"{concept or 'the same idea'}\", with skill \"{skill}\".\n"
            f"- Use type \"{fmt}\" unless that truly cannot test this concept; then use another type, never a copy.\n"
            f"- Use a NEW scenario, example, numbers, or case. Do not reuse its wording, setup, options, or answer: "
            f"someone who memorised the missed question's answer must gain nothing from it.\n"
            f"- If the student's answer shows a specific misconception, make the question probe that misconception "
            f"without giving the answer away.\n\n"
            f"{_profile_text(course_profile(conn, llm, course_id))}\n\n"
            + (f"{learner_text}\n\n" if learner_text else "") +
            f"MISSED QUESTION:\n{missed}\n\n"
            f"EXISTING QUESTIONS:\n" + "\n".join(f"- {p}" for p in dict.fromkeys(same + prompts)) +
            f"\n\nSOURCES:\n{sources}")
    data = llm.json(GEN_SYSTEM, user, temperature=0.8)
    ids = _store(conn, llm, course_id, data, hits, sources, same + prompts, 1, with_cards=False,
                 concept=q["concept"], difficulty=q["difficulty"])
    if not ids:
        return None
    conn.execute("UPDATE review_cards SET question_id = ? WHERE question_id = ?", (ids[0], question_id))
    conn.commit()
    return ids[0]


def _as_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        return " ".join(_as_text(x) for x in v)
    return str(v)


def _skill(q: dict) -> str:
    skill = str(q.get("skill", "")).lower()
    if skill in ("knowledge", "application"):
        return skill
    return "application" if q.get("type") == "application" else "knowledge"


def _strip_refs(text: str) -> str:
    text = re.sub(r"\s*\[S\d+(?:,\s*S\d+)*\]", "", text)
    text = re.sub(r"\b(?:according to |in |from )?(?:source )?S\d+\b,?\s*", "", text, flags=re.I).strip()
    return text[:1].upper() + text[1:]


class CheckFailed(ValueError):
    """The second answer-key check couldn't run, so items that must pass it aren't saved."""


CHECK_FAILED = "Couldn't check the answer keys just now (the AI may be busy), so nothing was saved. Try again in a minute."


def _verify(llm: LLM, candidates: list[dict], sources: str, strict: bool = False) -> None:
    """Second pass: an independent check of each answer key against the sources.
    A model's self-reported confidence is nearly always 1.0, so this is what actually flags bad keys.
    Practice (strict=False): if the check itself fails (quota, network), questions are kept unflagged rather than lost.
    Flashcards and mock exams (strict=True): a failed check raises CheckFailed, and a question the checker skipped
    counts as not passed, so no unchecked key is shown or used for marking."""
    if not candidates:
        return
    listing = "\n\n".join(
        f"[{i}] ({q['type']}) {q['prompt']}\n" + (f"Options: {q['options']}\n" if q.get("options") else "") +
        f"Answer key: {q['answer']}"
        for i, q in enumerate(candidates)
    )
    try:
        data = llm.json(VERIFY_SYSTEM, f"SOURCES:\n{sources}\n\nQUESTIONS:\n{listing}", temperature=0,
                        reasoning="medium")
    except Exception as e:
        if strict:
            raise CheckFailed(CHECK_FAILED) from e
        logging.getLogger("studyai.study").warning("answer-key check skipped: %s", e)
        return
    checked = set()
    for r in (data or {}).get("results", []) if isinstance(data, dict) else []:
        try:
            i = int(r.get("index"))
            q = candidates[i]
        except (TypeError, ValueError, IndexError, AttributeError):
            continue
        if r.get("meta") is True:
            q["_meta"] = True
        if r.get("ok") is False:
            q["_issue"] = r.get("issue") or "The checker could not confirm this answer from the sources."
        elif r.get("ok") is True:
            checked.add(i)
    if strict:
        for i, q in enumerate(candidates):
            if i not in checked:
                q.setdefault("_issue", "The checker gave no verdict on this answer.")


_SREF = re.compile(r"\bS(\d+)\b")


_FIG = re.compile(r"\[FIG\s*:?\s*((?:S?\d+\s*(?:[-–,]|and)?\s*)+)\]", re.I)
FIGURE_MARK = "[[figure:{document_id}:{pages}]]"  # the app shows these pages wherever this line sits
MAX_STEPS = 6


def _fig_ids(spec: str) -> list[int]:
    """"S3", "S3-S6", "S3, S4 and S5" -> [3, 4, 5, 6]"""
    ids: list[int] = []
    for part in re.split(r"\s*(?:,|and)\s*", spec.strip()):
        nums = [int(x) for x in re.findall(r"\d+", part)]
        if len(nums) == 2 and ("-" in part or "–" in part):
            ids += range(nums[0], nums[1] + 1) if nums[0] <= nums[1] else nums
        else:
            ids += nums
    return ids


def _place_figures(answer: str, hits: list[Hit], limit: int = 3) -> tuple[str, list[dict]]:
    """Turn the tutor's [FIG S#] / [FIG S3-S6] markers into figure lines the app renders inline.

    Slides that walk through one example (consecutive pages of the same lecture under the same heading, or
    markers the tutor put back to back) become one step-through viewer instead of separate pictures.
    Only PDF pages can be rendered (PowerPoint would need LibreOffice); duplicates and extras are dropped."""
    from .db import page_title

    def title(h: Hit) -> str:
        return page_title(h.text).lower()

    # Pass 1: each marker -> the PDF hits it names, as one group (same document only).
    groups: list[list[Hit]] = []
    marks: list[tuple[re.Match, int | None]] = []
    prev_group, prev_end = None, 0
    for m in _FIG.finditer(answer):
        named = [hits[n - 1] for n in _fig_ids(m.group(1)) if 1 <= n <= len(hits)]
        named = [h for h in named if h.filename.lower().endswith(".pdf")]
        named = sorted({(h.document_id, h.page): h for h in named if h.document_id == named[0].document_id}.values(),
                       key=lambda h: h.page) if named else []
        seen = {(h.document_id, h.page) for g in groups for h in g}
        named = [h for h in named if (h.document_id, h.page) not in seen]
        if not named:
            marks.append((m, None))
            continue
        # Merge into an earlier group when it continues it: next page(s) of the same lecture, and either the same
        # slide heading or nothing but whitespace between the two markers.
        target = None
        for gi, g in enumerate(groups):
            last = g[-1]
            if named[0].document_id == last.document_id and named[0].page == last.page + 1:
                adjacent = prev_group == gi and not answer[prev_end:m.start()].strip()
                if adjacent or title(named[0]) == title(last):
                    target = gi
                    break
        if target is not None:
            groups[target] += [h for h in named if h not in groups[target]]
            marks.append((m, None))
        else:
            groups.append(named)
            target = len(groups) - 1
            marks.append((m, target))
        prev_group, prev_end = target, m.end()

    shown = [g[:MAX_STEPS] for g in groups[:limit]]
    visuals = [{"document_id": h.document_id, "filename": h.filename, "page": h.page} for g in shown for h in g]

    # Pass 2: rewrite the text.
    out, pos = [], 0
    for m, gi in marks:
        out.append(answer[pos:m.start()])
        if gi is not None and gi < len(shown):
            g = shown[gi]
            out.append("\n\n" + FIGURE_MARK.format(document_id=g[0].document_id,
                                                   pages=",".join(str(h.page) for h in g)) + "\n\n")
        pos = m.end()
    out.append(answer[pos:])
    text = re.sub(r"[ \t]+\n", "\n", "".join(out))
    return re.sub(r"\n{3,}", "\n\n", text).strip(), visuals


def answer_question(llm: LLM, question: str, hits: list[Hit], attached_text: str = "",
                    images: list[str] | None = None, history: list[tuple[str, str]] | None = None,
                    learner_text: str = "") -> dict:
    """learner_text: this student's LEARNER PROFILE block (learner.answer_prompt), or "" for the default tutor."""
    if not hits and not attached_text and not images:
        return {"answer": "I couldn't find anything about that in this course's materials.", "citations": []}
    prompt = ""
    if history:
        prompt += "CONVERSATION SO FAR (for context; the student may refer back to it):\n" + "\n".join(
            f"Student: {q}\nTutor: {a[:1200]}" for q, a in history) + "\n\n"
    prompt += f"QUESTION: {question}"
    if attached_text:
        prompt += f"\n\nSTUDENT'S ATTACHED FILES (the question may refer to these):\n{attached_text}"
    if images:
        prompt += f"\n\n{len(images)} attached image(s) follow: photos, figures or pages the student is asking about."
    if learner_text:
        prompt += f"\n\n{learner_text}"
    prompt += f"\n\nSOURCES:\n{format_sources(hits) if hits else '(no matching course material found)'}"
    if images:
        data = llm.json_with_images(ANSWER_SYSTEM, prompt, images, temperature=0.3, reasoning="medium")
    else:
        data = llm.json(ANSWER_SYSTEM, prompt, reasoning="medium")
    # A problem comes as a hint plus steps, revealed one at a time in the app. They're processed as one text
    # (figures, citation numbers), then split again.
    parts = [_as_text(data.get("hint"))] + [_as_text(x) for x in data.get("steps") or [] if _as_text(x)] \
        if data.get("problem") and _as_text(data.get("hint")) else []
    if len(parts) < 2:
        parts = []
    raw = f"\n\n{STEP_BREAK}\n\n".join(parts) if parts else _as_text(data.get("answer"))
    answer, visuals = _place_figures(raw, hits)
    # Renumber [S#] in the text to match the order of the returned citation chips.
    used = [int(n) for n in _SREF.findall(answer)] + [
        int(str(x).upper().lstrip("S")) for x in data.get("sources") or [] if str(x).upper().lstrip("S").isdigit()]
    order: list[int] = []
    for n in used:
        if 1 <= n <= len(hits) and n not in order:
            order.append(n)
    citations = _cite([f"S{n}" for n in order], hits)
    keys = [(h["document_id"], h["page"]) for h in citations]
    renum = {}
    for n in order:
        h = hits[n - 1]
        renum[n] = keys.index((h.document_id, h.page)) + 1
    answer = _SREF.sub(lambda m: f"S{renum.get(int(m.group(1)), int(m.group(1)))}", answer)
    from .suggest import clean_followups

    suggestions = clean_followups(data.get("next"))
    steps: list[str] = []
    if parts:
        steps = [p.strip() for p in answer.split(STEP_BREAK) if p.strip()]
        answer = "\n\n".join(steps)
        # Ask before answering, as an option: the student shows their attempt and is tutored from it.
        suggestions = [{"text": "Here's what I tried…", "kind": "attempt"}] + [
            x for x in suggestions if x["kind"] == "quiz"][:1] + [x for x in suggestions if x["kind"] != "quiz"][:1]
    return {"answer": answer, "citations": citations, "visuals": visuals, "suggestions": suggestions, "steps": steps}


STEP_BREAK = "<<step>>"


def _norm(s: str) -> str:
    return " ".join(s.lower().split())


def grade(llm: LLM, q: sqlite3.Row, response: str, source_text: str, style: str = "") -> tuple[float, str]:
    if q["type"] == "mcq":
        ok = _norm(response) == _norm(q["answer"])
        return (1.0 if ok else 0.0), ("Correct." if ok else f"Not quite. The answer is: {q['answer']}")
    data = llm.json(
        GRADE_SYSTEM,
        f"QUESTION: {q['prompt']}\nANSWER KEY: {q['answer']}\nSOURCE EXCERPT:\n{source_text[:3000]}\n\n"
        + (f"{style}\n\n" if style else "") + f"STUDENT ANSWER: {response}",
        temperature=0,
        reasoning="low",
    )
    score = max(0.0, min(1.0, float(data.get("score", 0) or 0)))
    return score, data.get("feedback", "")


def rating_for(score: float) -> Rating:
    if score >= 0.9:
        return Rating.Good
    if score >= 0.5:
        return Rating.Hard
    return Rating.Again


def schedule_new(conn: sqlite3.Connection, question_id: int) -> None:
    """A new question is due for review straight away."""
    card = Card()
    conn.execute("INSERT INTO review_cards (question_id, card_json, due) VALUES (?, ?, ?)",
                 (question_id, json.dumps(card.to_dict()), card.due.isoformat()))


def schedule(conn: sqlite3.Connection, question_id: int, rating: Rating) -> str:
    row = conn.execute("SELECT card_json FROM review_cards WHERE question_id = ?", (question_id,)).fetchone()
    card = Card.from_dict(json.loads(row["card_json"])) if row else Card()
    card, _ = _scheduler.review_card(card, rating, datetime.now(timezone.utc))
    conn.execute(
        """INSERT INTO review_cards (question_id, card_json, due) VALUES (?, ?, ?)
           ON CONFLICT (question_id) DO UPDATE SET card_json = excluded.card_json, due = excluded.due""",
        (question_id, json.dumps(card.to_dict()), card.due.isoformat()),
    )
    return card.due.isoformat()


RECENCY_DECAY = 0.7  # each older attempt counts 70% as much as the next newer one


def concept_mastery(conn: sqlite3.Connection, course_id: int) -> list[dict]:
    now = datetime.now(timezone.utc).isoformat()
    concepts: dict[str, dict] = {}
    for r in conn.execute(
        """SELECT q.concept, count(rc.question_id) AS questions,
                  sum(CASE WHEN rc.due <= ? THEN 1 ELSE 0 END) AS due
           FROM questions q LEFT JOIN review_cards rc ON rc.question_id = q.id
           WHERE q.course_id = ? GROUP BY q.concept""",
        (now, course_id),
    ):
        if not r["questions"]:
            continue  # only unanswered mock-exam questions so far, or every one already swapped for a retry
        name = r["concept"] or "General"
        concepts[name] = {"concept": name, "questions": r["questions"], "due": r["due"] or 0, "attempts": 0,
                          "mastery": None, "last_practiced": None}
    scores: dict[str, list[float]] = {}
    for r in conn.execute(
        """SELECT q.concept, a.score, a.created_at FROM attempts a JOIN questions q ON q.id = a.question_id
           WHERE q.course_id = ? ORDER BY a.id DESC""",
        (course_id,),
    ):
        name = r["concept"] or "General"
        c = concepts.setdefault(name, {"concept": name, "questions": 0, "due": 0, "attempts": 0,
                                       "mastery": None, "last_practiced": None})
        c["attempts"] += 1
        c["last_practiced"] = c["last_practiced"] or r["created_at"]
        scores.setdefault(name, []).append(r["score"])
    for name, vals in scores.items():  # newest first
        weights = [RECENCY_DECAY**i for i in range(len(vals))]
        concepts[name]["mastery"] = round(sum(w * v for w, v in zip(weights, vals)) / sum(weights), 3)
    return sorted(concepts.values(), key=lambda c: (c["mastery"] is None, c["mastery"] or 0, -c["due"]))
