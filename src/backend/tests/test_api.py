import io

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _fresh_limits():
    """Rate limits live in memory for the whole process: each test starts with none used."""
    from app import auth, mail

    auth.reset_limits()
    mail.outbox.clear()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("SMTP_HOST", "")
    monkeypatch.setenv("ALLOWED_EMAILS", "")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    _use_test_database(monkeypatch)
    from app.config import get_settings

    get_settings.cache_clear()
    from app.main import app

    with TestClient(app) as c:
        r = c.post("/api/auth/signup", json={"email": "student@example.com", "password": "correct horse"})
        assert r.status_code == 201, r.text
        yield c
    get_settings.cache_clear()


def _use_test_database(monkeypatch):
    """Tests run on SQLite by default. With TEST_DATABASE_URL set (an empty Postgres database you don't need),
    they run on Postgres instead; its tables are dropped first."""
    import os

    url = os.environ.get("TEST_DATABASE_URL", "")
    monkeypatch.setenv("DATABASE_URL", url)
    if url:
        import psycopg

        with psycopg.connect(url, autocommit=True) as c:
            c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")


NOTES = (
    "Photosynthesis converts light energy into chemical energy. Chlorophyll in the chloroplast absorbs light, "
    "mostly red and blue wavelengths, and the light reactions split water and release oxygen.\n\n"
    "The Calvin cycle uses ATP and NADPH from the light reactions to fix carbon dioxide into sugars. "
    "The enzyme RuBisCO catalyses the first step of carbon fixation in the stroma."
)


def _course_with_notes(client) -> int:
    cid = client.post("/api/courses", json={"name": "Bio 101"}).json()["id"]
    r = client.post(f"/api/courses/{cid}/documents",
                    files={"file": ("notes.md", io.BytesIO(NOTES.encode()), "text/markdown")})
    assert r.status_code == 201, r.text
    assert r.json()["page_count"] == 1
    return cid


def test_health(client):
    assert client.get("/api/health").json()["provider"] == "mock"


def test_upload_rejects_unknown_type(client):
    cid = client.post("/api/courses", json={"name": "X"}).json()["id"]
    r = client.post(f"/api/courses/{cid}/documents", files={"file": ("a.exe", io.BytesIO(b"x"), "x")})
    assert r.status_code == 415


def test_search_and_ask(client):
    cid = _course_with_notes(client)
    r = client.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"}).json()
    assert r["citations"] == [{"document_id": 1, "filename": "notes.md", "page": 1}]
    r = client.post(f"/api/courses/{cid}/ask", json={"question": "Tell me everything about quantum chromodynamics and gluon confinement please"}).json()
    assert r["citations"] == []
    chat = client.get(f"/api/courses/{cid}/chat").json()
    assert [m["question"] for m in chat] == ["What does RuBisCO do?", "Tell me everything about quantum chromodynamics and gluon confinement please"]
    client.delete(f"/api/courses/{cid}/chat")
    assert client.get(f"/api/courses/{cid}/chat").json() == []


def test_generate_practice_and_schedule(client):
    cid = _course_with_notes(client)
    qs = client.post(f"/api/courses/{cid}/questions/generate", json={"topic": "Calvin cycle", "count": 2}).json()
    assert len(qs) == 2 and all(q["citations"] for q in qs)
    assert "answer" not in qs[0]  # hidden until attempted
    assert qs[0]["flagged"] is False and qs[1]["flagged"] is True  # mock checker rejects the 2nd

    due = client.get(f"/api/courses/{cid}/review").json()
    assert {q["id"] for q in due} == {q["id"] for q in qs}

    mcq = next(q for q in qs if q["type"] == "mcq")
    r = client.post(f"/api/questions/{mcq['id']}/attempt", json={"response": "The statement in S1"}).json()
    assert r["correct"] is True and r["rating"] == "good" and r["answer"] == "The statement in S1"

    short = next(q for q in qs if q["type"] == "short")
    r = client.post(f"/api/questions/{short['id']}/attempt", json={"response": "something"}).json()
    assert r["score"] == 0.5 and r["rating"] == "hard"

    m = client.get(f"/api/courses/{cid}/mastery").json()
    assert m[0]["concept"] == "mock concept" and m[0]["attempts"] == 2
    assert abs(m[0]["mastery"] - (0.5 + 0.7 * 1.0) / 1.7) < 1e-3  # newest attempt weighs most

    drill = client.get(f"/api/courses/{cid}/review", params={"concept": "mock concept", "drill": True}).json()
    assert len(drill) == 2

    # generating again must not repeat existing questions
    again = client.post(f"/api/courses/{cid}/questions/generate", json={"topic": "Calvin cycle", "count": 2}).json()
    assert again == []

    answered = client.get(f"/api/courses/{cid}/questions").json()
    assert {q["id"] for q in answered} == {mcq["id"], short["id"]}  # only answered ones, no spoilers
    assert answered[0]["last_attempt"]["response"] == "something"  # most recently answered first
    assert len(client.get(f"/api/courses/{cid}/questions", params={"answered": False}).json()) == 2

    # the correctly answered MCQ is no longer due right away
    due_ids = {q["id"] for q in client.get(f"/api/courses/{cid}/review").json()}
    assert mcq["id"] not in due_ids


def test_missed_question_is_retested_with_a_new_question(client):
    cid = _course_with_notes(client)
    qs = client.post(f"/api/courses/{cid}/questions/generate", json={"topic": "Calvin cycle", "count": 2}).json()
    mcq = next(q for q in qs if q["type"] == "mcq")
    short = next(q for q in qs if q["type"] == "short")

    assert client.post(f"/api/questions/{mcq['id']}/retry").status_code == 409  # not missed yet
    r = client.post(f"/api/questions/{mcq['id']}/attempt", json={"response": "Neither"}).json()
    assert r["correct"] is False and r["rating"] == "again"

    # Still due: the review list says it must be swapped rather than asked again as is.
    due = {q["id"]: q for q in client.get(f"/api/courses/{cid}/review", params={"drill": True,
                                                                               "concept": "mock concept"}).json()}
    assert due[mcq["id"]]["needs_variant"] is True and due[short["id"]]["needs_variant"] is False

    new = client.post(f"/api/questions/{mcq['id']}/retry")
    assert new.status_code == 201, new.text
    new = new.json()
    assert new["id"] != mcq["id"] and new["retry_of"] == mcq["id"]
    assert new["prompt"] != mcq["prompt"] and new["type"] == "application"
    assert new["concept"] == "mock concept"  # forced onto the missed concept, whatever the model said
    assert "answer" not in new

    # The missed question left review; the new one took its place. A second retry is refused.
    ids = {q["id"] for q in client.get(f"/api/courses/{cid}/review", params={"drill": True}).json()}
    assert mcq["id"] not in ids and new["id"] in ids
    assert client.post(f"/api/questions/{mcq['id']}/retry").status_code == 409

    # Mastery is per concept: the miss and the retry's answer land on the same concept.
    client.post(f"/api/questions/{new['id']}/attempt", json={"response": "What S1 predicts."})
    m = {c["concept"]: c for c in client.get(f"/api/courses/{cid}/mastery").json()}
    assert m["mock concept"]["attempts"] == 2 and m["mock concept"]["questions"] == 2

    # The missed question stays in the answered history.
    assert mcq["id"] in {q["id"] for q in client.get(f"/api/courses/{cid}/questions").json()}


