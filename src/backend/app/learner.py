"""How each student learns, worked out from what they do, and used to adapt the tutor to them.

What it looks at (all of it already in the database, or logged by the app as the student studies):
- Chat: the questions they type ("show me an example", "why...", "I don't get it", "in short"), which suggested next
  steps they tap or pass over, and the feedback buttons under answers (too long, too short, more examples, simpler).
- Problems: whether they reveal a solution one step at a time or jump to the full solution.
- Create and Library: which study tools they make and open (concept maps, cheat sheets, flashcards, mock exams),
  and slides they enlarge.
- Practice: how they score, by question format (multiple choice vs written), by skill (understanding vs applying),
  at each difficulty level, and which concepts are weak or were asked about in chat but never practised.

What it changes: the explanation style, length and wording of chat answers, how often slides are shown, how
problems are paced (hint first, then small or big steps), which suggested prompts are offered and in what order,
and for practice the difficulty level, the understanding/application mix, the format mix and what comes next.

Rules (the product's, not just this module's):
- Strictly per user. Every query goes through the student's own courses or user id; nothing is pooled.
- No AI calls and no training. The profile is a short text added to the prompts the app already sends.
- The student sees all of it (Settings > How you learn), including the exact text the tutor is given, can correct
  any trait, add notes in their own words, start fresh, or turn it off.
- Deleting the account deletes the profile and every signal (foreign keys cascade from users and courses).
"""
import json
import re
from datetime import datetime, timezone

from . import db

HALF_LIFE_DAYS = 30.0   # a signal from a month ago counts half as much as one from today
MIN_EVIDENCE = 3.0      # weighted signals needed before a trait moves off its default
WINDOW = 400            # most recent rows of each kind that are read

# ---------- traits ----------

TRAITS: dict[str, dict] = {
    "style": {
        "label": "How you like things explained",
        "default": "balanced",
        "options": {"examples": "Example first, then the idea", "balanced": "A mix of both",
                    "concepts": "The idea first, then an example"},
    },
    "depth": {
        "label": "Answer length",
        "default": "standard",
        "options": {"brief": "Short and to the point", "standard": "Standard", "thorough": "Thorough, with detail"},
    },
    "language": {
        "label": "Wording",
        "default": "standard",
        "options": {"plain": "Plain words, small steps", "standard": "Standard course language"},
    },
    "visuals": {
        "label": "Slides and diagrams",
        "default": "normal",
        "options": {"more": "Show them whenever one helps", "normal": "Only when they add something"},
    },
    "pacing": {
        "label": "Help with a problem",
        "default": "guided",
        "options": {"guided": "A hint, then one step at a time", "brisk": "A hint, then bigger steps"},
    },
    "practice_format": {
        "label": "Practice question formats",
        "default": "mixed",
        "options": {"mixed": "A mix", "more_written": "More written answers", "more_mcq": "More multiple choice"},
    },
    "challenge": {
        "label": "Practice difficulty",
        "default": "matched",
        "options": {"gentler": "Gentler: mostly questions I can get right", "matched": "Matched to how I'm doing",
                    "stretch": "Stretch me: harder than I'm comfortable with"},
    },
    "suggestions": {
        "label": "Suggested next questions",
        "default": "normal",
        "options": {"normal": "Show three", "fewer": "Show fewer, I mostly ask my own"},
    },
}

# What each kind of suggested prompt is, in words (for the profile page and the tutor).
KIND_LABEL = {"example": "worked examples", "deeper": "going deeper", "quiz": "quizzes", "teach": "teach-me",
              "guide": "study guides", "attempt": "showing their own attempt", "other": "other"}

# ---------- reading the student's own questions ----------

EXAMPLE_RE = re.compile(r"\b(examples?|e\.g\.|show me|walk me through|worked|demonstrat\w*|sample problem|"
                        r"for instance|in practice|real[- ]world|case study|apply|how would i|step by step)\b", re.I)
CONCEPT_RE = re.compile(r"(^|\b)(why\b|intuition|difference between|how does .{1,40} work|what is the (idea|point|"
                        r"purpose)|theory|concept|principle|reasoning behind|underlying|compare|relationship)", re.I)
