"""Simulated students: does the learner profile tell different learners apart, and does StudyAI adapt to each?

Each simulated student is a real account using the real API (chat, suggested prompts, answer feedback, step-by-step
problems, Create tools, Library, practice), with its own habits and its own ability. Afterwards the report shows,
per student: what the profile learned versus what was expected, the exact text the tutor is given, how the practice
difficulty moved, and that a student with no activity is left at the defaults (nothing leaks between accounts).

    python -m app.simulate                 # mock AI: no API key, no cost, about a minute
    python -m app.simulate --robustness    # also: noisy students, detection rate by amount of activity
    python -m app.simulate --live          # your configured AI (e.g. Gemini): also shows real answers side by side.
                                           # Uses roughly 150 AI calls; keep --rounds small on a free tier.
    python -m app.simulate --out report.md

It runs on a throwaway database in a temporary folder, never on your real data.
"""
import argparse
import io
import math
import os
import random
import re
import sys
import tempfile
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

NOTES = (
    "# Photosynthesis\n\nPhotosynthesis converts light energy into chemical energy. Chlorophyll in the chloroplast "
    "absorbs light, mostly red and blue wavelengths, and the light reactions split water and release oxygen.\n\n"
    "# Calvin cycle\n\nThe Calvin cycle uses ATP and NADPH from the light reactions to fix carbon dioxide into "
    "sugars. The enzyme RuBisCO catalyses the first step of carbon fixation in the stroma.\n\n"
    "# Limiting factors\n\nThe rate of photosynthesis is limited by light intensity, carbon dioxide concentration "
    "and temperature. Raising one factor only helps until another factor becomes limiting."
)
TOPICS = ["the Calvin cycle", "RuBisCO", "the light reactions", "chlorophyll", "limiting factors"]
SAME_QUESTION = "Explain the Calvin cycle"  # asked by everyone at the end, to compare the answers they get


@dataclass
class Persona:
    name: str
    about: str
    tap: float = 0.5                      # chance of tapping a suggestion rather than typing their own question
    kinds: dict = field(default_factory=lambda: {"example": 1, "deeper": 1, "quiz": 1})
    own: list = field(default_factory=lambda: ["What is {t}?"])
    problems: float = 0.15                # share of own questions that are a problem to solve
    reveal_all: float = 0.3               # on a problem, jumps straight to the full solution
    feedback: dict = field(default_factory=dict)  # per answer: {"too_long": 0.1, ...}
    figure: float = 0.1                   # enlarges a slide
    tools: dict = field(default_factory=dict)     # per round: {"conceptmap": 0.2}
    theta: float = 3.0                    # ability on the 1-5 difficulty scale
    bonus: dict = field(default_factory=dict)     # {"mcq": +1, "written": -1, "knowledge": -1, "application": 0}
    expect: dict = field(default_factory=dict)    # traits the profile should end up with
    expect_level: str = ""                # "up", "down" or "" (no expectation)
    active: bool = True