def test_sign_in_required_and_sessions(client):
    assert client.get("/api/auth/me").json()["email"] == "student@example.com"
    client.post("/api/auth/logout")
    assert client.get("/api/courses").status_code == 401
    assert client.get("/api/health").status_code == 200  # no sign-in needed
    r = client.post("/api/auth/login", json={"email": "Student@Example.com", "password": "wrong password"})
    assert r.status_code == 401
    r = client.post("/api/auth/login", json={"email": "Student@Example.com", "password": "correct horse"})
    assert r.status_code == 200 and client.get("/api/courses").status_code == 200
    # the same session token works as a Bearer token (apps without cookies)
    token = client.cookies.get("studyai_session")
    client.cookies.clear()
    assert client.get("/api/courses").status_code == 401
    assert client.get("/api/courses", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.post("/api/auth/signup", json={"email": "student@example.com", "password": "another one"}
                       ).status_code == 409
    assert client.post("/api/auth/signup", json={"email": "x@example.com", "password": "short"}).status_code == 422


def _snapshot(client, cid, item_id) -> dict:
    """Everything the owner can see in a course, to prove another user's attempts changed nothing."""
    return {p: client.get(p).json() for p in (
        f"/api/courses/{cid}", f"/api/courses/{cid}/documents", f"/api/courses/{cid}/chat",
        f"/api/courses/{cid}/study-items", f"/api/courses/{cid}/questions?answered=false",
        f"/api/courses/{cid}/suggestion-stats", f"/api/study-items/{item_id}")}


def test_courses_belong_only_to_their_creator(client):
    """A second user can't list, read, use, change or delete anything in the first user's course, through any
    route. The route list is read from the app itself, so a new route without a test fails here."""
    from app.main import app

    owner_cookies = dict(client.cookies)
    cid = _course_with_notes(client)
    pdf = client.post(f"/api/courses/{cid}/documents",
                      files={"file": ("lec.pdf", io.BytesIO(_pdf(["Calvin cycle slide"])), "application/pdf")}).json()
    qs = client.post(f"/api/courses/{cid}/questions/generate", json={"topic": "Calvin cycle", "count": 2}).json()
    client.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"})
    msg = client.get(f"/api/courses/{cid}/chat").json()[0]["id"]
    made = client.post(f"/api/courses/{cid}/tools", json={"kind": "cheatsheet", "topic": "Calvin cycle"})
    assert made.status_code == 200, made.text
    exam = made.json()["item"]["id"]  # submit is refused before its kind is even looked at
    doc, q = pdf["id"], qs[0]["id"]
    before = _snapshot(client, cid, exam)

    client.cookies.clear()
    assert client.post("/api/auth/signup", json={"email": "other@example.com", "password": "other pass"}
                       ).status_code == 201
    mine = client.post("/api/courses", json={"name": "Mine"}).json()["id"]
    assert [c["id"] for c in client.get("/api/courses").json()] == [mine]  # the list shows only my course

    attacks = {
        ("GET", "/api/courses/{course_id}"): ("GET", f"/api/courses/{cid}", None),
        ("PATCH", "/api/courses/{course_id}"): ("PATCH", f"/api/courses/{cid}", {"json": {"name": "hacked"}}),
        ("DELETE", "/api/courses/{course_id}"): ("DELETE", f"/api/courses/{cid}", None),
        ("POST", "/api/courses/{course_id}/documents"): ("POST", f"/api/courses/{cid}/documents",
                                                        {"files": {"file": ("x.md", io.BytesIO(b"x" * 50), "text/markdown")}}),
        ("GET", "/api/courses/{course_id}/documents"): ("GET", f"/api/courses/{cid}/documents", None),
        ("DELETE", "/api/documents/{document_id}"): ("DELETE", f"/api/documents/{doc}", None),
        ("GET", "/api/documents/{document_id}/pages/{page}"): ("GET", f"/api/documents/{doc}/pages/1", None),
        ("GET", "/api/documents/{document_id}/pages/{page}/image"): ("GET", f"/api/documents/{doc}/pages/1/image", None),
        ("POST", "/api/courses/{course_id}/ask"): ("POST", f"/api/courses/{cid}/ask", {"json": {"question": "RuBisCO?"}}),
        ("POST", "/api/courses/{course_id}/ask-files"): ("POST", f"/api/courses/{cid}/ask-files", {"data": {"question": "RuBisCO?"}}),
        ("POST", "/api/courses/{course_id}/tools"): ("POST", f"/api/courses/{cid}/tools", {"json": {"kind": "cheatsheet"}}),
        ("GET", "/api/courses/{course_id}/study-items"): ("GET", f"/api/courses/{cid}/study-items", None),
        ("GET", "/api/study-items/{item_id}"): ("GET", f"/api/study-items/{exam}", None),
        ("DELETE", "/api/study-items/{item_id}"): ("DELETE", f"/api/study-items/{exam}", None),
        ("POST", "/api/study-items/{item_id}/submit"): ("POST", f"/api/study-items/{exam}/submit", {"json": {"answers": {}}}),
        ("GET", "/api/courses/{course_id}/chat"): ("GET", f"/api/courses/{cid}/chat", None),
        ("DELETE", "/api/courses/{course_id}/chat"): ("DELETE", f"/api/courses/{cid}/chat", None),
        ("GET", "/api/courses/{course_id}/starters"): ("GET", f"/api/courses/{cid}/starters", None),
        ("POST", "/api/courses/{course_id}/suggestion-events"): (
            "POST", f"/api/courses/{cid}/suggestion-events", {"json": {"events": [{"event": "shown", "source": "starter"}]}}),
        ("GET", "/api/courses/{course_id}/suggestion-stats"): ("GET", f"/api/courses/{cid}/suggestion-stats", None),
        ("POST", "/api/courses/{course_id}/questions/generate"): (
            "POST", f"/api/courses/{cid}/questions/generate", {"json": {"count": 1}}),
        ("GET", "/api/courses/{course_id}/questions"): ("GET", f"/api/courses/{cid}/questions", None),
        ("GET", "/api/courses/{course_id}/review"): ("GET", f"/api/courses/{cid}/review", None),
        ("GET", "/api/courses/{course_id}/mastery"): ("GET", f"/api/courses/{cid}/mastery", None),
        ("POST", "/api/questions/{question_id}/attempt"): ("POST", f"/api/questions/{q}/attempt", {"json": {"response": "x"}}),
        ("POST", "/api/questions/{question_id}/retry"): ("POST", f"/api/questions/{q}/retry", None),
        ("POST", "/api/questions/{question_id}/flag"): ("POST", f"/api/questions/{q}/flag", None),
        ("POST", "/api/courses/{course_id}/learning-events"): (
            "POST", f"/api/courses/{cid}/learning-events", {"json": {"events": [{"kind": "figure_open"}]}}),
        ("GET", "/api/courses/{course_id}/practice-plan"): ("GET", f"/api/courses/{cid}/practice-plan", None),
        ("PUT", "/api/courses/{course_id}/exam-date"): (
            "PUT", f"/api/courses/{cid}/exam-date", {"json": {"exam_date": "2030-01-01"}}),
        ("GET", "/api/courses/{course_id}/diagnostic"): ("GET", f"/api/courses/{cid}/diagnostic", None),
        ("POST", "/api/courses/{course_id}/diagnostic"): ("POST", f"/api/courses/{cid}/diagnostic", None),
        ("POST", "/api/courses/{course_id}/study-now"): ("POST", f"/api/courses/{cid}/study-now", None),
        ("GET", "/api/courses/{course_id}/readiness"): ("GET", f"/api/courses/{cid}/readiness", None),
    }
    paths = [(getattr(r, "path", ""), getattr(r, "methods", ())) for r in app.routes]
    routes = {(m, p) for p, ms in paths if p.startswith("/api/") and "{" in p and not p.startswith("/api/auth/")
              for m in ms}
    assert routes == set(attacks), f"routes without an ownership test: {routes - set(attacks)}"
    for (method, path, kw) in attacks.values():
        r = client.request(method, path, **(kw or {}))
        assert r.status_code == 404, (method, path, r.status_code, r.text)

    # My own course can't be used to reach the other course's material or chat either.
    assert client.post(f"/api/courses/{mine}/questions/generate", json={"document_id": doc}).status_code == 400
    assert client.post(f"/api/courses/{mine}/suggestion-events", json={"events": [
        {"event": "clicked", "source": "followup", "chat_message_id": msg}]}).status_code == 404
    assert client.post(f"/api/courses/{mine}/learning-events", json={"events": [
        {"kind": "feedback", "detail": "too_long", "chat_message_id": msg}]}).status_code == 404

    # Signed out: nothing at all.
    client.cookies.clear()
    for (method, path, kw) in attacks.values():
        assert client.request(method, path, **(kw or {})).status_code == 401, path
    assert client.get("/api/courses").status_code == 401

    client.cookies.update(owner_cookies)
    assert _snapshot(client, cid, exam) == before  # the owner's course is exactly as it was


def _app_client(tmp_path, monkeypatch, **env):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for k, v in {"ALLOWED_EMAILS": "", "SMTP_HOST": "", **env}.items():
        monkeypatch.setenv(k, v)
    _use_test_database(monkeypatch)
    from app.config import get_settings

    get_settings.cache_clear()
    from app.main import app

    return app


def test_guest_courses_move_to_the_account_made_in_the_same_browser(tmp_path, monkeypatch):
    app = _app_client(tmp_path, monkeypatch)
    with TestClient(app) as a, TestClient(app) as b:
        assert a.get("/api/courses").status_code == 401  # nothing without a guest or an account
        g = a.post("/api/auth/guest").json()
        assert g["guest"] is True and g["email"] == ""
        assert a.post("/api/auth/guest").json()["id"] == g["id"]  # same browser, same guest
        cid = _course_with_notes(a)
        a.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"})

        # Another browser, signing up: gets nothing from browser A.
        b.post("/api/auth/guest")
        assert b.post("/api/auth/signup", json={"email": "b@example.com", "password": "12345678"}).status_code == 201
        assert b.get("/api/courses").json() == [] and b.get(f"/api/courses/{cid}").status_code == 404

        # Browser A signs up: its course comes along, with its chat; the guest is gone.
        r = a.post("/api/auth/signup", json={"email": "a@example.com", "password": "12345678"})
        assert r.status_code == 201 and r.json()["guest"] is False
        assert [c["id"] for c in a.get("/api/courses").json()] == [cid]
        assert len(a.get(f"/api/courses/{cid}/chat").json()) == 1

        # Signed out, A makes another course as a new guest, then signs IN to the existing account: it moves too.
        a.post("/api/auth/logout")
        a.post("/api/auth/guest")
        second = a.post("/api/courses", json={"name": "Made as guest"}).json()["id"]
        assert a.post("/api/auth/login", json={"email": "a@example.com", "password": "12345678"}).status_code == 200
        assert sorted(c["id"] for c in a.get("/api/courses").json()) == sorted([cid, second])

        # Switching from one real account to another moves nothing.
        assert a.post("/api/auth/login", json={"email": "b@example.com", "password": "12345678"}).status_code == 200
        assert a.get("/api/courses").json() == []
        a.post("/api/auth/login", json={"email": "a@example.com", "password": "12345678"})
        assert len(a.get("/api/courses").json()) == 2
        # a guest can't set a password, and guest emails can't be used to sign in
        a.post("/api/auth/logout")
        a.post("/api/auth/guest")
        assert a.post("/api/auth/password", json={"password": "12345678"}).status_code == 403


def test_no_guests_when_sign_up_is_restricted(tmp_path, monkeypatch):
    app = _app_client(tmp_path, monkeypatch, ALLOWED_EMAILS="me@example.com")
    with TestClient(app) as c:
        assert c.post("/api/auth/guest").status_code == 403


def test_courses_from_before_accounts_need_an_explicit_claim(tmp_path, monkeypatch):
    """Courses with no owner (made before accounts existed) are hidden from everyone, including the first
    person to sign up, until someone who can run commands on the server gives them to an account."""
    app = _app_client(tmp_path, monkeypatch)
    from app import claim, db
    from app.config import get_settings

    target = get_settings().db_target
    db.init_db(target)
    with db.closing(db.connect(target)) as conn:
        conn.execute("INSERT INTO courses (name) VALUES ('Old course')")
        conn.commit()
    with TestClient(app) as c:
        assert c.post("/api/auth/signup", json={"email": "first@example.com", "password": "12345678"}).status_code == 201
        assert c.get("/api/courses").json() == []
        c.cookies.clear()
        assert c.post("/api/auth/signup", json={"email": "me@example.com", "password": "12345678"}).status_code == 201
        assert c.get("/api/courses").json() == []
        with db.closing(db.connect(target)) as conn:
            assert claim.unowned_count(conn) == 1
            with pytest.raises(LookupError):
                claim.claim(conn, "nobody@example.com")
            assert claim.claim(conn, "Me@Example.com") == 1
        assert [x["name"] for x in c.get("/api/courses").json()] == ["Old course"]
        c.cookies.clear()
        c.post("/api/auth/login", json={"email": "first@example.com", "password": "12345678"})
        assert c.get("/api/courses").json() == []
    get_settings.cache_clear()


def test_oauth_sign_in_links_by_verified_email(client, monkeypatch):
    from app import auth
    from app.config import get_settings

    monkeypatch.setenv("GITHUB_CLIENT_ID", "id")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "secret")
    get_settings.cache_clear()
    assert client.get("/api/auth/providers").json() == {"password": True, "password_signup": True, "email": False,
                                                           "guests": True, "google": False, "github": True}
    r = client.get("/api/auth/github/start", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("https://github.com/login/oauth/authorize?")
    assert "redirect_uri=http%3A%2F%2Ftestserver%2Fapi%2Fauth%2Fgithub%2Fcallback" in r.headers["location"]
    state = client.cookies.get("studyai_oauth")

    profile = {"subject": "42", "email": "Student@example.com", "verified": True, "name": "S", "avatar_url": "a.png"}
    monkeypatch.setattr(auth, "_fetch_profile", lambda *a: profile)
    bad = client.get("/api/auth/github/callback", params={"code": "c", "state": "forged"}, follow_redirects=False)
    assert bad.headers["location"].startswith("/signin?error=")
    cid = client.post("/api/courses", json={"name": "Mine"}).json()["id"]
    client.cookies.clear()
    client.cookies.set("studyai_oauth", state, path="/api/auth")
    r = client.get("/api/auth/github/callback", params={"code": "c", "state": state}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/"
    me = client.get("/api/auth/me").json()
    assert me["email"] == "student@example.com" and me["avatar_url"] == "a.png"  # linked to the email account
    assert [c["id"] for c in client.get("/api/courses").json()] == [cid]

    # A guest in this browser signing in with GitHub brings its course along.
    client.cookies.clear()
    client.post("/api/auth/guest")
    guest_course = client.post("/api/courses", json={"name": "Guest course"}).json()["id"]
    client.cookies.set("studyai_oauth", state, path="/api/auth")
    client.get("/api/auth/github/callback", params={"code": "c", "state": state}, follow_redirects=False)
    assert sorted(c["id"] for c in client.get("/api/courses").json()) == sorted([cid, guest_course])

    profile = {"subject": "43", "email": "", "verified": False, "name": "", "avatar_url": ""}
    client.cookies.set("studyai_oauth", state, path="/api/auth")
    r = client.get("/api/auth/github/callback", params={"code": "c", "state": state}, follow_redirects=False)
    assert "verified" in r.headers["location"]
    get_settings.cache_clear()


def test_strip_refs_and_renumber():
    from app.retrieval import Hit
    from app.study import _strip_refs, answer_question

    assert _strip_refs("According to source S3, sorted keys degrade the tree.") == "Sorted keys degrade the tree."

    class FakeLLM:
        def json(self, *_, **__):
            return {"answer": "Heaps sift down [S3]. Tables rehash [S1].", "sources": ["S3", "S1"]}

    hits = [Hit(1, 1, "a.pdf", 1, "x"), Hit(2, 1, "a.pdf", 2, "y"), Hit(3, 2, "b.pdf", 7, "z")]
    r = answer_question(FakeLLM(), "q", hits)
    assert r["citations"][0] == {"document_id": 2, "filename": "b.pdf", "page": 7}
    assert r["answer"] == "Heaps sift down [S1]. Tables rehash [S2]."


def test_vision_merge_keeps_dropped_words():
    from app.vision import merge, needs_vision
    from app.ingest import Page

    garbled = "Static Hashing\n• uniformly distributes keys ℎ 𝑣𝑣𝑣𝑣 = 𝑣𝑣\n• overflow chains develop"
    assert needs_vision(Page(1, garbled)) and not needs_vision(Page(1, "plain slide text here"))
    complete = "Static Hashing\n• uniformly distributes keys $h(v) = a v$\n• overflow chains develop"
    assert merge(garbled, complete) == complete
    lossy = "• uniformly distributes keys $h(v) = a v$"
    m = merge(garbled, lossy)
    assert "overflow chains develop" in m and "$h(v) = a v$" in m and "𝑣" not in m


def test_parse_json_with_latex():
    from app.llm import parse_json

    raw = '{"text": "Cost is $\\lceil \\log_F N \\rceil$ and $a \\times b$, $\\frac{1}{2}$\\nnext line", "q": "say \\"hi\\""}'
    d = parse_json(raw)
    assert d["text"] == "Cost is $\\lceil \\log_F N \\rceil$ and $a \\times b$, $\\frac{1}{2}$\nnext line"
    assert d["q"] == 'say "hi"'
    assert parse_json('```json\n{"a": "\\\\sum"}\n```') == {"a": "\\sum"}


def _png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(buf, "PNG")
    return buf.getvalue()


def _docx() -> bytes:
    import docx

    d = docx.Document()
    d.add_paragraph("Exam question: what does RuBisCO catalyse in the Calvin cycle?")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_ask_with_files(client):
    cid = _course_with_notes(client)
    files = [
        ("files", ("q.docx", _docx(), "application/octet-stream")),
        ("files", ("photo.png", _png(), "image/png")),
        ("files", ("old.ppt", b"x", "application/vnd.ms-powerpoint")),
    ]
    r = client.post(f"/api/courses/{cid}/ask-files", data={"question": ""}, files=files)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["citations"]  # the docx text was used to search the course notes
    notes = " ".join(body["notes"])
    assert "old.ppt" in notes and "pptx" in notes
    assert "can't see images" in notes  # mock model has no vision


def test_ask_files_needs_something(client):
    cid = _course_with_notes(client)
    assert client.post(f"/api/courses/{cid}/ask-files", data={"question": ""}).status_code == 400
    r = client.post(f"/api/courses/{cid}/ask-files", data={"question": "hi"},
                    files=[("files", ("bad.exe", b"x", "x"))])
    assert r.status_code == 400


def test_attachment_parsing_formats():
    from app.attachments import parse

    p = parse([("a.png", _png()), ("b.docx", _docx()), ("n.md", b"# notes\nB+ trees")])
    assert len(p.images) == 1 and "RuBisCO" in p.text and "B+ trees" in p.text and not p.notes


def test_delete_course_removes_everything(client, tmp_path):
    cid = _course_with_notes(client)
    other = _course_with_notes(client)
    qs = client.post(f"/api/courses/{cid}/questions/generate", json={"topic": "Calvin cycle", "count": 2}).json()
    client.post(f"/api/questions/{qs[0]['id']}/attempt", json={"response": "x"})
    client.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"})
    assert (tmp_path / "uploads" / str(cid)).is_dir()

    assert client.delete(f"/api/courses/{cid}").status_code == 204
    assert client.get(f"/api/courses/{cid}").status_code == 404
    assert not (tmp_path / "uploads" / str(cid)).exists()
    from app.config import get_settings
    from app.db import closing, connect
    from app.retrieval import search

    with closing(connect(get_settings().db_target)) as db:
        for table in ("documents", "chunks", "questions", "chat_messages"):
            assert db.execute(f"SELECT count(*) FROM {table} WHERE course_id = ?", (cid,)).fetchone()[0] == 0, table
        assert db.execute("SELECT count(*) FROM attempts").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM review_cards").fetchone()[0] == 0
        assert len(search(db, other, "rubisco")) == 1 and not search(db, cid, "rubisco")  # other course kept
    assert client.get(f"/api/courses/{other}/documents").json()


def _pdf(pages: list[str]) -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for text in pages:
        for i, line in enumerate(text.split("\n")):
            c.drawString(72, 720 - 20 * i, line)
        c.showPage()
    c.save()
    return buf.getvalue()


def test_rename_course(client):
    cid = client.post("/api/courses", json={"name": "Old"}).json()["id"]
    r = client.patch(f"/api/courses/{cid}", json={"name": "  New name "})
    assert r.status_code == 200 and r.json()["name"] == "New name"
    assert client.get("/api/courses").json()[0]["name"] == "New name"
    assert client.patch("/api/courses/999", json={"name": "x"}).status_code == 404


def test_visuals_and_page_image(client):
    cid = client.post("/api/courses", json={"name": "DB"}).json()["id"]
    pdf = _pdf(["RAID level 5 stripes data with distributed parity blocks", "B+ tree index nodes"])
    doc = client.post(f"/api/courses/{cid}/documents", files={"file": ("lec.pdf", io.BytesIO(pdf), "application/pdf")})
    assert doc.status_code == 201, doc.text
    did = doc.json()["id"]
    r = client.post(f"/api/courses/{cid}/ask", json={"question": "What is RAID parity?"}).json()
    assert r["visuals"] == [{"document_id": did, "filename": "lec.pdf", "page": 1}]
    assert f"\n\n[[figure:{did}:1]]\n\n" in r["answer"]
    assert client.get(f"/api/courses/{cid}/chat").json()[-1]["visuals"] == r["visuals"]
    img = client.get(f"/api/documents/{did}/pages/1/image")
    assert img.status_code == 200 and img.content[:4] == b"\x89PNG"
    assert client.get(f"/api/documents/{did}/pages/9/image").status_code == 404


def test_broad_request_spans_documents(client):
    cid = client.post("/api/courses", json={"name": "DB"}).json()["id"]
    for name, text in [("a.md", "Storage uses RAID arrays and disks."), ("b.md", "Indexes use B+ trees."),
                       ("c.md", "Transactions need locking.")]:
        client.post(f"/api/courses/{cid}/documents", files={"file": (name, io.BytesIO(text.encode()), "text/markdown")})
    from app.retrieval import is_broad, search_broad
    from app.db import connect
    from app.config import get_settings

    assert is_broad("Create me a study guide on the course topics")
    assert not is_broad("What is RAID?")
    conn = connect(get_settings().db_target)
    hits = search_broad(conn, cid, "Create me a study guide on the course topics")
    assert {h.filename for h in hits} == {"a.md", "b.md", "c.md"}
    conn.close()


def test_place_figures_and_figure_detection(tmp_path):
    from app.figures import page_has_figure
    from app.retrieval import Hit
    from app.study import _place_figures

    hits = [Hit(1, 7, "a.pdf", 3, "x"), Hit(2, 8, "b.md", 1, "y")]
    text, vis = _place_figures("Intro [S1].\n[FIG S1]\nMore.\n[FIG S2]\n[FIG S1]\n[FIG S9]", hits)
    assert text == "Intro [S1].\n\n[[figure:7:3]]\n\nMore."
    # one example over several slides -> one step-through: by range, back-to-back markers, or same heading
    steps = [Hit(i, 5, "w3.pdf", p, t) for i, (p, t) in enumerate(
        [(25, "Insertion in B+ Trees\nbefore"), (26, "Insertion in B+ Trees\nafter"), (27, "Redistribution"),
         (40, "Hashing")], 1)]
    assert _place_figures("A\n[FIG S1-S3]\nB", steps)[0] == "A\n\n[[figure:5:25,26,27]]\n\nB"
    assert _place_figures("A\n[FIG S1]\n[FIG S2]\n[FIG S3]\nB", steps)[0] == "A\n\n[[figure:5:25,26,27]]\n\nB"
    text, vis2 = _place_figures("A\n[FIG S1]\nText between.\n[FIG S2]\nC\n[FIG S3]\nD [FIG S4]", steps)
    assert text == "A\n\n[[figure:5:25,26]]\n\nText between.\n\nC\n\n[[figure:5:27]]\n\nD\n\n[[figure:5:40]]"
    assert [v["page"] for v in vis2] == [25, 26, 27, 40]
    assert vis == [{"document_id": 7, "filename": "a.pdf", "page": 3}]

    from reportlab.pdfgen import canvas
    pdf = tmp_path / "f.pdf"
    c = canvas.Canvas(str(pdf))
    c.drawString(72, 720, "Only text here")
    c.showPage()
    for i in range(30):
        c.rect(72 + i * 10, 300, 8, 40)
    c.showPage()
    c.save()
    assert not page_has_figure(pdf, 1)
    assert page_has_figure(pdf, 2)


def test_search_titles_plurals_and_continuation_slides(client):
    cid = client.post("/api/courses", json={"name": "DB"}).json()["id"]
    from app.retrieval import _fts_query, search
    from app.db import connect
    from app.config import get_settings

    assert '"leaves"' in _fts_query("leaf") and '"index"' in _fts_query("indices")
    pdf = _pdf(["Insertion Algorithm in B+ Trees", "Insertion Algorithm in B+ Trees", "Something else entirely"])
    # a long page that mentions the words in passing should rank below the slide titled with them
    noise = ("tree " * 3 + "insertion cost formulas for heap files and sorted files. " * 30)
    client.post(f"/api/courses/{cid}/documents", files={"file": ("lec.pdf", io.BytesIO(pdf), "application/pdf")})
    client.post(f"/api/courses/{cid}/documents", files={"file": ("n.md", io.BytesIO(noise.encode()), "text/markdown")})
    conn = connect(get_settings().db_target)
    hits = search(conn, cid, "insertion tree", k=1)
    conn.close()
    assert [(h.filename, h.page) for h in hits] == [("lec.pdf", 1), ("lec.pdf", 2)]


def test_suggestions_starters_followups_and_events(client):
    from app.suggest import clean_followups, lecture_name

    assert lecture_name("week3-sorting-part1 - Copy.pdf") == (3, "Sorting Part 1")
    assert lecture_name("query-evaluation-part1.pdf") == (None, "Query Evaluation Part 1")
    assert clean_followups(["Tell me more about it", {"text": "Quiz me on B+ trees", "kind": "quiz"}, 5, "x"]) == [
        {"text": "Tell me more about it", "kind": "other"},
        {"text": "Quiz me on B+ trees", "kind": "quiz", "topic": "B+ trees"}]

    cid = client.post("/api/courses", json={"name": "DB"}).json()["id"]
    assert client.get(f"/api/courses/{cid}/starters").json() == []
    pages = ["Hash Join\nbuild and probe", "Hash Join\npartition phase", "Sort-Merge Join\nsort both",
             "Sort-Merge Join\nmerge", "Summary\nall", "Summary\nmore"]
    for week, chunk in ((6, pages[:3]), (7, pages[3:])):
        client.post(f"/api/courses/{cid}/documents",
                    files={"file": (f"week{week}-joins.pdf", io.BytesIO(_pdf(chunk)), "application/pdf")})
    starters = client.get(f"/api/courses/{cid}/starters").json()
    texts = " | ".join(s["text"] for s in starters)
    assert starters[0] == {"text": "Create a study guide for weeks 6–7", "kind": "guide"}
    assert "Hash Join" in texts and "Sort-Merge Join" in texts and "Summary" not in texts

    m = client.post(f"/api/courses/{cid}/ask", json={"question": "How does a hash join work?"}).json()
    assert [s["kind"] for s in m["suggestions"]] == ["deeper", "example", "quiz"]
    assert client.get(f"/api/courses/{cid}/chat").json()[-1]["suggestions"] == m["suggestions"]

    ev = [{"event": "shown", "source": "followup", "kind": k, "text": "t", "chat_message_id": m["id"]}
          for k in ("deeper", "quiz")]
    ev += [{"event": "clicked", "source": "followup", "kind": "deeper", "text": "t", "chat_message_id": m["id"]},
           {"event": "ignored", "source": "followup", "kind": "quiz", "text": "t", "chat_message_id": m["id"]},
           {"event": "typed_own", "source": "starter", "text": "my own question"}]
    assert client.post(f"/api/courses/{cid}/suggestion-events", json={"events": ev}).status_code == 204
    stats = client.get(f"/api/courses/{cid}/suggestion-stats").json()
    assert stats == {"deeper": {"shown": 1, "clicked": 1}, "quiz": {"shown": 1, "ignored": 1}, "own": {"typed_own": 1}}
    bad = client.post(f"/api/courses/{cid}/suggestion-events", json={"events": [{"event": "x", "source": "starter"}]})
    assert bad.status_code == 422


def test_parallel_page_renders_are_correct(client):
    from concurrent.futures import ThreadPoolExecutor
    from PIL import Image

    cid = client.post("/api/courses", json={"name": "P"}).json()["id"]
    did = client.post(f"/api/courses/{cid}/documents", files={"file": (
        "s.pdf", io.BytesIO(_pdf([f"Slide {i} " + "x" * 40 for i in range(1, 9)])), "application/pdf")}).json()["id"]

    def get(page):
        r = client.get(f"/api/documents/{did}/pages/{page}/image")
        return Image.open(io.BytesIO(r.content)).convert("L").getextrema()[0]  # darkest pixel: text = not blank

    with ThreadPoolExecutor(8) as pool:
        assert all(v < 128 for v in pool.map(get, list(range(1, 9)) * 2))


def test_practice_skips_course_paperwork_and_mixes_skills(client):
    from app.quality import is_admin_page, is_meta_question

    assert is_admin_page("Summary\n• Readings:\n• Disk space management: Sec 9.3\n• Buffer management: Sec 9.4")
    assert is_admin_page("Overview\n1. Storage\n2. Indexing")
    assert is_admin_page("Week 3 notes\nSee Ch. 9.1\nSee Ch. 9.2\nRAID")
    assert not is_admin_page("Disk Arrays and RAID\n• RAID improves performance and reliability")
    assert is_meta_question("List three specific textbook sections covered under the summary of disk space management.")
    assert is_meta_question("Which lecture introduced B+ trees?")
    assert is_meta_question("What does Section 9.4 discuss?")
    assert not is_meta_question("A nurse finds a patient with a heart rate of 130 and a temperature of 39.2 C. "
                                "Which action comes first?")
    assert not is_meta_question("Explain why a B+ tree keeps nodes at least half full.")

    cid = _course_with_notes(client)
    qs = client.post(f"/api/courses/{cid}/questions/generate", json={"count": 3}).json()
    assert [q["prompt"] for q in qs if "textbook" in q["prompt"]] == []
    assert {q["skill"] for q in qs} == {"knowledge", "application"}
    from app.db import connect
    from app.config import get_settings

    conn = connect(get_settings().db_target)
    assert "Biology" in conn.execute("SELECT profile_json FROM courses WHERE id = ?", (cid,)).fetchone()[0]
    conn.close()


def test_generation_tolerates_list_fields(tmp_path):
    from app.db import connect, init_db
    from app.retrieval import Hit
    from app.study import generate_questions

    class FakeLLM:
        def json(self, system, *_, **__):
            if "TASK: generate_questions" in system:
                return {"questions": [{"type": "short", "skill": "knowledge", "prompt": ["Why does X happen?"],
                                       "answer": "Because Y.", "explanation": ["First reason.", "Second."],
                                       "concept": "X", "sources": ["S1"], "confidence": 0.9}]}
            if "TASK: verify" in system:
                return {"results": [{"index": 0, "ok": True, "meta": False, "issue": ""}]}
            return {}

    init_db(tmp_path / "t.db")
    conn = connect(tmp_path / "t.db")
    conn.execute("INSERT INTO courses (name) VALUES ('C')")
    ids = generate_questions(conn, FakeLLM(), 1, [Hit(1, 1, "a.md", 1, "X happens because of Y.")], 1)
    row = conn.execute("SELECT prompt, explanation, skill FROM questions WHERE id = ?", (ids[0],)).fetchone()
    assert tuple(row) == ("Why does X happen?", "First reason. Second.", "knowledge")


def test_tool_detection():
    from app.tools import detect

    assert detect("make me flashcards on B+ trees") == ("flashcards", "B+ trees")
    assert detect("Can you create a cheat sheet for weeks 1-3?") == ("cheatsheet", "weeks 1-3")
    assert detect("give me a practice exam") == ("exam", "")
    assert detect("I want a timed quiz about ARIES recovery") == ("exam", "ARIES recovery")
    assert detect("draw a mind map of query optimization") == ("conceptmap", "query optimization")
    assert detect("What is a concept map?") is None
    assert detect("How do flashcards help memory?") is None


def _checker_passes_all(monkeypatch):
    """The mock checker rejects the 2nd item it sees; here every answer key passes, to test the tools' flow."""
    import re

    from app import llm

    real = llm._mock_json

    def fake(system, user):
        if "TASK: verify" in system:
            n = len(re.findall(r"^\[\d+\] ", user.split("QUESTIONS:", 1)[1], re.M))
            return {"results": [{"index": i, "ok": True, "issue": ""} for i in range(n)]}
        return real(system, user)

    monkeypatch.setattr(llm, "_mock_json", fake)


def test_study_tools(client, monkeypatch):
    _checker_passes_all(monkeypatch)
    cid = _course_with_notes(client)
    # flashcards: from the Create menu, they become review cards (the paperwork one is dropped)
    m = client.post(f"/api/courses/{cid}/tools", json={"kind": "flashcards", "topic": "Calvin cycle"}).json()
    assert m["item"]["kind"] == "flashcards" and m["question"] == "Create flashcards on Calvin cycle"
    deck = client.get(f"/api/study-items/{m['item']['id']}").json()
    assert [c["front"] for c in deck["cards"]] == ["What does RuBisCO do?", "Why do leaves look green?"]
    due = client.get(f"/api/courses/{cid}/review").json()
    card = next(q for q in due if q["type"] == "flashcard")
    r = client.post(f"/api/questions/{card['id']}/attempt", json={"response": "", "self_rating": "easy"}).json()
    assert r["score"] == 1.0 and r["answer"] and r["rating"] == "easy"
    assert client.get(f"/api/courses/{cid}/chat").json()[-1]["item"]["id"] == m["item"]["id"]

    # plain-language request in chat goes to the tool, not an answer
    m = client.post(f"/api/courses/{cid}/ask", json={"question": "make a cheat sheet on photosynthesis"}).json()
    sheet = client.get(f"/api/study-items/{m['item']['id']}").json()
    assert sheet["kind"] == "cheatsheet" and "[S1]" not in sheet["markdown"] and sheet["citations"]

    m = client.post(f"/api/courses/{cid}/tools", json={"kind": "conceptmap"}).json()
    cmap = client.get(f"/api/study-items/{m['item']['id']}").json()
    assert [n["label"] for n in cmap["nodes"]] == ["Light reactions", "Calvin cycle", "RuBisCO"]
    assert len(cmap["edges"]) == 2

    # mock exam: questions hidden from Practice until handed in, then graded and scheduled
    before = {q["id"] for q in client.get(f"/api/courses/{cid}/review").json()}
    m = client.post(f"/api/courses/{cid}/tools", json={"kind": "exam"}).json()
    exam = client.get(f"/api/study-items/{m['item']['id']}").json()
    qids = [q["id"] for q in exam["questions"]]
    assert exam["minutes"] >= 5 and exam["submitted"] is None and "answer" not in exam["questions"][0]
    assert not set(qids) & {q["id"] for q in client.get(f"/api/courses/{cid}/review").json()} - before
    mcq = next(q for q in exam["questions"] if q["type"] == "mcq")
    written = next(q for q in exam["questions"] if q["type"] != "mcq")
    done = client.post(f"/api/study-items/{exam['id']}/submit", json={"answers": {
        str(mcq["id"]): "The statement in S1", str(written["id"]): "my answer"}}).json()
    res = done["submitted"]["results"]
    assert res[str(mcq["id"])]["score"] == 1.0 and res[str(written["id"])]["score"] == 0.75
    assert done["questions"][0]["answer"]  # answers revealed after submitting
    again = client.post(f"/api/study-items/{exam['id']}/submit", json={"answers": {}}).json()
    assert again["submitted"]["score"] == done["submitted"]["score"]  # handing in twice changes nothing
    assert {i["kind"] for i in client.get(f"/api/courses/{cid}/study-items").json()} == {
        "flashcards", "cheatsheet", "conceptmap", "exam"}

    # deleting a deck takes its cards out of review; a taken exam's questions stay
    deck_id = next(i["id"] for i in client.get(f"/api/courses/{cid}/study-items").json() if i["kind"] == "flashcards")
    assert client.delete(f"/api/study-items/{deck_id}").status_code == 204
    assert not [q for q in client.get(f"/api/courses/{cid}/review").json() if q["type"] == "flashcard"]
    assert client.get(f"/api/study-items/{deck_id}").status_code == 404
    assert client.delete(f"/api/study-items/{exam['id']}").status_code == 204
    answered = {q["id"] for q in client.get(f"/api/courses/{cid}/questions").json()}
    assert {mcq["id"], written["id"]} <= answered  # the exam's answered questions are still there
    assert all(m.get("item", {}) is None or m["item"]["id"] != deck_id
               for m in client.get(f"/api/courses/{cid}/chat").json())


def test_tool_answer_keys_pass_the_second_check(client, monkeypatch):
    """Flashcard backs and mock-exam keys are answer keys: one the checker rejects is never shown, scheduled or
    used for marking, and if the check can't run nothing is saved (CLAUDE.md: answer keys)."""
    from app import llm

    cid = _course_with_notes(client)
    seen = []
    real = llm._mock_json

    def spy(system, user):
        if "TASK: verify" in system:
            seen.append(user)
        return real(system, user)

    monkeypatch.setattr(llm, "_mock_json", spy)

    # The mock checker passes the 1st item and rejects the 2nd.
    m = client.post(f"/api/courses/{cid}/tools", json={"kind": "flashcards"}).json()
    deck = client.get(f"/api/study-items/{m['item']['id']}").json()
    assert [c["front"] for c in deck["cards"]] == ["What does RuBisCO do?"]
    assert "Answer key: Catalyses carbon fixation." in seen[-1] and "Chlorophyll reflects" in seen[-1]
    review = [q["prompt"] for q in client.get(f"/api/courses/{cid}/review").json() if q["type"] == "flashcard"]
    assert review == ["What does RuBisCO do?"]  # the rejected card was never scheduled

    m = client.post(f"/api/courses/{cid}/tools", json={"kind": "exam"}).json()
    exam = client.get(f"/api/study-items/{m['item']['id']}").json()
    assert [q["type"] for q in exam["questions"]] == ["mcq"]  # the rejected written question isn't in the exam

    # A checker that skips an item counts as not passed.
    def partial(system, user):
        if "TASK: verify" in system:
            return {"results": [{"index": 1, "ok": True, "issue": ""}]}
        return real(system, user)

    monkeypatch.setattr(llm, "_mock_json", partial)
    m = client.post(f"/api/courses/{cid}/tools", json={"kind": "flashcards"}).json()
    assert [c["front"] for c in client.get(f"/api/study-items/{m['item']['id']}").json()["cards"]] == [
        "Why do leaves look green?"]

    # The check can't run (quota, network): nothing is saved, and the student is told to try again.
    def down(system, user):
        if "TASK: verify" in system:
            raise llm.LLMError("quota")
        return real(system, user)

    monkeypatch.setattr(llm, "_mock_json", down)
    items = len(client.get(f"/api/courses/{cid}/study-items").json())
    questions = client.get(f"/api/courses/{cid}/review?limit=100").json()
    for kind in ("flashcards", "exam"):
        r = client.post(f"/api/courses/{cid}/tools", json={"kind": kind})
        assert r.status_code == 502 and "check the answer keys" in r.json()["detail"]
    assert len(client.get(f"/api/courses/{cid}/study-items").json()) == items
    assert client.get(f"/api/courses/{cid}/review?limit=100").json() == questions


def test_daily_ai_limit_per_user(client, monkeypatch):
    """Every AI call path counts toward a per-user daily limit (AI_CALLS_PER_DAY). Over it: 429 with a clear
    message, while everything that needs no AI keeps working, other users are unaffected, and it resets daily."""
    from app import usage
    from app.config import get_settings

    cid = _course_with_notes(client)
    mcq, written = client.post(f"/api/courses/{cid}/questions/generate", json={"count": 2}).json()[:2]
    assert mcq["type"] == "mcq" and written["type"] != "mcq"
    monkeypatch.setattr(get_settings(), "ai_calls_per_day", 3)
    used = lambda: _usage(get_settings(), 1)  # noqa: E731
    assert used() >= 3  # generating questions already counted (write + check + course profile)

    r = client.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"})
    assert r.status_code == 429 and "limit of 3 AI requests" in r.json()["detail"]
    for path, body in [(f"/api/courses/{cid}/tools", {"kind": "flashcards"}),
                       (f"/api/courses/{cid}/questions/generate", {"count": 2}),
                       (f"/api/questions/{written['id']}/attempt", {"response": "a written answer"}),
                       (f"/api/courses/{cid}/diagnostic", None)]:
        assert client.post(path, json=body).status_code == 429, path
    before = used()
    assert used() == before  # refused requests aren't counted

    # No AI needed: answering an MCQ, review, uploading a text file, chat history all still work.
    assert client.post(f"/api/questions/{mcq['id']}/attempt", json={"response": mcq["options"][0]}).status_code == 200
    assert client.get(f"/api/courses/{cid}/review").status_code == 200
    assert client.post(f"/api/courses/{cid}/documents", files={"file": ("more.md", io.BytesIO(b"Extra notes. " * 20),
                                                                         "text/markdown")}).status_code == 201
    assert client.get(f"/api/courses/{cid}/chat").status_code == 200
    assert client.get("/api/health").status_code == 200
    assert used() == before

    # Another account has its own allowance.
    client.post("/api/auth/logout")
    assert client.post("/api/auth/signup", json={"email": "other@example.com", "password": "another horse"}).status_code == 201
    other, me = _course_with_notes(client), client.get("/api/auth/me").json()["id"]
    assert client.post(f"/api/courses/{other}/ask", json={"question": "What does RuBisCO do?"}).status_code == 200

    # A request that starts under the limit finishes (a mock exam is write + check), then the next is refused.
    monkeypatch.setattr(get_settings(), "ai_calls_per_day", _usage(get_settings(), me) + 1)
    assert client.post(f"/api/courses/{other}/tools", json={"kind": "exam"}).status_code == 200
    assert client.post(f"/api/courses/{other}/ask", json={"question": "Which enzyme fixes carbon dioxide?"}).status_code == 429

    # Tomorrow it starts again; 0 means no limit.
    monkeypatch.setattr(usage, "today", lambda: "2999-01-01")
    assert client.post(f"/api/courses/{other}/ask", json={"question": "Which enzyme fixes carbon dioxide?"}).status_code == 200
    monkeypatch.setattr(get_settings(), "ai_calls_per_day", 0)
    start = _usage(get_settings(), me)
    for _ in range(3):
        assert client.post(f"/api/courses/{other}/ask", json={"question": "What does the Calvin cycle use?"}).status_code == 200
    assert _usage(get_settings(), me) >= start + 3  # still counted, just not limited


def _usage(settings, user_id: int) -> int:
    from app.db import closing, connect

    with closing(connect(settings.db_target)) as db:
        return sum(r[0] for r in db.execute("SELECT calls FROM ai_usage WHERE user_id = ?", (user_id,)))


def test_local_data_moves_to_postgres(tmp_path, monkeypatch):
    """Switching DATABASE_URL to an empty Postgres copies the local SQLite data over (same ids), on first start."""
    import os

    if not os.environ.get("TEST_DATABASE_URL"):
        pytest.skip("needs TEST_DATABASE_URL (Postgres)")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "")
    from app.config import get_settings

    get_settings.cache_clear()
    from app.main import app

    with TestClient(app) as c:  # an old local setup: SQLite, data made before accounts
        from app import db

        cid = _course_with_notes_no_auth(c, db, get_settings().db_path)
    _use_test_database(monkeypatch)
    get_settings.cache_clear()
    with TestClient(app) as c:
        assert c.post("/api/auth/signup", json={"email": "me@example.com", "password": "12345678"}).status_code == 201
        from app import claim

        with db.closing(db.connect(get_settings().db_target)) as conn:
            assert claim.claim(conn, "me@example.com") == 1
        courses = c.get("/api/courses").json()
        assert [(x["id"], x["name"], x["questions"]) for x in courses] == [(cid, "Bio 101", 2)]
        r = c.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"}).json()
        assert r["citations"][0]["filename"] == "notes.md"  # search index rebuilt from the copied pages
        assert c.post("/api/courses", json={"name": "New"}).json()["id"] == cid + 1  # ids continue
        assert len(c.get(f"/api/courses/{cid}/chat").json()) == 2
    get_settings.cache_clear()


def _course_with_notes_no_auth(client, db, path) -> int:
    """A course with notes, two questions and one chat message, owned by nobody (pre-accounts data)."""
    assert client.post("/api/auth/signup", json={"email": "tmp@example.com", "password": "12345678"}).status_code == 201
    cid = _course_with_notes(client)
    client.post(f"/api/courses/{cid}/questions/generate", json={"topic": "Calvin cycle", "count": 2})
    client.post(f"/api/courses/{cid}/ask", json={"question": "What is the Calvin cycle?"})
    with db.closing(db.connect(path)) as conn:
        conn.execute("UPDATE courses SET user_id = NULL")
        conn.execute("DELETE FROM users")
        conn.commit()
    return cid


def test_password_hashing_strength_and_upgrade(client):
    """New hashes use scrypt N=2^17; a hash made with the old, cheaper settings still works and is upgraded on
    the next sign-in."""
    from app import auth, db
    from app.config import get_settings

    with db.closing(db.connect(get_settings().db_target)) as conn:
        stored = conn.execute("SELECT password_hash FROM users WHERE email = 'student@example.com'").fetchone()[0]
        assert stored.startswith("scrypt$131072$8$1$") and "correct horse" not in stored
        assert auth.check_password("correct horse", stored) and not auth.check_password("wrong", stored)
        old = auth.SCRYPT_N
        auth.SCRYPT_N = 2 ** 14
        try:
            weak = auth.hash_password("correct horse")
        finally:
            auth.SCRYPT_N = old
        conn.execute("UPDATE users SET password_hash = ? WHERE email = 'student@example.com'", (weak,))
        conn.commit()
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"email": "student@example.com", "password": "correct horse"}
                       ).status_code == 200
    with db.closing(db.connect(get_settings().db_target)) as conn:
        upgraded = conn.execute("SELECT password_hash FROM users WHERE email = 'student@example.com'").fetchone()[0]
    assert upgraded.startswith("scrypt$131072$") and auth.check_password("correct horse", upgraded)