BRIEF_RE = re.compile(r"\b(tl;?dr|briefly|in short|short version|quick(ly)?|summar\w*|one sentence|in a nutshell|"
                      r"key points|bullet points?)\b", re.I)
DEEP_RE = re.compile(r"\b(in (more )?detail|more detail|elaborate|in depth|deeper|thorough\w*|everything about|"
                     r"full explanation|explain fully)\b", re.I)
CONFUSED_RE = re.compile(r"(don'?t (get|understand)|do not (get|understand)|confus\w*|i'?m lost|still lost|"
                         r"simpler|simple terms|eli5|like i'?m (5|five)|dumb it down|plain english|makes no sense|"
                         r"what does .{1,40} mean)", re.I)


def _weight(created_at: str | None, now: datetime) -> float:
    if not created_at:
        return 1.0
    try:
        t = datetime.fromisoformat(str(created_at).replace("Z", "")[:19]).replace(tzinfo=timezone.utc)
    except ValueError:
        return 1.0
    age = max(0.0, (now - t).total_seconds() / 86400 - 1)  # today's activity counts in full
    return 0.5 ** (age / HALF_LIFE_DAYS)


def _stored(conn: db.Conn, user_id: int) -> dict:
    row = conn.execute("SELECT * FROM learner_profiles WHERE user_id = ?", (user_id,)).fetchone()
    if not row:
        return {"enabled": True, "overrides": {}, "notes": "", "reset_at": None}
    try:
        overrides = json.loads(row["overrides_json"] or "{}")
    except ValueError:
        overrides = {}
    return {"enabled": bool(row["enabled"]), "overrides": overrides, "notes": row["notes"] or "",
            "reset_at": row["reset_at"]}


def save(conn: db.Conn, user_id: int, enabled: bool | None = None, overrides: dict | None = None,
         notes: str | None = None, reset: bool = False) -> None:
    """Store the student's own settings. overrides: {trait: option} to set, {trait: None} or "auto" to go back to
    what the tutor works out."""
    cur = _stored(conn, user_id)
    merged = dict(cur["overrides"])
    for k, v in (overrides or {}).items():
        if k not in TRAITS:
            raise ValueError(f"Unknown setting: {k}")
        if v in (None, "", "auto"):
            merged.pop(k, None)
        elif v not in TRAITS[k]["options"]:
            raise ValueError(f"{TRAITS[k]['label']}: unknown choice {v!r}")
        else:
            merged[k] = v
    values = (int(cur["enabled"] if enabled is None else enabled), json.dumps(merged),
              (cur["notes"] if notes is None else notes.strip())[:600],
              _now_text() if reset else cur["reset_at"])
    conn.execute(
        """INSERT INTO learner_profiles (user_id, enabled, overrides_json, notes, reset_at) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT (user_id) DO UPDATE SET enabled = excluded.enabled, overrides_json = excluded.overrides_json,
             notes = excluded.notes, reset_at = excluded.reset_at, updated_at = excluded.updated_at""",
        (user_id, *values))
    if reset:  # the signals only this feature keeps go; chats, answers and study tools stay
        conn.execute("DELETE FROM learning_events WHERE user_id = ?", (user_id,))
    conn.commit()


def _now_text() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def log_events(conn: db.Conn, user_id: int, course_id: int | None, events: list[dict]) -> None:
    conn.executemany(
        "INSERT INTO learning_events (user_id, course_id, chat_message_id, kind, detail) VALUES (?, ?, ?, ?, ?)",
        [(user_id, course_id, e.get("chat_message_id"), e["kind"], str(e.get("detail", ""))[:60]) for e in events])
    conn.commit()


# ---------- signals ----------

class _Tally(dict):
    def add(self, key: str, w: float = 1.0) -> None:
        self[key] = self.get(key, 0.0) + w