PERSONAS = [
    Persona("Maya", "learns from worked examples; recognises answers but struggles to write them",
            tap=0.7, kinds={"example": 0.75, "deeper": 0.05, "quiz": 0.2},
            own=["Can you show me an example of {t}?", "Walk me through {t} step by step with numbers",
                 "Give me a real-world example of {t}"],
            feedback={"more_examples": 0.15, "helpful": 0.2}, reveal_all=0.15, figure=0.1,
            tools={"flashcards": 0.25}, theta=3.4, bonus={"mcq": 1.2, "written": -1.2},
            expect={"style": "examples", "practice_format": "more_written", "pacing": "guided", "depth": "standard"}),
    Persona("Leo", "wants the underlying idea and detail; skips to full solutions; loves diagrams; strong",
            tap=0.6, kinds={"deeper": 0.7, "example": 0.1, "quiz": 0.2},
            own=["Why does {t} work the way it does?", "Explain {t} in more detail",
                 "What is the difference between {t} and the light reactions?", "Solve: predict what happens to {t}"],
            problems=0.3, reveal_all=0.85, feedback={"too_short": 0.2}, figure=0.6,
            tools={"conceptmap": 0.3}, theta=4.6, bonus={"mcq": 0.3, "written": 0.3},
            expect={"style": "concepts", "depth": "thorough", "pacing": "brisk", "visuals": "more"}, expect_level="up"),
    Persona("Sam", "finds it hard going; wants short, simple answers; asks own questions; weak on understanding",
            tap=0.08, kinds={"quiz": 0.6, "example": 0.4},
            own=["I don't understand {t}, can you explain it simpler?", "tl;dr of {t}?", "Briefly, what is {t}?",
                 "What does {t} mean in simple terms?", "Solve: is {t} affected by temperature?"],
            problems=0.2, reveal_all=0.1, feedback={"too_long": 0.3, "simpler": 0.2}, figure=0.05,
            tools={"cheatsheet": 0.25}, theta=1.6, bonus={"knowledge": -1.0, "application": 0.4},
            expect={"depth": "brief", "language": "plain", "suggestions": "fewer"}, expect_level="down"),
    Persona("Ana", "a new student who has not used the app yet (control: must get no adaptation)", active=False,
            expect={"style": "balanced", "depth": "standard", "language": "standard", "visuals": "normal",
                    "pacing": "guided", "practice_format": "mixed", "suggestions": "normal"}),
]


class Recorder:
    """Wraps the AI client: keeps the last prompt of each task (to show what each student's tutor is told) and, with
    the mock AI, numbers generated questions so practice can continue for many rounds."""

    def __init__(self, live: bool):
        self.live = live
        self.last: dict[str, str] = {}
        self.n = 0

    def install(self):
        from . import llm

        original_json, original_images = llm.LLM.json, llm.LLM.json_with_images
        rec = self

        def task(system: str) -> str:
            m = re.search(r"TASK: (\w+)", system)
            return m.group(1) if m else "other"

        def wrapped(self, system, user, *a, **kw):
            rec.last[task(system)] = user
            data = original_json(self, system, user, *a, **kw)
            if not rec.live and task(system) == "generate_questions" and isinstance(data, dict):
                rec.n += 1
                for q in data.get("questions", []):
                    q["prompt"] = f"{q['prompt']} [#{rec.n}]"
            return data

        def wrapped_images(self, system, user, *a, **kw):
            rec.last[task(system)] = user
            return original_images(self, system, user, *a, **kw)

        llm.LLM.json, llm.LLM.json_with_images = wrapped, wrapped_images


def _pick(rnd: random.Random, weights: dict) -> str:
    keys = list(weights)
    return rnd.choices(keys, [weights[k] for k in keys])[0]


