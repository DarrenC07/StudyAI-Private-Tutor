"""Exam preparation (app/plan.py): the diagnostic, exam date, Study now, readiness; and the provider-neutral AI layer."""
import io
from datetime import date, timedelta

from tests.test_api import _course_with_notes, _pdf, client  # noqa: F401  (client is a fixture)

TOPICS = ["Photosynthesis", "Respiration", "Mitosis", "Meiosis", "Genetics", "Evolution", "Ecology",
          "Enzymes", "Membranes", "Proteins", "Lipids", "Hormones"]


def _course_with_lectures(client) -> int:
    """12 pages, one topic each, over two lecture files."""
    cid = client.post("/api/courses", json={"name": "Bio 201"}).json()["id"]
    for name, topics in (("week1.pdf", TOPICS[:6]), ("week2.pdf", TOPICS[6:])):
        pages = [f"{t}\n" + "\n".join(f"{t} fact number {i}: the key idea of {t.lower()} explained here."
                                       for i in range(6)) for t in topics]
        r = client.post(f"/api/courses/{cid}/documents", files={"file": (name, io.BytesIO(_pdf(pages)),
                                                                         "application/pdf")})
        assert r.status_code == 201, r.text
    return cid


def _db():
    from app.config import get_settings
    from app.db import closing, connect

    return closing(connect(get_settings().db_target))


def test_diagnostic_spreads_over_the_course_and_finds_weak_topics(client):
    cid = _course_with_lectures(client)
    assert client.get(f"/api/courses/{cid}/diagnostic").json() is None
    r = client.post(f"/api/courses/{cid}/diagnostic")
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["total"] == 10 and d["answered"] == 0 and not d["finished"]
    qs = d["questions"]
    assert len({q["concept"] for q in qs}) == 10  # one topic each
    pages = {(c["filename"], c["page"]) for q in qs for c in q["citations"]}
    assert {f for f, _ in pages} == {"week1.pdf", "week2.pdf"}  # both lectures covered
    assert all("answer" not in q for q in qs)
    # Not in review until answered, so an abandoned diagnostic leaves nothing due.
    assert client.get(f"/api/courses/{cid}/review").json() == []

    # Starting again while unfinished continues the same one.
    assert client.post(f"/api/courses/{cid}/diagnostic").json()["id"] == d["id"]

    for i, q in enumerate(qs):  # first 4 right, the rest wrong
        answer = q["options"][[o.startswith("Fact") for o in q["options"]].index(True)] if i < 4 else "Wrong 1"
        client.post(f"/api/questions/{q['id']}/attempt", json={"response": answer})
        if i == 4:
            mid = client.get(f"/api/courses/{cid}/diagnostic").json()
            assert mid["answered"] == 5 and len(mid["questions"]) == 5 and not mid["finished"]
    done = client.get(f"/api/courses/{cid}/diagnostic").json()
    assert done["finished"] and done["score"] == 0.4 and done["questions"] == []
    assert len(done["weak"]) == 6 and len(done["strong"]) == 4
    assert all(w["filename"] and w["page"] for w in done["weak"])
    # Answered diagnostic questions now feed mastery and review.
    m = client.get(f"/api/courses/{cid}/mastery").json()
    assert sum(1 for c in m if c["mastery"] == 0) == 6
    assert len(client.get(f"/api/courses/{cid}/review", params={"drill": True}).json()) == 10
    # A finished diagnostic can be taken again.
    again = client.post(f"/api/courses/{cid}/diagnostic").json()
    assert again["id"] != d["id"] and again["answered"] == 0


def test_diagnostic_needs_materials(client):
    cid = client.post("/api/courses", json={"name": "Empty"}).json()["id"]
    assert client.post(f"/api/courses/{cid}/diagnostic").status_code == 400


def test_exam_date(client):
    cid = _course_with_notes(client)
    soon = (date.today() + timedelta(days=5)).isoformat()
    r = client.put(f"/api/courses/{cid}/exam-date", json={"exam_date": soon}).json()
    assert r["days_left"] in (4, 5, 6)  # the server counts in UTC
    assert client.get(f"/api/courses/{cid}").json()["exam_date"] == soon
    assert client.put(f"/api/courses/{cid}/exam-date", json={"exam_date": "next week"}).status_code == 422
    assert client.put(f"/api/courses/{cid}/exam-date", json={"exam_date": "2026-02-31"}).status_code == 400
    assert client.put(f"/api/courses/{cid}/exam-date", json={"exam_date": None}).json()["days_left"] is None