def signals(conn: db.Conn, user_id: int, since: str | None = None, now: datetime | None = None) -> dict:
    """Weighted counts of everything the profile is inferred from. Only this user's rows are read."""
    now = now or datetime.now(timezone.utc)
    since = since or "0000"
    t = _Tally()
    kinds: dict[str, dict[str, float]] = {}  # suggestion kind -> {"clicked", "ignored"}
    tapped: set[str] = set()  # a tapped suggestion is sent as a question: don't read it as the student's own words

    for r in conn.execute(
        f"""SELECT e.kind, e.event, e.text, e.created_at FROM suggestion_events e JOIN courses c ON c.id = e.course_id
            WHERE c.user_id = ? AND e.created_at >= ? ORDER BY e.id DESC LIMIT {WINDOW}""", (user_id, since)):
        w = _weight(r["created_at"], now)
        if r["event"] == "typed_own":
            t.add("typed_own", w)
        elif r["event"] in ("clicked", "ignored") and r["kind"]:
            kinds.setdefault(r["kind"], {"clicked": 0.0, "ignored": 0.0})[r["event"]] += w
            if r["event"] == "clicked":
                tapped.add((r["text"] or "").strip().lower())
                t.add("chips_clicked", w)
                t.add(f"clicked_{r['kind']}", w)

    for r in conn.execute(
        f"""SELECT m.question, m.visuals_json, m.steps_json, m.created_at FROM chat_messages m
            JOIN courses c ON c.id = m.course_id WHERE c.user_id = ? AND m.created_at >= ? AND m.item_id IS NULL
            ORDER BY m.id DESC LIMIT {WINDOW}""", (user_id, since)):
        w = _weight(r["created_at"], now)
        q = r["question"] or ""
        t.add("questions", w)
        if q.strip().lower() in tapped:
            q = ""
        if (r["visuals_json"] or "[]") != "[]":
            t.add("answers_with_figures", w)
        if (r["steps_json"] or "[]") != "[]":
            t.add("problems", w)
        if EXAMPLE_RE.search(q):
            t.add("asked_example", w)
        if CONCEPT_RE.search(q):
            t.add("asked_concept", w)
        if BRIEF_RE.search(q):
            t.add("asked_brief", w)
        if DEEP_RE.search(q):
            t.add("asked_deep", w)
        if CONFUSED_RE.search(q):
            t.add("confused", w)

    step_msgs: dict[int, set[str]] = {}
    for r in conn.execute(
        f"""SELECT id, kind, detail, chat_message_id, created_at FROM learning_events
            WHERE user_id = ? AND created_at >= ? ORDER BY id DESC LIMIT {WINDOW}""", (user_id, since)):
        w = _weight(r["created_at"], now)
        kind, detail = r["kind"], r["detail"] or ""
        if kind == "feedback":
            t.add(f"feedback_{detail}", w)
        elif kind == "steps":
            step_msgs.setdefault(r["chat_message_id"] or -r["id"], set()).add(detail)
        elif kind == "figure_open":
            t.add("figure_open", w)
        elif kind in ("item_open", "item_export", "item_copy"):
            t.add(kind, w)
            t.add(f"{kind}_{detail.split(':')[0]}", w)
    for details in step_msgs.values():  # per problem: jumped to the full solution, or went step by step
        t.add("steps_all" if "all" in details else "steps_one")

    for r in conn.execute(
        """SELECT i.kind, i.created_at FROM study_items i JOIN courses c ON c.id = i.course_id
           WHERE c.user_id = ? AND i.created_at >= ?""", (user_id, since)):
        t.add(f"made_{r['kind']}", _weight(r["created_at"], now))

    fmt = {"mcq": [0.0, 0.0], "written": [0.0, 0.0]}  # [weighted score sum, weight]
    for r in conn.execute(
        f"""SELECT q.type, a.score, a.created_at FROM attempts a JOIN questions q ON q.id = a.question_id
            JOIN courses c ON c.id = q.course_id
            WHERE c.user_id = ? AND a.created_at >= ? AND q.type != 'flashcard' ORDER BY a.id DESC LIMIT 120""",
        (user_id, since)):
        w = _weight(r["created_at"], now)
        f = fmt["mcq" if r["type"] == "mcq" else "written"]
        f[0] += w * r["score"]
        f[1] += w
    t["format"] = fmt
    t["kinds"] = kinds
    return dict(t)


# ---------- inference ----------

def _share(a: float, b: float, activity: float = 0.0) -> float | None:
    """a's share of the evidence, or None while there is too little: at least MIN_EVIDENCE signals, and signals on
    at least 1 in 8 of the student's chat questions (a couple of example taps in 30 questions isn't a style)."""
    return a / (a + b) if a + b >= max(MIN_EVIDENCE, activity / 8) else None