class Student:
    def __init__(self, client, rec: Recorder, persona: Persona, seed: int, noise: float = 0.0, email: str = ""):
        self.c, self.rec, self.p = client, rec, persona
        self.rnd = random.Random(seed)
        self.noise = noise
        self.email = email or f"{persona.name.lower()}-{seed}@sim.example"
        self.levels: list[int] = []
        self.chips: list[dict] = []
        self.last_id: int | None = None
        self.answers: dict[str, str] = {}

    # --- setup ---
    def start(self) -> None:
        self.c.cookies.clear()
        r = self.c.post("/api/auth/signup", json={"email": self.email, "password": "simulated student"})
        assert r.status_code == 201, r.text
        self.cid = self.c.post("/api/courses", json={"name": "Biology 101"}).json()["id"]
        r = self.c.post(f"/api/courses/{self.cid}/documents",
                        files={"file": ("notes.md", io.BytesIO(NOTES.encode()), "text/markdown")})
        assert r.status_code == 201, r.text
        self.chips = self.c.get(f"/api/courses/{self.cid}/starters").json()
        self._log_shown("starter")

    def _noisy(self) -> bool:
        return self.rnd.random() < self.noise

    def _log(self, events: list[dict]) -> None:
        if events:
            r = self.c.post(f"/api/courses/{self.cid}/learning-events", json={"events": events})
            assert r.status_code == 204, r.text

    def _log_shown(self, source: str) -> None:
        if self.chips:
            self.c.post(f"/api/courses/{self.cid}/suggestion-events", json={"events": [
                {"event": "shown", "source": source, "kind": c["kind"], "text": c["text"],
                 "chat_message_id": self.last_id} for c in self.chips]})

    # --- one study session ---
    def round(self) -> None:
        p, rnd = self.p, self.rnd
        source = "followup" if self.last_id else "starter"
        chips = [c for c in self.chips if c["kind"] != "attempt"]
        if chips and rnd.random() < (0.5 if self._noisy() else p.tap):
            want = rnd.choice(["example", "deeper", "quiz"]) if self._noisy() else _pick(rnd, p.kinds)
            chosen = next((c for c in chips if c["kind"] == want), None) or rnd.choice(chips)
            self.c.post(f"/api/courses/{self.cid}/suggestion-events", json={"events": [
                {"event": "clicked" if c is chosen else "ignored", "source": source, "kind": c["kind"],
                 "text": c["text"], "chat_message_id": self.last_id} for c in self.chips]})
            if chosen["kind"] == "quiz":
                self.practice()
                return
            self.ask(chosen["text"])
        else:
            own = rnd.choice(PERSONAS[rnd.randrange(3)].own if self._noisy() else p.own)
            if "Solve" not in own and rnd.random() < p.problems:
                own = f"Solve: what limits {{t}} on a cold day?"
            q = own.format(t=rnd.choice(TOPICS))
            if self.chips:
                self.c.post(f"/api/courses/{self.cid}/suggestion-events", json={"events": [
                    {"event": "ignored", "source": source, "kind": c["kind"], "text": c["text"],
                     "chat_message_id": self.last_id} for c in self.chips] + [
                    {"event": "typed_own", "source": source, "text": q, "chat_message_id": self.last_id}]})
            self.ask(q)
        if rnd.random() < 0.5:
            self.practice()
        for kind, chance in p.tools.items():
            if rnd.random() < chance:
                self.make(kind)

    def ask(self, question: str) -> None:
        p, rnd = self.p, self.rnd
        m = self.c.post(f"/api/courses/{self.cid}/ask", json={"question": question}).json()
        self.last_id = m["id"]
        self.chips = m.get("suggestions") or []
        self._log_shown("followup")
        events = []
        if len(m.get("steps") or []) > 1:
            all_ = rnd.random() < (0.5 if self._noisy() else p.reveal_all)
            events += [{"kind": "steps", "detail": "all", "chat_message_id": m["id"]}] if all_ else [
                {"kind": "steps", "detail": "next", "chat_message_id": m["id"]} for _ in m["steps"][1:]]
        for detail, chance in p.feedback.items():
            if rnd.random() < chance:
                events.append({"kind": "feedback", "detail": detail, "chat_message_id": m["id"]})
                break
        if rnd.random() < p.figure:
            events.append({"kind": "figure_open", "chat_message_id": m["id"]})
        self._log(events)

    def make(self, kind: str) -> None:
        r = self.c.post(f"/api/courses/{self.cid}/tools", json={"kind": kind, "topic": self.rnd.choice(TOPICS)})
        if r.status_code != 200:
            return
        self.last_id = r.json()["id"]
        self.chips = r.json().get("suggestions") or []
        self._log([{"kind": "item_open", "detail": kind}, {"kind": "item_export", "detail": f"{kind}:pdf"}])

    def practice(self) -> None:
        from .config import get_settings
        from .db import closing, connect

        qs = self.c.post(f"/api/courses/{self.cid}/questions/generate", json={"count": 2}).json()
        if not isinstance(qs, list):
            return
        with closing(connect(get_settings().db_target)) as db:
            keys = {r["id"]: (r["answer"], r["difficulty"] or 3) for r in db.execute(
                f"SELECT id, answer, difficulty FROM questions WHERE course_id = ?", (self.cid,))}
        for q in qs:
            key, level = keys[q["id"]]
            fmt = "mcq" if q["type"] == "mcq" else "written"
            skill = q.get("skill") or "knowledge"
            logit = 1.4 * (self.p.theta + self.p.bonus.get(fmt, 0) + self.p.bonus.get(skill, 0) - level)
            right = self.rnd.random() < 1 / (1 + math.exp(-logit))
            if fmt == "mcq":
                response = key if right else next(o for o in q["options"] if o != key)
            else:
                response = f"{key} (correct)" if right else "I'm not sure (wrong)"
            self.c.post(f"/api/questions/{q['id']}/attempt", json={"response": response})
        self.levels.append(self.c.get(f"/api/courses/{self.cid}/practice-plan").json()["level"])

    def result(self) -> dict:
        prof = self.c.get("/api/learner-profile").json()
        plan = self.c.get(f"/api/courses/{self.cid}/practice-plan").json()
        return {"profile": prof, "plan": plan}