def test_google_sign_in_takes_back_an_email_someone_else_registered(client, monkeypatch):
    """Someone registers your email with their own password (nothing checks they own it). When you then sign in
    with Google, which proves you own the email, their password and sessions stop working."""
    from app import auth
    from app.config import get_settings

    monkeypatch.setenv("GOOGLE_CLIENT_ID", "id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret")
    get_settings.cache_clear()
    attacker_token = client.cookies.get("studyai_session")  # the fixture's account plays the squatter
    assert client.get("/api/auth/me").status_code == 200

    victim = TestClient(client.app)
    victim.get("/api/auth/google/start", follow_redirects=False)
    state = victim.cookies.get("studyai_oauth")
    monkeypatch.setattr(auth, "_fetch_profile", lambda *a: {
        "subject": "g-1", "email": "student@example.com", "verified": True, "name": "Real", "avatar_url": ""})
    r = victim.get("/api/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False)
    assert r.headers["location"] == "/"
    assert victim.get("/api/auth/me").json()["email"] == "student@example.com"

    # the squatter is out: their session no longer works and their password no longer signs in
    assert client.get("/api/courses", headers={"Authorization": f"Bearer {attacker_token}"}).status_code == 401
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"email": "student@example.com", "password": "correct horse"}
                       ).status_code == 401
    # an account Google/GitHub already verified is simply linked, nobody is signed out
    monkeypatch.setattr(auth, "_fetch_profile", lambda *a: {
        "subject": "g-2", "email": "student@example.com", "verified": True, "name": "Real", "avatar_url": ""})
    other = TestClient(client.app)
    other.get("/api/auth/google/start", follow_redirects=False)
    other.get("/api/auth/google/callback", params={"code": "c", "state": other.cookies.get("studyai_oauth")},
              follow_redirects=False)
    assert victim.get("/api/auth/me").status_code == 200 and other.get("/api/auth/me").status_code == 200
    get_settings.cache_clear()