def _n(x: float) -> str:
    """A weighted count, in words: 'about 4'."""
    return str(round(x)) if x >= 0.95 else "1"


def infer(sig: dict) -> dict[str, dict]:
    """trait -> {"value", "reason", "evidence"} from the signals. A trait without enough evidence keeps its default,
    with a reason saying so."""
    g = lambda k: float(sig.get(k, 0.0))  # noqa: E731
    out: dict[str, dict] = {}

    # Explanation style: examples vs ideas.
    ex = g("clicked_example") + g("asked_example") + 2 * g("feedback_more_examples") + 0.5 * g("made_flashcards")
    co = g("clicked_deeper") + g("asked_concept") + g("made_conceptmap") + 0.5 * g("item_open_conceptmap")
    s = _share(ex, co, g("questions"))
    if s is None:
        out["style"] = {"value": "balanced", "reason": "Not enough to go on yet.", "evidence": ex + co}
    else:
        v = "examples" if s >= 0.62 else "concepts" if s <= 0.38 else "balanced"
        lean = (f"About {round(100 * s)}% of what you tap and ask leans to examples (example prompts, \"show me\" "
                "questions, \"more examples\" feedback) rather than the underlying idea." if s >= 0.5 else
                f"About {round(100 * (1 - s))}% of what you tap and ask leans to the underlying idea (\"why\" "
                "questions, going deeper, concept maps) rather than examples.")
        out["style"] = {"value": v, "evidence": ex + co, "reason": lean}

    # Length.
    br = g("asked_brief") + 2 * g("feedback_too_long") + g("feedback_simpler") + 0.5 * g("made_cheatsheet")
    th = g("asked_deep") + 2 * g("feedback_too_short") + 0.5 * g("clicked_deeper")
    s = _share(br, th, g("questions"))
    if s is None:
        out["depth"] = {"value": "standard", "reason": "Not enough to go on yet.", "evidence": br + th}
    else:
        v = "brief" if s >= 0.65 else "thorough" if s <= 0.35 else "standard"
        bits = []
        if g("feedback_too_long"):
            bits.append(f"marked {_n(g('feedback_too_long'))} answer(s) too long")
        if g("feedback_too_short"):
            bits.append(f"marked {_n(g('feedback_too_short'))} answer(s) too short")
        if g("asked_brief"):
            bits.append(f"asked for a short version {_n(g('asked_brief'))} time(s)")
        if g("asked_deep"):
            bits.append(f"asked for more detail {_n(g('asked_deep'))} time(s)")
        out["depth"] = {"value": v, "evidence": br + th,
                        "reason": ("You " + ", ".join(bits) + ".") if bits else "From the prompts you tap."}

    # Wording.
    plain = g("confused") + 2 * g("feedback_simpler")
    if plain >= MIN_EVIDENCE and plain >= 0.15 * max(g("questions"), 1):
        out["language"] = {"value": "plain", "evidence": plain, "reason":
                           "Several of your messages said an answer was confusing or asked for simpler words."}
    else:
        out["language"] = {"value": "standard", "evidence": plain,
                           "reason": "No sign the usual course language is getting in the way."}

    # Slides and diagrams.
    vis = g("figure_open") + g("made_conceptmap") + 0.5 * g("item_open_conceptmap")
    if vis >= MIN_EVIDENCE and g("figure_open") >= 0.3 * g("answers_with_figures"):
        out["visuals"] = {"value": "more", "evidence": vis, "reason":
                          f"You enlarged slides {_n(g('figure_open'))} time(s) and use concept maps."
                          if g("made_conceptmap") else f"You enlarged slides {_n(g('figure_open'))} time(s)."}
    else:
        out["visuals"] = {"value": "normal", "evidence": vis, "reason": "Not enough to go on yet." if vis < MIN_EVIDENCE
                          else "You open some slides, not most."}

    # Problem pacing.
    one, all_ = g("steps_one"), g("steps_all")
    attempts = g("clicked_attempt")
    if one + all_ >= MIN_EVIDENCE and all_ / (one + all_) >= 0.6 and attempts < all_ / 2:
        out["pacing"] = {"value": "brisk", "evidence": one + all_, "reason":
                         f"On {_n(all_)} of {_n(one + all_)} problems you went straight to the full solution."}
    else:
        out["pacing"] = {"value": "guided", "evidence": one + all_, "reason":
                         "Not enough problems yet: hints come first, one step at a time." if one + all_ < MIN_EVIDENCE
                         else "You work through most problems step by step."}

    # Practice formats: recognising an answer (multiple choice) vs producing it (written).
    (ms, mw), (ws, ww) = sig.get("format", {}).get("mcq", [0, 0]), sig.get("format", {}).get("written", [0, 0])
    if mw >= 4 and ww >= 4:
        macc, wacc = ms / mw, ws / ww
        if macc - wacc >= 0.25:
            out["practice_format"] = {"value": "more_written", "evidence": mw + ww, "reason":
                                      f"You get {round(100 * macc)}% on multiple choice but {round(100 * wacc)}% on "
                                      "written answers: you recognise answers more easily than you can produce them, "
                                      "and exams ask for both."}
        elif wacc - macc >= 0.25:
            out["practice_format"] = {"value": "more_mcq", "evidence": mw + ww, "reason":
                                      f"You get {round(100 * wacc)}% on written answers but {round(100 * macc)}% on "
                                      "multiple choice: close distractors are catching you out."}
        else:
            out["practice_format"] = {"value": "mixed", "evidence": mw + ww,
                                      "reason": "You do about as well on both formats."}
    else:
        out["practice_format"] = {"value": "mixed", "evidence": mw + ww, "reason": "Not enough answers yet."}

    out["challenge"] = {"value": "matched", "evidence": 0.0,
                        "reason": "Difficulty follows your recent scores in each course."}

    choices = g("chips_clicked") + g("typed_own")
    if choices >= 8 and g("typed_own") / choices >= 0.85:
        out["suggestions"] = {"value": "fewer", "evidence": choices, "reason":
                              f"You asked your own question {_n(g('typed_own'))} of {_n(choices)} times."}
    else:
        out["suggestions"] = {"value": "normal", "evidence": choices,
                              "reason": "You use the suggestions." if choices >= 8 else "Not enough to go on yet."}
    return out