def test_session_pacing():
    from app import plan

    assert plan.session_size(None) == 10 and plan.session_size(30) == 10
    assert plan.session_size(14) == 15 and plan.session_size(3) == 20 and plan.session_size(-2) == 10
    assert plan.retest_after(3).days == 1 and plan.retest_after(None).days == 2
    groups = [[{"c": "a"}, {"c": "a"}, {"c": "a"}], [{"c": "b"}], [{"c": "c"}, {"c": "c"}]]
    assert [x["c"] for x in plan._interleave(groups)] == ["a", "b", "c", "a", "c", "a"]


def test_study_now_mixes_due_weak_and_delayed_retests(client):
    cid = _course_with_lectures(client)
    qs = client.post(f"/api/courses/{cid}/diagnostic").json()["questions"]
    for i, q in enumerate(qs):
        right = q["options"][[o.startswith("Fact") for o in q["options"]].index(True)]
        client.post(f"/api/questions/{q['id']}/attempt", json={"response": right if i % 2 else "Wrong 1"})

    # Right after: missed ones are due again and weak; nothing has rested long enough for a retest.
    s = client.post(f"/api/courses/{cid}/study-now").json()
    assert s["size"] == 10 and s["counts"]["retest"] == 0
    assert s["counts"]["due"] + s["counts"]["weak"] >= 5
    concepts = [q["concept"] for q in s["items"]]
    assert all(a != b for a, b in zip(concepts, concepts[1:]))  # interleaved
    assert all("answer" not in q and q["reason"] in ("due", "weak", "retest", "ahead") for q in s["items"])
    missed = {q["id"] for i, q in enumerate(qs) if i % 2 == 0}
    assert all(q["needs_variant"] for q in s["items"] if q["id"] in missed)  # swapped for a new question first

    # Three days later: concepts that rested get a fresh question (a delayed retest), written in one AI call.
    with _db() as db:
        db.execute("UPDATE attempts SET created_at = datetime(created_at, '-3 days')"
                   if not db.postgres else
                   "UPDATE attempts SET created_at = to_char(created_at::timestamp - interval '3 days', "
                   "'YYYY-MM-DD HH24:MI:SS')")
        db.commit()
    before = {q["id"] for q in qs}
    s = client.post(f"/api/courses/{cid}/study-now").json()
    retests = [q for q in s["items"] if q["reason"] == "retest"]
    assert 1 <= len(retests) <= 3 and all(q["id"] not in before for q in retests)
    assert {q["concept"] for q in retests} <= {q["concept"] for q in qs}  # same concepts, new questions

    # Exam in 3 days: a longer session.
    client.put(f"/api/courses/{cid}/exam-date", json={"exam_date": (date.today() + timedelta(days=3)).isoformat()})
    s = client.post(f"/api/courses/{cid}/study-now").json()
    assert s["days_left"] in (2, 3, 4) and s["size"] > 10


def test_study_now_without_ai_still_runs(client, monkeypatch):
    from app import plan
    from app.llm import LLMError

    cid = _course_with_lectures(client)
    qs = client.post(f"/api/courses/{cid}/diagnostic").json()["questions"]
    for q in qs:
        client.post(f"/api/questions/{q['id']}/attempt", json={"response": "Wrong 1"})
    with _db() as db:
        db.execute("UPDATE attempts SET created_at = '2020-01-01 00:00:00'")
        db.commit()

    def down(*a, **k):
        raise LLMError("busy")

    monkeypatch.setattr(plan, "fresh_questions", down)
    s = client.post(f"/api/courses/{cid}/study-now").json()
    assert s["size"] == 10 and s["counts"]["retest"] == 0


def test_readiness_trend(client):
    cid = _course_with_lectures(client)
    r = client.get(f"/api/courses/{cid}/readiness").json()
    assert r["readiness"] == 0 and r["concepts"] == 0 and r["diagnostic"] is None
    qs = client.post(f"/api/courses/{cid}/diagnostic").json()["questions"]
    for i, q in enumerate(qs[:5]):
        client.post(f"/api/questions/{q['id']}/attempt", json={"response": "Wrong 1"})
    with _db() as db:  # yesterday: 5 wrong answers
        db.execute("UPDATE attempts SET created_at = ?",
                   ((date.today() - timedelta(days=1)).isoformat() + " 12:00:00",))
        db.commit()
    for q in qs[5:]:  # today: 5 right
        right = q["options"][[o.startswith("Fact") for o in q["options"]].index(True)]
        client.post(f"/api/questions/{q['id']}/attempt", json={"response": right})
    r = client.get(f"/api/courses/{cid}/readiness").json()
    assert r["concepts"] == 10 and r["practised"] == 10 and r["mastered"] == 5 and r["readiness"] == 0.5
    assert [p["date"] for p in r["trend"]] == [(date.today() - timedelta(days=1)).isoformat(),
                                               date.today().isoformat()]
    assert r["trend"][0]["readiness"] == 0 and r["trend"][0]["concepts"] == 5
    assert r["diagnostic"]["finished"] and r["diagnostic"]["score"] == 0.5