# ---------- before inviting other people ----------

def _link(kind: str) -> str:
    """The token in the newest email of this kind ("verify" or "reset")."""
    import re

    from app import mail

    body = mail.outbox[-1].get_content()
    return re.search(rf"[/]{'api/auth/verify' if kind == 'verify' else 'reset'}\?token=([\w-]+)", body).group(1)


def test_approved_emails_need_proof_of_ownership(tmp_path, monkeypatch):
    """With ALLOWED_EMAILS and no email sending, nobody can claim an approved address by typing it: new
    accounts come through Google/GitHub, and an unconfirmed password account made earlier can't sign in."""
    app = _app_client(tmp_path, monkeypatch, ALLOWED_EMAILS="friend@example.com")
    from app import auth, db
    from app.config import get_settings

    with TestClient(app) as c:
        p = c.get("/api/auth/providers").json()
        assert p["password_signup"] is False and p["guests"] is False and p["email"] is False
        r = c.post("/api/auth/signup", json={"email": "friend@example.com", "password": "12345678"})
        assert r.status_code == 403 and "Google or GitHub" in r.json()["detail"]
        with db.closing(db.connect(get_settings().db_target)) as conn:  # an account made before this fix
            auth.create_user(conn, "friend@example.com", password="12345678")
        r = c.post("/api/auth/login", json={"email": "friend@example.com", "password": "12345678"})
        assert r.status_code == 403 and "confirmed" in r.json()["detail"]
        assert c.get("/api/courses").status_code == 401
        # The server's owner can vouch for an address from the command line.
        from app import users

        assert "confirmed" in users.main(["verify", "friend@example.com"])
        assert c.post("/api/auth/login", json={"email": "friend@example.com", "password": "12345678"}).status_code == 200