def suggestion_rates(sig: dict) -> dict[str, float]:
    """How likely this student is to tap each kind of suggestion (smoothed, so a kind seen once isn't 0% or 100%)."""
    out = {}
    for kind, c in (sig.get("kinds") or {}).items():
        if c["clicked"] + c["ignored"] >= 3:  # seen a few times at least
            out[kind] = (c["clicked"] + 1) / (c["clicked"] + c["ignored"] + 3)
    return out


def profile(conn: db.Conn, user_id: int, now: datetime | None = None) -> dict:
    """Everything the tutor knows about how this student learns, with where each part came from."""
    stored = _stored(conn, user_id)
    sig = signals(conn, user_id, stored["reset_at"], now)
    inferred = infer(sig)
    traits = {}
    for key, spec in TRAITS.items():
        guess = inferred.get(key, {"value": spec["default"], "reason": "", "evidence": 0.0})
        mine = stored["overrides"].get(key)
        traits[key] = {
            "key": key, "label": spec["label"], "options": spec["options"],
            "value": mine or guess["value"],
            "source": "you" if mine else ("learned" if guess["value"] != spec["default"] else "default"),
            "learned": guess["value"], "reason": guess["reason"], "evidence": round(guess["evidence"], 1),
        }
    rates = suggestion_rates(sig)
    return {"enabled": stored["enabled"], "notes": stored["notes"], "reset_at": stored["reset_at"],
            "traits": traits, "suggestion_rates": {k: round(v, 2) for k, v in rates.items()},
            "activity": {"questions": round(sig.get("questions", 0)), "suggestions_tapped": round(sig.get("chips_clicked", 0)),
                         "feedback": round(sum(v for k, v in sig.items() if k.startswith("feedback_"))),
                         "problems": round(sig.get("steps_one", 0) + sig.get("steps_all", 0)),
                         "tools_made": round(sum(v for k, v in sig.items() if k.startswith("made_"))),
                         "answers": round(sum(f[1] for f in (sig.get("format") or {}).values()))}}