def test_new_routes_are_owner_only(client):
    cid = _course_with_lectures(client)
    client.post(f"/api/courses/{cid}/diagnostic")
    client.post("/api/auth/logout")
    client.post("/api/auth/signup", json={"email": "other@example.com", "password": "another horse"})
    for method, path in (("get", "diagnostic"), ("post", "diagnostic"), ("post", "study-now"),
                         ("get", "readiness")):
        assert getattr(client, method)(f"/api/courses/{cid}/{path}").status_code == 404, path
    assert client.put(f"/api/courses/{cid}/exam-date", json={"exam_date": None}).status_code == 404


# ---------- provider-neutral AI layer ----------

class _Rejects(Exception):
    def __init__(self, status, field=""):
        super().__init__(f"{status} {field}")
        self.status_code = status


class _FakeCompletions:
    """Stands in for any OpenAI-compatible API. `rejects` = optional fields this model refuses with a 400."""
    def __init__(self, rejects=()):
        self.rejects, self.calls = set(rejects), []

    def create(self, **kw):
        self.calls.append(kw)
        bad = self.rejects & set(kw)
        if bad:
            raise _Rejects(400, bad.pop())
        msg = type("M", (), {"content": '```json\n{"ok": true}\n```'})
        return type("R", (), {"choices": [type("C", (), {"message": msg})]})


def _llm(monkeypatch, rejects=(), **env):
    from app.config import Settings
    from app.llm import LLM

    s = Settings(llm_provider=env.get("provider", "somehost"), llm_base_url=env.get("base_url", "http://x/v1"),
                 llm_model=env.get("model", "any-model"), llm_vision=env.get("vision", ""),
                 llm_reasoning=env.get("reasoning", ""))
    llm = LLM(s)
    fake = _FakeCompletions(rejects)
    llm._client = type("Client", (), {"chat": type("Chat", (), {"completions": fake})})
    return llm, fake


def test_any_openai_compatible_model_works_without_code_changes(monkeypatch):
    # A model that takes everything: thinking budget and JSON mode are sent.
    llm, fake = _llm(monkeypatch)
    assert llm.json("sys", "user", reasoning="low") == {"ok": True}
    assert fake.calls[-1]["reasoning_effort"] == "low" and fake.calls[-1]["response_format"]

    # A model that refuses both: asked again without them, and remembered (no failed call the next time).
    llm, fake = _llm(monkeypatch, rejects={"reasoning_effort", "response_format"})
    assert llm.json("sys", "user", reasoning="medium") == {"ok": True}
    assert len(fake.calls) == 3 and "reasoning_effort" not in fake.calls[-1] and "response_format" not in fake.calls[-1]
    llm.json("sys", "user", reasoning="medium")
    assert len(fake.calls) == 4

    # LLM_REASONING=off never sends the thinking budget.
    llm, fake = _llm(monkeypatch, reasoning="off")
    llm.json("sys", "user", reasoning="high")
    assert "reasoning_effort" not in fake.calls[-1]


def test_image_support_is_configuration(monkeypatch):
    from app.config import Settings
    from app.llm import LLM, LLMError

    assert LLM(Settings(llm_provider="gemini", llm_api_key="k")).supports_vision
    assert not LLM(Settings(llm_provider="groq", llm_api_key="k")).supports_vision
    assert LLM(Settings(llm_provider="groq", llm_api_key="k", llm_vision="true")).supports_vision
    assert not LLM(Settings(llm_provider="custom", llm_base_url="http://x/v1", llm_model="m")).supports_vision
    assert LLM(Settings(llm_provider="custom", llm_base_url="http://x/v1", llm_model="m",
                        llm_vision="true")).supports_vision
    import pytest

    with pytest.raises(LLMError):
        LLM(Settings(llm_provider="openai", llm_api_key="k"))  # no default model: LLM_MODEL must be set