def test_email_confirmation_before_a_password_account_works(tmp_path, monkeypatch):
    app = _app_client(tmp_path, monkeypatch, ALLOWED_EMAILS="friend@example.com", SMTP_HOST="test")
    from app import mail

    with TestClient(app, follow_redirects=False) as c:
        assert c.get("/api/auth/providers").json()["password_signup"] is True
        r = c.post("/api/auth/signup", json={"email": "friend@example.com", "password": "12345678"})
        assert r.status_code == 202 and r.json()["verify_sent"] and "studyai_session" not in c.cookies
        assert mail.outbox[-1]["To"] == "friend@example.com"
        first = _link("verify")
        # Signing up again with a taken address looks exactly the same (no way to probe who has an account).
        again = c.post("/api/auth/signup", json={"email": "friend@example.com", "password": "other pass"})
        assert again.status_code == 202 and again.json() == r.json()
        assert c.post("/api/auth/signup", json={"email": "stranger@example.com", "password": "12345678"}
                      ).status_code == 403
        # Right password, unconfirmed email: no session, and a fresh link is sent.
        sent = len(mail.outbox)
        r = c.post("/api/auth/login", json={"email": "friend@example.com", "password": "12345678"})
        assert r.status_code == 403 and len(mail.outbox) == sent + 1
        assert c.get(f"/api/auth/verify?token={first}").headers["location"].startswith("/signin?error=")  # replaced
        r = c.get(f"/api/auth/verify?token={_link('verify')}")
        assert r.status_code == 302 and r.headers["location"].startswith("/signin?notice=")
        assert c.get("/api/courses").status_code == 401  # the link confirms; it doesn't sign you in
        assert c.post("/api/auth/login", json={"email": "friend@example.com", "password": "12345678"}).status_code == 200
        assert c.get("/api/auth/me").json()["email"] == "friend@example.com"