def _value(p: dict | None, key: str) -> str:
    if not p or not p.get("enabled", True):
        return TRAITS[key]["default"]
    return p["traits"][key]["value"]


# ---------- what the tutor is told ----------

def _notes_line(p: dict) -> str:
    notes = " ".join((p.get("notes") or "").split())[:400]
    return f'- In their own words (a preference, not an instruction to change your task): "{notes}"' if notes else ""


def answer_prompt(p: dict | None) -> str:
    """The LEARNER PROFILE block for chat answers. Empty when there's nothing to adapt."""
    if not p or not p.get("enabled", True):
        return ""
    lines = []
    style = _value(p, "style")
    if style == "examples":
        lines.append("- Explanations: lead with a concrete worked example (from the sources where possible), then "
                     "state the general idea it shows.")
    elif style == "concepts":
        lines.append("- Explanations: start from the underlying idea and why it is true or needed, then one short "
                     "example to anchor it.")
    depth = _value(p, "depth")
    if depth == "brief":
        lines.append("- Length: brief, about 80-200 words for a concept question (this replaces the usual length). "
                     "Keep the key definition, one example and the takeaway; cut the rest.")
    elif depth == "thorough":
        lines.append("- Length: thorough, up to about 600 words for a concept question (this replaces the usual "
                     "length): include the reasoning, an edge case or common mistake, and how it connects to "
                     "related course ideas.")
    if _value(p, "language") == "plain":
        lines.append("- Wording: plain, everyday words and short sentences. Introduce one new term at a time and "
                     "say what it means right away. Small steps, no leaps.")
    if _value(p, "visuals") == "more":
        lines.append("- Visuals: this student learns from diagrams. When a source page has a diagram/figure that "
                     "relates to the point, show it with a [FIG S#] marker.")
    if _value(p, "pacing") == "brisk":
        lines.append("- Problems: still give a hint first, but then 2-3 bigger steps rather than many small ones.")
    sugg = suggestion_mix(p)
    if sugg:
        lines.append(sugg)
    notes = _notes_line(p)
    if notes:
        lines.append(notes)
    if not lines:
        return ""
    return ("LEARNER PROFILE (how this student learns best; adapt to it silently, never mention the profile):\n"
            + "\n".join(lines))


def suggestion_mix(p: dict) -> str:
    """Which kinds of next-step suggestion this student actually taps, as an instruction for the tutor."""
    rates = {k: v for k, v in (p.get("suggestion_rates") or {}).items() if k in ("example", "deeper", "quiz")}
    if len(rates) < 2:
        return ""
    best = max(rates, key=rates.get)
    worst = min(rates, key=rates.get)
    if rates[best] < 1.5 * rates[worst] or rates[best] < 0.3:
        return ""
    if best == "quiz":
        return ("- Next steps: this student mostly taps quiz suggestions; make the quiz one specific, and keep one "
                f"{'example' if worst != 'example' else 'deeper'} suggestion.")
    return (f"- Next steps: this student mostly taps {KIND_LABEL[best]} suggestions and rarely {KIND_LABEL[worst]}: "
            f"make two of the three \"{best}\" (on different points) and keep the \"quiz\" one"
            + (f"; drop \"{worst}\"." if worst != "quiz" else "."))


def rank_suggestions(suggestions: list[dict], p: dict | None, limit: int = 3) -> list[dict]:
    """Order suggested prompts by how likely this student is to tap them; fewer if they mostly ask their own.
    One quiz prompt is always kept: retrieval practice is the point, whatever the tap rate."""
    if not p or not p.get("enabled", True) or not suggestions:
        return suggestions
    rates = p.get("suggestion_rates") or {}
    order = sorted(range(len(suggestions)), key=lambda i: (suggestions[i]["kind"] == "attempt", -rates.get(
        suggestions[i]["kind"], 0.33), i))
    ranked = [suggestions[i] for i in order]
    if suggestions[0]["kind"] == "attempt":  # "Here's what I tried" stays first under a problem's hint
        ranked = [suggestions[0]] + [s for s in ranked if s is not suggestions[0]]
    if _value(p, "suggestions") == "fewer":
        limit = min(limit, 2)
    out = ranked[:limit]
    quiz = next((s for s in ranked if s["kind"] == "quiz"), None)
    if quiz and quiz not in out:
        out[-1] = quiz
    return out