def _backdate(user_email: str, days: int) -> None:
    """Make everything this student has done so far look `days` older (to test that the profile follows change)."""
    from .config import get_settings
    from .db import closing, connect

    with closing(connect(get_settings().db_target)) as db:
        uid = db.execute("SELECT id FROM users WHERE email = ?", (user_email,)).fetchone()[0]
        shift = f"-{days} days"
        for table, where in [
            ("suggestion_events", "course_id IN (SELECT id FROM courses WHERE user_id = ?)"),
            ("chat_messages", "course_id IN (SELECT id FROM courses WHERE user_id = ?)"),
            ("study_items", "course_id IN (SELECT id FROM courses WHERE user_id = ?)"),
            ("learning_events", "user_id = ?"),
            ("attempts", "question_id IN (SELECT q.id FROM questions q JOIN courses c ON c.id = q.course_id "
                         "WHERE c.user_id = ?)"),
        ]:
            if db.postgres:
                db.execute(f"UPDATE {table} SET created_at = to_char(created_at::timestamp + interval '{shift}', "
                           f"'YYYY-MM-DD HH24:MI:SS') WHERE {where}", (uid,))
            else:
                db.execute(f"UPDATE {table} SET created_at = datetime(created_at, '{shift}') WHERE {where}", (uid,))
        db.commit()


def run_student(client, rec, persona: Persona, rounds: int, seed: int, noise: float = 0.0, email: str = "") -> dict:
    s = Student(client, rec, persona, seed, noise, email)
    s.start()
    if persona.active:
        for _ in range(rounds):
            s.round()
    out = s.result()
    out["levels"] = s.levels
    out["student"] = s
    return out


def score(persona: Persona, result: dict) -> tuple[int, int, list[str]]:
    """How many expected traits the profile got right."""
    traits = result["profile"]["traits"]
    ok, misses = 0, []
    for key, want in persona.expect.items():
        got = traits[key]["learned"]
        if got == want:
            ok += 1
        else:
            misses.append(f"{key}: expected {want}, got {got}")
    total = len(persona.expect)
    lv = result["levels"]
    if persona.expect_level and lv:
        total += 1
        tail = lv[-5:]  # where it settles, not one noisy step
        moved = sum(tail) / len(tail) - 3
        if (persona.expect_level == "up" and moved > 0) or (persona.expect_level == "down" and moved < 0):
            ok += 1
        else:
            misses.append(f"difficulty: expected {persona.expect_level}, settled around {sum(tail) / len(tail):.1f}")
    return ok, total, misses