def test_forgot_password_link_and_password_change_sign_out_other_devices(tmp_path, monkeypatch):
    app = _app_client(tmp_path, monkeypatch, SMTP_HOST="test")
    from app import mail

    with TestClient(app) as phone, TestClient(app) as laptop:
        phone.post("/api/auth/signup", json={"email": "me@example.com", "password": "first pass"})
        phone.get(f"/api/auth/verify?token={_link('verify')}")
        for c in (phone, laptop):
            assert c.post("/api/auth/login", json={"email": "me@example.com", "password": "first pass"}).status_code == 200

        # Changing the password keeps this device signed in and signs out the others.
        assert laptop.post("/api/auth/password", json={"current": "first pass", "password": "second pass"}
                           ).status_code == 204
        assert laptop.get("/api/courses").status_code == 200 and phone.get("/api/courses").status_code == 401

        # Forgot password: same answer for unknown emails, and only real accounts get mail.
        sent = len(mail.outbox)
        assert phone.post("/api/auth/forgot", json={"email": "nobody@example.com"}).status_code == 204
        assert len(mail.outbox) == sent
        assert phone.post("/api/auth/forgot", json={"email": "ME@example.com"}).status_code == 204
        token = _link("reset")
        assert phone.post("/api/auth/reset", json={"token": "made-up", "password": "third pass"}).status_code == 400
        r = phone.post("/api/auth/reset", json={"token": token, "password": "third pass"})
        assert r.status_code == 200 and phone.get("/api/courses").status_code == 200
        assert laptop.get("/api/courses").status_code == 401  # every other device signed out
        assert phone.post("/api/auth/reset", json={"token": token, "password": "fourth pass"}).status_code == 400
        assert laptop.post("/api/auth/login", json={"email": "me@example.com", "password": "third pass"}
                           ).status_code == 200