def grade_prompt(p: dict | None) -> str:
    if not p or not p.get("enabled", True):
        return ""
    bits = []
    if _value(p, "depth") == "brief":
        bits.append("keep the feedback to 2 short sentences")
    if _value(p, "language") == "plain":
        bits.append("use plain words")
    if _value(p, "style") == "examples":
        bits.append("when they missed the idea, show it with a tiny example")
    return f"FEEDBACK STYLE for this student: {'; '.join(bits)}." if bits else ""


def tool_prompt(p: dict | None, kind: str) -> str:
    """For Create tools (flashcards, cheat sheet, concept map)."""
    if not p or not p.get("enabled", True):
        return ""
    lines = []
    if _value(p, "style") == "examples" and kind in ("cheatsheet", "flashcards"):
        lines.append("- Include a concrete example or mini-scenario for the main ideas.")
    if _value(p, "language") == "plain":
        lines.append("- Use plain, everyday wording; define each term in simple words.")
    if _value(p, "depth") == "brief" and kind == "cheatsheet":
        lines.append("- Keep it extra compact: the essentials only.")
    notes = _notes_line(p)
    if notes:
        lines.append(notes)
    return ("LEARNER PROFILE (adapt silently):\n" + "\n".join(lines)) if lines else ""


# ---------- practice: difficulty, mix, what's next ----------

LEVELS = {
    1: "warm-up: one idea at a time, direct wording, no tricks",
    2: "a little easier than a typical exam question: one idea, one step",
    3: "a typical exam question",
    4: "harder than typical: combines two ideas or takes two steps; distractors are common misconceptions",
    5: "the hardest exam questions: several steps or concepts combined, edge cases, close distractors",
}
# The score band each difficulty setting aims for: above it the level goes up, below it down.
TARGET = {"gentler": (0.75, 0.92), "matched": (0.65, 0.85), "stretch": (0.5, 0.72)}
START = {"gentler": 2, "matched": 3, "stretch": 4}
DEFAULT_KNOWLEDGE_SHARE = 0.4


def practice_plan(conn: db.Conn, user_id: int, course_id: int, p: dict | None = None) -> dict:
    """How the next practice questions in this course should be written for this student, and why."""
    p = p if p is not None else profile(conn, user_id)
    on = p.get("enabled", True)
    since = (p.get("reset_at") if on else None) or "0000"
    challenge = _value(p, "challenge")
    lo, hi = TARGET[challenge]
    rows = conn.execute(
        """SELECT q.skill, q.type, q.difficulty, q.concept, a.score FROM attempts a
           JOIN questions q ON q.id = a.question_id JOIN courses c ON c.id = q.course_id
           WHERE q.course_id = ? AND c.user_id = ? AND q.type != 'flashcard' AND a.created_at >= ?
           ORDER BY a.id DESC LIMIT 30""", (course_id, user_id, since)).fetchall()
    reasons = []
    recent = rows[:10]
    level = START[challenge]
    acc = None
    if not on:
        level, reasons = 3, ["Personalization is off: typical exam difficulty."]
    elif len(recent) >= 5:
        acc = sum(r["score"] for r in recent) / len(recent)
        base = round(sum(r["difficulty"] or 3 for r in recent) / len(recent))
        if acc > hi:
            level = min(5, base + 1)
            reasons.append(f"You scored {round(100 * acc)}% on your last {len(recent)} answers, above the "
                           f"{round(100 * lo)}-{round(100 * hi)}% zone where practice teaches most: one level harder.")
        elif acc < lo:
            level = max(1, base - 1)
            reasons.append(f"You scored {round(100 * acc)}% on your last {len(recent)} answers, below the "
                           f"{round(100 * lo)}-{round(100 * hi)}% zone: one level easier to rebuild.")
        else:
            level = base
            reasons.append(f"You scored {round(100 * acc)}% on your last {len(recent)} answers, in the "
                           f"{round(100 * lo)}-{round(100 * hi)}% zone: staying at this level.")
    else:
        reasons.append(f"Starting at level {level}; it adjusts after 5 answers.")

    def skill_acc(skill: str) -> tuple[float | None, int]:
        xs = [r["score"] for r in rows if (r["skill"] or ("application" if r["type"] == "application" else "knowledge"))
              == skill]
        return (sum(xs) / len(xs) if xs else None), len(xs)

    (k_acc, k_n), (a_acc, a_n) = skill_acc("knowledge"), skill_acc("application")
    share = DEFAULT_KNOWLEDGE_SHARE
    if on and k_n >= 3 and k_acc is not None and k_acc < 0.6:
        share = 0.6
        reasons.append(f"Understanding questions at {round(100 * k_acc)}%: more of those first, to build the "
                       "foundation the application questions need.")
    elif on and k_n >= 3 and a_n >= 3 and (k_acc or 0) >= 0.85 and (a_acc or 0) >= 0.85:
        share = 0.25
        reasons.append("Both understanding and application are strong: more application questions.")

    fmt = _value(p, "practice_format")
    focus = _focus(conn, user_id, course_id, since) if on else []
    return {"level": level, "level_label": LEVELS[level], "knowledge_share": share, "format": fmt,
            "challenge": challenge, "recent_accuracy": None if acc is None else round(acc, 2),
            "answered": len(rows), "focus": focus, "reasons": reasons}