def _block(text: str) -> str:
    return "```\n" + (text.strip() or "(nothing: the tutor gets no learner profile)") + "\n```"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rounds", type=int, default=30, help="study sessions per student (default 30)")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--live", action="store_true", help="use the AI provider configured in .env, not the mock")
    ap.add_argument("--robustness", action="store_true", help="also run noisy students at several activity levels")
    ap.add_argument("--out", help="write the report to this Markdown file")
    args = ap.parse_args(argv)

    tmp = tempfile.mkdtemp(prefix="studyai-sim-")
    os.environ["DATA_DIR"] = tmp
    os.environ["DATABASE_URL"] = ""  # always a throwaway SQLite database
    os.environ["ALLOWED_EMAILS"] = ""
    os.environ["SMTP_HOST"] = ""
    if not args.live:
        os.environ["LLM_PROVIDER"] = "mock"
    from fastapi.testclient import TestClient

    from .config import get_settings

    get_settings.cache_clear()
    rec = Recorder(args.live)
    rec.install()
    from .main import app

    out: list[str] = [
        "# Learner profile: simulated students", "",
        f"{'Live AI (' + get_settings().llm_provider + ')' if args.live else 'Mock AI'} · {args.rounds} study "
        f"sessions per student · seed {args.seed} · {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC", "",
        "Each student is a separate account using the real API with its own habits. The profile only ever sees that "
        "student's own activity.", ""]
    with TestClient(app) as client:
        limits_off(app)
        results = {}
        for i, persona in enumerate(PERSONAS):
            rec.last.clear()
            results[persona.name] = r = run_student(client, rec, persona, args.rounds, args.seed + i)
            r["chat_prompt"] = r["profile"]["prompt_preview"]["chat"]
            r["practice_prompt"] = r["profile"]["prompt_preview"]["practice"]
            s = r["student"]  # everyone asks the same question last, signed in as themselves
            m = client.post(f"/api/courses/{s.cid}/ask", json={"question": SAME_QUESTION}).json()
            r["same_answer"] = m.get("answer", "")
            r["same_chips"] = [c["text"] for c in m.get("suggestions") or []]

        # Isolation: the first student's profile is unchanged by everyone who came after.
        first = results[PERSONAS[0].name]["student"]
        client.cookies.clear()
        client.post("/api/auth/login", json={"email": first.email, "password": "simulated student"})
        again = client.get("/api/learner-profile").json()
        isolated = all(again["traits"][k]["learned"] == v["learned"]
                       for k, v in results[PERSONAS[0].name]["profile"]["traits"].items())

        out += ["## Did the profile learn what each student is like?", "",
                "| Student | Habits | Expected traits found | Practice difficulty (start → after each session) |",
                "|---|---|---|---|"]
        total_ok = total_n = 0
        for persona in PERSONAS:
            r = results[persona.name]
            ok, n, misses = score(persona, r)
            total_ok, total_n = total_ok + ok, total_n + n
            lv = " ".join(str(x) for x in r["levels"]) or "(no practice)"
            out.append(f"| {persona.name} | {persona.about} | {ok}/{n}" + (f" ({'; '.join(misses)})" if misses else "")
                       + f" | 3 → {lv} |")
        out += ["", f"**{total_ok} of {total_n} expectations met.** The control student with no activity got "
                f"{'no adaptation' if not results['Ana']['chat_prompt'] else 'SOME ADAPTATION (bug)'}; the first "
                f"student's profile was {'unchanged' if isolated else 'CHANGED (bug)'} by the other students' activity.",
                ""]

        out += ["## What each student's tutor is told", ""]
        for persona in PERSONAS:
            r = results[persona.name]
            prof = r["profile"]
            out += [f"### {persona.name}: {persona.about}", ""]
            out += ["| Trait | Learned | Why |", "|---|---|---|"]
            for t in prof["traits"].values():
                out.append(f"| {t['label']} | {t['options'][t['learned']]} | {t['reason']} |")
            rates = ", ".join(f"{k} {round(100 * v)}%" for k, v in sorted(prof["suggestion_rates"].items(),
                                                                         key=lambda kv: -kv[1]))
            plan = r["plan"]
            out += ["", f"Suggestion tap rates: {rates or '(none yet)'}. Suggestions after the same question: "
                    f"{'; '.join(r.get('same_chips') or []) or '(none)'}.", "",
                    f"Practice plan: level {plan['level']} ({plan['level_label']}), "
                    f"{round(100 * plan['knowledge_share'])}% understanding / "
                    f"{100 - round(100 * plan['knowledge_share'])}% application, formats: {plan['format']}."
                    + (f" Next focus: {', '.join(f['concept'] + ' (' + f['reason'] + ')' for f in plan['focus'])}."
                       if plan["focus"] else ""), "",
                    "Chat answers get:", "", _block(r["chat_prompt"]), "", "Practice questions get:", "",
                    _block(r["practice_prompt"]), ""]
            if args.live:
                out += [f"Answer to \"{SAME_QUESTION}\":", "", "> " + r["same_answer"][:1200].replace("\n", "\n> "), ""]

        # A student who changes: example-first for a while, then (90 days later) idea-first.
        kai = replace(PERSONAS[0], name="Kai")
        s = Student(client, rec, kai, args.seed + 99, email="kai@sim.example")
        s.start()
        for _ in range(args.rounds):
            s.round()
        before = client.get("/api/learner-profile").json()["traits"]["style"]["learned"]
        _backdate("kai@sim.example", 90)
        s.p = replace(PERSONAS[1], name="Kai")
        for _ in range(args.rounds):
            s.round()
        after = client.get("/api/learner-profile").json()["traits"]["style"]["learned"]
        out += ["## A student who changes", "",
                f"Kai studied like Maya ({args.rounds} sessions), then three months later like Leo "
                f"({args.rounds} sessions). Explanation style learned: **{before}** after the first period, "
                f"**{after}** after the second (expected examples, then concepts: older activity counts less, "
                f"half as much every {30} days).", ""]

        if args.robustness:
            out += robustness(client, rec, args.seed)

    report = "\n".join(out)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(report)
        print(f"Report written to {args.out}")
    else:
        print(report)
    return 0