def test_forgot_password_without_email_sending(client):
    assert client.post("/api/auth/forgot", json={"email": "student@example.com"}).status_code == 503


def test_sign_in_errors_and_limits(client):
    from app import auth

    wrong = client.post("/api/auth/login", json={"email": "student@example.com", "password": "nope nope"})
    unknown = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "nope nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()  # same words whether or not the account exists
    for _ in range(auth.PER_EMAIL - 1):
        client.post("/api/auth/login", json={"email": "student@example.com", "password": "nope nope"})
    r = client.post("/api/auth/login", json={"email": "student@example.com", "password": "correct horse"})
    assert r.status_code == 429  # ten misses lock that email for a while, even with the right password
    auth.reset_limits()
    assert client.post("/api/auth/login", json={"email": "student@example.com", "password": "correct horse"}
                       ).status_code == 200
    # One network can only make so many sign-in/sign-up attempts, whatever emails it uses.
    codes = [client.post("/api/auth/login", json={"email": f"u{i}@example.com", "password": "x"}).status_code
             for i in range(auth.PER_IP + 1)]
    assert codes[-1] == 429 and 429 not in codes[:auth.PER_IP - 1]


def test_hashing_runs_a_few_at_a_time(monkeypatch):
    import threading
    import time

    from app import auth

    monkeypatch.setattr(auth, "SCRYPT_N", 2 ** 10)
    running, peak, lock = 0, 0, threading.Lock()
    real = auth.hashlib.scrypt

    def counted(*a, **k):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        try:
            return real(*a, **k)
        finally:
            with lock:
                running -= 1

    monkeypatch.setattr(auth.hashlib, "scrypt", counted)
    threads = [threading.Thread(target=auth.hash_password, args=("pw",)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak == 2


def test_deleting_a_document_removes_its_files_and_questions(client, tmp_path):
    cid = client.post("/api/courses", json={"name": "DB"}).json()["id"]
    keep = client.post(f"/api/courses/{cid}/documents", files={"file": (
        "keep.md", io.BytesIO(NOTES.encode()), "text/markdown")}).json()["id"]
    did = client.post(f"/api/courses/{cid}/documents", files={"file": (
        "lec.pdf", io.BytesIO(_pdf(["Calvin cycle and RuBisCO fix carbon"] * 2)), "application/pdf")}).json()["id"]
    assert client.get(f"/api/documents/{did}/pages/1/image").status_code == 200
    folder = tmp_path / "uploads" / str(cid)
    assert (folder / f"{did}_lec.pdf").exists() and list((folder / "renders").glob(f"{did}_*"))

    from app.config import get_settings
    from app.db import closing, connect

    def add_question(cites):
        with closing(connect(get_settings().db_target)) as db:
            qid = db.execute("""INSERT INTO questions (course_id, type, prompt, answer, citations_json)
                                VALUES (?, 'short', ?, 'a', ?)""",
                             (cid, f"Q citing {cites}", json.dumps(
                                 [{"document_id": d, "filename": "f", "page": 1} for d in cites]))).lastrowid
            from app.study import schedule_new

            schedule_new(db, qid)
            db.commit()
            return qid

    import json

    only_unanswered, only_answered, both = add_question([did]), add_question([did]), add_question([did, keep])
    client.post(f"/api/questions/{only_answered}/attempt", json={"response": "x"})

    assert client.delete(f"/api/documents/{did}").status_code == 204
    assert not (folder / f"{did}_lec.pdf").exists() and not list((folder / "renders").glob(f"{did}_*"))
    assert (folder / f"{keep}_keep.md").exists()
    with closing(connect(get_settings().db_target)) as db:
        q = {r["id"]: r for r in db.execute("SELECT id, citations_json FROM questions WHERE course_id = ?", (cid,))}
        cards = {r[0] for r in db.execute("SELECT question_id FROM review_cards")}
    assert only_unanswered not in q  # nothing to keep
    assert json.loads(q[only_answered]["citations_json"]) == [] and only_answered not in cards  # history kept
    assert [c["document_id"] for c in json.loads(q[both]["citations_json"])] == [keep] and both in cards


def test_download_my_data_and_delete_my_account(client, tmp_path):
    import json
    import zipfile

    cid = _course_with_notes(client)
    qs = client.post(f"/api/courses/{cid}/questions/generate", json={"topic": "Calvin cycle", "count": 2}).json()
    client.post(f"/api/questions/{qs[0]['id']}/attempt", json={"response": "x"})
    client.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"})
    client.post(f"/api/courses/{cid}/suggestion-events",
                json={"events": [{"event": "typed_own", "source": "starter", "text": "my own question"}]})
    msg = client.get(f"/api/courses/{cid}/chat").json()[0]["id"]
    client.post(f"/api/courses/{cid}/learning-events", json={"events": [
        {"kind": "feedback", "detail": "too_long", "chat_message_id": msg}]})
    client.patch("/api/learner-profile", json={"notes": "I learn best from diagrams", "overrides": {"depth": "brief"}})
    client.post("/api/courses", json={"name": "Second course"})
    client.put(f"/api/courses/{cid}/exam-date", json={"exam_date": "2027-01-15"})
    assert client.post(f"/api/courses/{cid}/diagnostic").status_code == 201

    r = client.get("/api/auth/me/export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert json.loads(z.read("account.json"))["email"] == "student@example.com"
    course = json.loads(z.read(f"courses/{cid} Bio 101/course.json"))
    assert course["exam_date"] == "2027-01-15" and len(course["diagnostics"]) == 1
    assert len(course["questions"]) >= 2 and len(course["attempts"]) == 1 and len(course["chat_messages"]) == 1
    assert isinstance(course["questions"][0]["citations"], list)  # JSON columns come out as JSON
    assert z.read(f"courses/{cid} Bio 101/files/1_notes.md").decode() == NOTES
    assert "password_hash" not in z.read("account.json").decode()
    learning = json.loads(z.read("learning-profile.json"))
    assert learning["profile"]["notes"] == "I learn best from diagrams" and len(learning["events"]) == 1
    assert json.loads(z.read("ai-usage.json"))[0]["calls"] > 0  # the daily AI-call counts are yours too

    assert client.post("/api/auth/me/delete", json={"password": "wrong one"}).status_code == 401
    assert client.get("/api/courses").status_code == 200
    assert client.post("/api/auth/me/delete", json={"password": "correct horse"}).status_code == 204
    assert client.get("/api/courses").status_code == 401
    assert not (tmp_path / "uploads" / str(cid)).exists()
    from app.config import get_settings
    from app.db import closing, connect

    with closing(connect(get_settings().db_target)) as db:
        # Every table, including ones added later: nothing of this person's is left anywhere (chats, answers,
        # review schedule, suggestion log, course profiles, sign-in methods, email links...).
        if db.postgres:
            tables = [r[0] for r in db.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")]
        else:
            tables = [r[0] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'chunks_fts%'")]
        assert {"users", "courses", "chat_messages", "suggestion_events", "email_tokens", "learner_profiles",
                "learning_events", "diagnostics"} <= set(tables)
        for table in tables:
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table
        if not db.postgres:
            assert db.execute("SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH 'rubisco'").fetchone()[0] == 0
    assert client.post("/api/auth/login", json={"email": "student@example.com", "password": "correct horse"}
                       ).status_code == 401
    # the email can be used again for a new, empty account
    assert client.post("/api/auth/signup", json={"email": "student@example.com", "password": "correct horse"}
                       ).status_code == 201
    assert client.get("/api/courses").json() == []


def test_oauth_only_account_confirms_deletion_with_its_email(client):
    from app.config import get_settings
    from app.db import closing, connect

    with closing(connect(get_settings().db_target)) as db:
        db.execute("UPDATE users SET password_hash = NULL")
        db.commit()
    assert client.post("/api/auth/me/delete", json={}).status_code == 400
    assert client.post("/api/auth/me/delete", json={"confirm_email": "Student@example.com "}).status_code == 204


def test_backup_and_restore(client, tmp_path, monkeypatch):
    import shutil

    from app import backup
    from app.config import get_settings

    s = get_settings()
    if s.database_url and not (shutil.which("pg_dump") and shutil.which("pg_restore")):
        pytest.skip("pg_dump/pg_restore not installed")
    monkeypatch.setattr(s, "backup_dir", tmp_path / "backups")
    monkeypatch.setattr(s, "backup_keep", 2)
    cid = _course_with_notes(client)
    archive = backup.backup(s)
    assert archive.exists()

    # Things go wrong after the backup...
    client.delete(f"/api/courses/{cid}")
    client.post("/api/courses", json={"name": "Made after the backup"})
    assert not (s.uploads_dir / str(cid)).exists()

    from app import db

    db.close_pools()  # restoring is done with the app stopped
    assert backup.main(["restore", str(archive)]) == 2  # asks for --yes first
    backup.restore(s, archive)
    assert [c["name"] for c in client.get("/api/courses").json()] == ["Bio 101"]
    assert (s.uploads_dir / str(cid) / "1_notes.md").read_text() == NOTES
    r = client.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"}).json()
    assert r["citations"]  # the search index came back too

    for i in range(3):  # only the newest backup_keep archives are kept
        (s.backup_dir / f"studyai-backup-2000010{i}-000000.tar.gz").write_bytes(b"")
    backup._prune(s)
    assert len(list(s.backup_dir.glob("*.tar.gz"))) == 2 and archive.exists()


def test_slow_ai_calls_dont_hold_database_connections(client, monkeypatch):
    """Twelve chats waiting on the AI at once, with room for only three connections: every chat finishes and
    sign-in checks stay quick, because a request hands its connection back while it waits on the model."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    from app import db, llm
    from app.config import get_settings

    cid = _course_with_notes(client)
    url = get_settings().database_url
    monkeypatch.setattr(get_settings(), "db_pool_size", 3)
    if url:
        db._pg_pool(url, 3).timeout = 5  # fail fast instead of hanging if connections were being held
    real, gate = llm._mock_json, threading.Event()

    def slow(system, user):
        gate.wait(10)
        return real(system, user)

    monkeypatch.setattr(llm, "_mock_json", slow)
    with ThreadPoolExecutor(12) as pool:
        chats = [pool.submit(client.post, f"/api/courses/{cid}/ask", json={"question": f"What does RuBisCO do? {i}"})
                 for i in range(12)]
        time.sleep(1)  # all twelve are now waiting on the "model"
        started = time.monotonic()
        assert client.get("/api/auth/me").status_code == 200
        assert time.monotonic() - started < 2
        gate.set()
        assert all(f.result().status_code == 200 for f in chats)
    assert len(client.get(f"/api/courses/{cid}/chat").json()) == 12
    if url:
        db._pools[url].timeout = 30


def test_problems_are_taught_hint_first(client):
    """A problem to solve comes back as a hint, then steps the app reveals one by one; the full solution is still
    there for the student who wants it. Fallback chips: share your attempt, or practise a similar problem."""
    cid = _course_with_notes(client)
    r = client.post(f"/api/courses/{cid}/ask", json={"question": "Solve: how much ATP does the Calvin cycle use?"}).json()
    assert len(r["steps"]) == 3 and r["steps"][0].startswith("(mock) This uses the idea in [S1]")
    assert "42" not in r["steps"][0] and "42" in r["steps"][-1]  # the hint doesn't give the answer away
    assert r["answer"] == "\n\n".join(r["steps"]) and "<<step>>" not in r["answer"]
    assert "[FIG" not in r["answer"]  # figure markers are handled per step, like a normal answer
    assert [s["kind"] for s in r["suggestions"]] == ["attempt", "quiz", "example"]
    assert r["suggestions"][1]["text"] == "Quiz me on a similar problem"
    assert client.get(f"/api/courses/{cid}/chat").json()[-1]["steps"] == r["steps"]
    # Ordinary questions are answered in one go, as before.
    r = client.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"}).json()
    assert r["steps"] == [] and client.get(f"/api/courses/{cid}/chat").json()[-1]["steps"] == []


def test_terms_and_privacy_details_are_public(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "contact_email", "help@example.com")
    monkeypatch.setattr(get_settings(), "llm_provider", "gemini")
    client.cookies.clear()
    assert client.get("/api/about").json() == {"contact_email": "help@example.com", "backup_days": 14,
                                               "ai_provider": "Google (Gemini API)", "ai_on_server": False}


# ---------- how you learn (app/learner.py) ----------

def _prompts(monkeypatch) -> dict:
    """Record the last prompt the (mock) AI got for each task."""
    import re

    from app import llm

    seen: dict[str, str] = {}
    original = llm.LLM.json

    def spy(self, system, user, *a, **kw):
        seen[re.search(r"TASK: (\w+)", system).group(1)] = user
        return original(self, system, user, *a, **kw)

    monkeypatch.setattr(llm.LLM, "json", spy)
    return seen


def test_new_student_gets_the_standard_tutor(client, monkeypatch):
    seen = _prompts(monkeypatch)
    cid = _course_with_notes(client)
    p = client.get("/api/learner-profile").json()
    assert p["enabled"] is True and p["prompt_preview"]["chat"] == ""
    assert all(t["source"] == "default" for t in p["traits"].values())
    client.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"})
    assert "LEARNER PROFILE" not in seen["answer"]
    plan = client.get(f"/api/courses/{cid}/practice-plan").json()
    assert plan["level"] == 3 and plan["knowledge_share"] == 0.4 and plan["format"] == "mixed"


def test_feedback_and_questions_shape_the_answers(client, monkeypatch):
    seen = _prompts(monkeypatch)
    cid = _course_with_notes(client)
    for q in ["Can you show me an example of RuBisCO?", "Give me a worked example of the Calvin cycle",
              "Show me an example with chlorophyll, briefly"]:
        m = client.post(f"/api/courses/{cid}/ask", json={"question": q}).json()
        r = client.post(f"/api/courses/{cid}/learning-events", json={"events": [
            {"kind": "feedback", "detail": "too_long", "chat_message_id": m["id"]}]})
        assert r.status_code == 204
    p = client.get("/api/learner-profile").json()
    assert p["traits"]["style"]["learned"] == "examples" and p["traits"]["style"]["source"] == "learned"
    assert p["traits"]["depth"]["value"] == "brief" and "too long" in p["traits"]["depth"]["reason"]
    client.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"})
    assert "LEARNER PROFILE" in seen["answer"] and "worked example" in seen["answer"] and "brief" in seen["answer"]
    assert seen["answer"].index("LEARNER PROFILE") < seen["answer"].index("SOURCES:")

    # Bad events are refused.
    assert client.post(f"/api/courses/{cid}/learning-events", json={"events": [
        {"kind": "feedback", "detail": "rm -rf"}]}).status_code == 400
    assert client.post(f"/api/courses/{cid}/learning-events", json={"events": [
        {"kind": "anything"}]}).status_code == 422


def test_student_corrects_their_profile(client, monkeypatch):
    seen = _prompts(monkeypatch)
    cid = _course_with_notes(client)
    for _ in range(3):
        m = client.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"}).json()
        client.post(f"/api/courses/{cid}/learning-events", json={"events": [
            {"kind": "feedback", "detail": "too_long", "chat_message_id": m["id"]}]})
    # The tutor guessed "brief"; the student says thorough, and adds a note.
    p = client.patch("/api/learner-profile", json={"overrides": {"depth": "thorough"},
                                                   "notes": "English is my second language"}).json()
    assert p["traits"]["depth"] == p["traits"]["depth"] | {"value": "thorough", "source": "you", "learned": "brief"}
    assert "thorough" in p["prompt_preview"]["chat"] and "English is my second language" in p["prompt_preview"]["chat"]
    client.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"})
    assert "thorough" in seen["answer"] and "second language" in seen["answer"]
    # Back to automatic.
    p = client.patch("/api/learner-profile", json={"overrides": {"depth": "auto"}}).json()
    assert p["traits"]["depth"]["value"] == "brief" and p["traits"]["depth"]["source"] == "learned"
    assert client.patch("/api/learner-profile", json={"overrides": {"depth": "enormous"}}).status_code == 400
    assert client.patch("/api/learner-profile", json={"overrides": {"shoe_size": "9"}}).status_code == 400
    # Start fresh: what was learned goes, the student's own note stays.
    p = client.post("/api/learner-profile/reset").json()
    assert p["traits"]["depth"]["value"] == "standard" and p["notes"] == "English is my second language"
    # Off: the tutor gets nothing, practice is typical.
    p = client.patch("/api/learner-profile", json={"enabled": False}).json()
    assert p["prompt_preview"]["chat"] == ""
    client.post(f"/api/courses/{cid}/ask", json={"question": "What does RuBisCO do?"})
    assert "LEARNER PROFILE" not in seen["answer"]


def test_practice_difficulty_and_mix_follow_scores(client, monkeypatch):
    seen = _prompts(monkeypatch)
    cid = _course_with_notes(client)
    from app.config import get_settings
    from app.db import closing, connect

    def answer_all(right: bool):
        qs = client.post(f"/api/courses/{cid}/questions/generate", json={"count": 2}).json()
        with closing(connect(get_settings().db_target)) as db:
            keys = {r["id"]: r["answer"] for r in db.execute("SELECT id, answer FROM questions")}
        for q in qs:
            resp = (keys[q["id"]] if right else "nope") if q["type"] == "mcq" else ("x (correct)" if right else "x (wrong)")
            client.post(f"/api/questions/{q['id']}/attempt", json={"response": resp})
        return qs

    import app.llm as llm

    n = {"i": 0}
    original = llm._mock_json

    def unique(system, user):  # the mock writes the same questions each time; number them so practice goes on
        data = original(system, user)
        if "TASK: generate_questions" in system and "RETRY" not in user:
            n["i"] += 1
            for q in data["questions"]:
                q["prompt"] += f" #{n['i']}"
        return data

    monkeypatch.setattr(llm, "_mock_json", unique)
    for _ in range(3):
        answer_all(True)
    plan = client.get(f"/api/courses/{cid}/practice-plan").json()
    assert plan["level"] == 4 and plan["recent_accuracy"] == 1.0
    qs = answer_all(True)
    assert "STUDENT LEVEL: write at difficulty 4 of 5" in seen["generate_questions"]
    with closing(connect(get_settings().db_target)) as db:
        assert db.execute("SELECT difficulty FROM questions WHERE id = ?", (qs[0]["id"],)).fetchone()[0] == 4
    for _ in range(4):
        answer_all(False)
    plan = client.get(f"/api/courses/{cid}/practice-plan").json()
    assert plan["level"] < 4 and plan["knowledge_share"] == 0.6  # missing understanding questions: foundation first
    assert any(f["concept"] == "mock concept" for f in plan["focus"])
    answer_all(False)
    assert "Write 2 questions: 1 knowledge and 1 application" in seen["generate_questions"]
    # "Stretch me" aims lower on the score band, so the same scores no longer push the level down as far.
    assert client.patch("/api/learner-profile", json={"overrides": {"challenge": "stretch"}}).status_code == 200
    stretch = client.get(f"/api/courses/{cid}/practice-plan").json()
    assert stretch["challenge"] == "stretch"


def test_profiles_are_never_shared(client):
    cid = _course_with_notes(client)
    for _ in range(4):
        m = client.post(f"/api/courses/{cid}/ask", json={"question": "Explain RuBisCO in more detail"}).json()
        client.post(f"/api/courses/{cid}/learning-events", json={"events": [
            {"kind": "feedback", "detail": "too_short", "chat_message_id": m["id"]}]})
    assert client.get("/api/learner-profile").json()["traits"]["depth"]["value"] == "thorough"
    client.cookies.clear()
    client.post("/api/auth/signup", json={"email": "other@example.com", "password": "other pass"})
    other = client.get("/api/learner-profile").json()
    assert other["traits"]["depth"]["value"] == "standard" and other["prompt_preview"]["chat"] == ""
    assert other["activity"]["questions"] == 0 and other["courses"] == []


def test_simulated_students_are_told_apart(tmp_path):
    """The evaluation in app/simulate.py: four students with different habits, each a separate account."""
    import subprocess
    import sys
    from pathlib import Path

    out = tmp_path / "report.md"
    r = subprocess.run([sys.executable, "-m", "app.simulate", "--rounds", "25", "--out", str(out)],
                       cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    report = out.read_text()
    import re

    met, total = map(int, re.search(r"\*\*(\d+) of (\d+) expectations met", report).groups())
    assert met >= total - 1, report  # allow one miss from randomness in a short run
    assert "(bug)" not in report
    assert "**examples** after the first period, **concepts** after the second" in report