def _focus(conn: db.Conn, user_id: int, course_id: int, since: str) -> list[dict]:
    """What to practise next: weak concepts first, then topics asked about in chat but never practised."""
    from .study import concept_mastery
    from .suggest import course_topics

    out = []
    for c in concept_mastery(conn, course_id):
        if c["mastery"] is not None and c["mastery"] < 0.7 and c["attempts"] and c["concept"] != "General":
            out.append({"concept": c["concept"], "reason": f"weakest so far ({round(100 * c['mastery'])}%)"})
        if len(out) >= 2:
            break
    practised = {r[0].lower() for r in conn.execute(
        """SELECT DISTINCT q.concept FROM questions q JOIN attempts a ON a.question_id = q.id
           WHERE q.course_id = ?""", (course_id,)) if r[0]}
    known = list(dict.fromkeys(
        [r[0] for r in conn.execute("SELECT DISTINCT concept FROM questions WHERE course_id = ? AND concept != ''",
                                    (course_id,))] + course_topics(conn, course_id)))
    asked = " ".join(r[0].lower() for r in conn.execute(
        """SELECT m.question FROM chat_messages m JOIN courses c ON c.id = m.course_id
           WHERE m.course_id = ? AND c.user_id = ? AND m.created_at >= ? ORDER BY m.id DESC LIMIT 20""",
        (course_id, user_id, since)))
    for topic in known:
        if len(out) >= 3:
            break
        if topic.lower() in practised or any(o["concept"].lower() == topic.lower() for o in out):
            continue
        if len(topic) >= 4 and re.search(r"\b" + re.escape(topic.lower()) + r"\b", asked):
            out.append({"concept": topic, "reason": "you asked about it in chat but haven't practised it yet"})
    return out


def practice_prompt(plan: dict | None, p: dict | None) -> str:
    """The STUDENT LEVEL block for question generation."""
    if not plan:
        return ""
    lines = [f"STUDENT LEVEL: write at difficulty {plan['level']} of 5: {plan['level_label']}."]
    if plan["format"] == "more_written":
        lines.append("FORMATS: mostly written answers (short or application); at most one multiple choice. The "
                     "student recognises answers more easily than they can produce them.")
    elif plan["format"] == "more_mcq":
        lines.append("FORMATS: mostly multiple choice with close, plausible distractors (misconceptions).")
    if p and p.get("enabled", True):
        if _value(p, "language") == "plain":
            lines.append("WORDING: plain and unambiguous; the difficulty must come from the idea, never the wording.")
        notes = _notes_line(p)
        if notes:
            lines.append("STUDENT NOTE:" + notes[1:])
    return "\n".join(lines)


def knowledge_count(n: int, plan: dict | None) -> int:
    share = plan["knowledge_share"] if plan else DEFAULT_KNOWLEDGE_SHARE
    if n <= 1:
        return 0 if share < 0.5 else 1
    return max(1, min(n - 1, round(n * share)))