def robustness(client, rec, seed: int, seeds: int = 3, noises=(0.0, 0.3), rounds=(5, 10, 20, 40)) -> list[str]:
    """Noisy students: with chance `noise` each choice is random instead of in character."""
    out = ["## How much activity does it take? (noisy students)", "",
           f"Share of expected traits found, over Maya, Leo and Sam × {seeds} seeds. With 30% noise, nearly a third "
           "of what the student does is random.", "",
           "| Sessions | " + " | ".join(f"noise {round(100 * n)}%" for n in noises) + " |",
           "|---|" + "---|" * len(noises)]
    k = 0
    for n_rounds in rounds:
        cells = []
        for noise in noises:
            ok = total = 0
            for persona in PERSONAS[:3]:
                for sd in range(seeds):
                    k += 1
                    r = run_student(client, rec, persona, n_rounds, seed * 1000 + k, noise,
                                    email=f"rob{k}@sim.example")
                    a, b, _ = score(persona, r)
                    ok, total = ok + a, total + b
            cells.append(f"{round(100 * ok / total)}%")
        out.append(f"| {n_rounds} | " + " | ".join(cells) + " |")
    out += ["", "Until there is enough evidence (about 3 weighted signals per trait) a trait stays at its default, so a "
            "new student gets the standard tutor rather than a guess.", ""]
    return out


def limits_off(app) -> None:
    """Simulated students sign up and sign in far faster than people do; the per-IP limits are for real traffic."""
    from . import auth

    app.dependency_overrides[auth.rate_limit] = lambda: None
    auth._over_limit = lambda *a, **kw: False


if __name__ == "__main__":
    sys.exit(main())
