import json
import shutil
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (account, attachments, auth, claim, db, figures, ingest, learner, plan, quality, retrieval, study,
               suggest, tools, transfer, usage, vision)
from .config import Settings, get_settings
from .llm import LLM, LLMError, UsageLimitReached

@asynccontextmanager
async def lifespan(_: FastAPI):
    s = get_settings()
    db.init_db(s.db_target)
    if db.is_postgres(s.db_target):
        transfer.import_local_data(s.db_path, s.db_target)  # first start on Postgres: bring the SQLite data along
    s.uploads_dir.mkdir(parents=True, exist_ok=True)
    _drop_meta_questions(s.db_target)
    with db.closing(db.connect(s.db_target)) as conn:
        if n := claim.unowned_count(conn):
            print(f"{n} course(s) from before accounts have no owner and are hidden. "
                  "To make them yours: python -m app.claim you@example.com")
    yield
    db.close_pools()


def _drop_meta_questions(db_path) -> None:
    """Questions written before the paperwork filter existed ("list the textbook sections...") are removed
    if they were never answered. Answered ones stay, so no history is lost."""
    with db.closing(db.connect(db_path)) as conn:
        rows = conn.execute("""SELECT id, prompt FROM questions q
                               WHERE NOT EXISTS (SELECT 1 FROM attempts a WHERE a.question_id = q.id)""").fetchall()
        ids = [r["id"] for r in rows if quality.is_meta_question(r["prompt"])]
        if ids:
            conn.executemany("DELETE FROM questions WHERE id = ?", [(i,) for i in ids])
            conn.commit()


app = FastAPI(title="StudyAI API", version="0.1.0", lifespan=lifespan)
settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=True,  # the sign-in cookie
)
app.include_router(auth.router)
app.include_router(account.router)


# ---------- dependencies ----------

# The same dependency as auth's, so a request opens one connection for both.
get_conn = auth.get_db


def _new_llm(s: Settings) -> LLM:
    try:
        return LLM(s)
    except LLMError as e:
        raise HTTPException(500, str(e))


def get_llm(s: Settings = Depends(get_settings), conn: db.Conn = Depends(get_conn),
            user=Depends(auth.current_user)) -> LLM:
    """The AI for this request. Every call is counted against the user's daily limit (app/usage.py)."""
    llm = _new_llm(s)
    meter = usage.Meter(conn, user["id"], s.ai_calls_per_day)

    def before_call() -> None:
        meter.spend()  # raises UsageLimitReached when today's calls are used up
        conn.idle()  # let go of the database connection while waiting on the model

    llm.before_call = before_call
    return llm


# The signed-in user. Every course and everything in it belongs to one user; other people's data
# answers 404, the same as data that doesn't exist.
User = Depends(auth.current_user)


def _course(conn: db.Conn, course_id: int, user) -> db.Row:
    row = conn.execute("SELECT * FROM courses WHERE id = ? AND user_id = ?", (course_id, user["id"])).fetchone()
    if not row:
        raise HTTPException(404, "Course not found")
    return row


def _document(conn: db.Conn, document_id: int, user) -> db.Row:
    row = conn.execute("""SELECT d.* FROM documents d JOIN courses c ON c.id = d.course_id
                          WHERE d.id = ? AND c.user_id = ?""", (document_id, user["id"])).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    return row


def _question(conn: db.Conn, question_id: int, user) -> db.Row:
    row = conn.execute("""SELECT q.* FROM questions q JOIN courses c ON c.id = q.course_id
                          WHERE q.id = ? AND c.user_id = ?""", (question_id, user["id"])).fetchone()
    if not row:
        raise HTTPException(404, "Question not found")
    return row


def _llm_call(fn, *args):
    try:
        return fn(*args)
    except UsageLimitReached as e:
        raise HTTPException(429, str(e))
    except LLMError as e:
        raise HTTPException(502, str(e))


@app.exception_handler(UsageLimitReached)
def _usage_limit(request: Request, e: UsageLimitReached) -> JSONResponse:
    """Today's AI calls are used up: 429 on any route, however the call was reached."""
    return JSONResponse({"detail": str(e)}, status_code=429)


# ---------- models ----------

class CourseIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class GenerateIn(BaseModel):
    topic: str | None = None
    document_id: int | None = None
    count: int = Field(default=5, ge=1, le=15)


class AttemptIn(BaseModel):
    response: str = Field(max_length=5000)
    self_rating: Literal["again", "hard", "good", "easy"] | None = None  # optional override of the auto rating


def _question_out(r: db.Row, with_answer: bool) -> dict:
    out = {
        "id": r["id"],
        "type": r["type"],
        "prompt": r["prompt"],
        "options": json.loads(r["options_json"]) if r["options_json"] else None,
        "concept": r["concept"],
        "skill": r["skill"],
        "citations": json.loads(r["citations_json"]),
        "flagged": bool(r["flagged"]),
        "confidence": r["confidence"],
    }
    if with_answer or r["type"] == "flashcard":  # a flip card shows its back when you flip it
        out |= {"answer": r["answer"], "explanation": r["explanation"]}
    return out


# ---------- routes ----------

@app.get("/api/health")
def health(s: Settings = Depends(get_settings)):
    llm = _new_llm(s)  # no AI call, and no sign-in needed
    return {"status": "ok", "provider": llm.provider, "model": ", ".join(llm.models)}


# Who the AI provider is, in words for the privacy note.
PROVIDER_NAMES = {"gemini": "Google (Gemini API)", "groq": "Groq", "openrouter": "OpenRouter and the model's maker",
                  "openai": "OpenAI",
                  "ollama": "", "mock": ""}


@app.get("/api/about")
def about(s: Settings = Depends(get_settings)):
    """What the Terms & privacy page needs; public, so it can be linked from a sign-in screen."""
    p = s.llm_provider.lower()
    return {"contact_email": s.contact_email.strip(), "backup_days": s.backup_keep,
            "ai_provider": PROVIDER_NAMES.get(p, s.llm_base_url and "the AI service this server is set up with"),
            "ai_on_server": p == "ollama"}


@app.get("/api/courses")
def list_courses(conn=Depends(get_conn), user=User):
    rows = conn.execute(
        """SELECT c.*,
             (SELECT count(*) FROM documents d WHERE d.course_id = c.id) AS documents,
             (SELECT count(*) FROM questions q WHERE q.course_id = c.id) AS questions,
             (SELECT count(*) FROM review_cards r JOIN questions q ON q.id = r.question_id
                WHERE q.course_id = c.id AND r.due <= ?) AS due
           FROM courses c WHERE c.user_id = ? ORDER BY c.created_at DESC, c.id DESC""",
        (datetime.now(timezone.utc).isoformat(), user["id"]),
    ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/courses", status_code=201)
def create_course(body: CourseIn, conn=Depends(get_conn), user=User):
    cur = conn.execute("INSERT INTO courses (name, user_id) VALUES (?, ?)", (body.name.strip(), user["id"]))
    conn.commit()
    return dict(_course(conn, cur.lastrowid, user))


@app.get("/api/courses/{course_id}")
def get_course(course_id: int, conn=Depends(get_conn), user=User):
    return dict(_course(conn, course_id, user))


@app.delete("/api/courses/{course_id}", status_code=204)
def delete_course(course_id: int, conn=Depends(get_conn), s: Settings = Depends(get_settings), user=User):
    """Delete a course and everything in it: materials, uploaded files, questions, review schedule,
    answers and chat history. Cannot be undone."""
    _course(conn, course_id, user)
    conn.execute("DELETE FROM chunks WHERE course_id = ?", (course_id,))  # also clears the search index
    conn.execute("DELETE FROM courses WHERE id = ?", (course_id,))  # cascades to documents, questions,
    conn.commit()                                                     # review cards, attempts, chat
    shutil.rmtree(s.uploads_dir / str(course_id), ignore_errors=True)


@app.post("/api/courses/{course_id}/documents", status_code=201)
def upload_document(course_id: int, file: UploadFile = File(...), conn=Depends(get_conn),
                    s: Settings = Depends(get_settings), llm: LLM = Depends(get_llm), user=User):
    _course(conn, course_id, user)
    filename = Path(file.filename or "upload").name
    try:
        kind = ingest.kind_for(filename)
    except ingest.UnsupportedFile as e:
        raise HTTPException(415, str(e))
    data = file.file.read(s.max_upload_mb * 1024 * 1024 + 1)  # never more than the limit into memory
    if len(data) > s.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"File is larger than {s.max_upload_mb} MB")
    try:
        pages = ingest.extract_pages(filename, data)
    except Exception as e:
        raise HTTPException(422, f"Couldn't read {filename}: {e}")

    needed = repaired = 0
    if kind == "pdf":
        needed, repaired = vision.repair_pdf_pages(llm, data, pages)

    empty = sum(1 for p in pages if len(p.text) < 20)
    cur = conn.execute(
        "INSERT INTO documents (course_id, filename, kind, page_count, empty_pages) VALUES (?, ?, ?, ?, ?)",
        (course_id, filename, kind, len(pages), empty),
    )
    doc_id = cur.lastrowid
    conn.execute("UPDATE courses SET profile_json = NULL WHERE id = ?", (course_id,))  # re-profile with new material
    conn.executemany(
        "INSERT INTO chunks (document_id, course_id, page, text, title) VALUES (?, ?, ?, ?, ?)",
        [(doc_id, course_id, p.number, p.text, db.page_title(p.text)) for p in pages if p.text],
    )
    conn.commit()
    dest = s.uploads_dir / str(course_id)
    dest.mkdir(parents=True, exist_ok=True)
    (dest / f"{doc_id}_{filename}").write_bytes(data)

    warnings = []
    if needed - repaired > max(2, len(pages) // 10):  # a blank closing slide or two isn't worth a warning
        warnings.append(f"{needed - repaired} of {len(pages)} pages had unreadable text (formulas or scans) "
                        "that couldn't be re-read with AI vision; questions from them may be weaker.")
    return {"id": doc_id, "filename": filename, "kind": kind, "page_count": len(pages),
            "empty_pages": empty, "vision_pages": repaired, "warnings": warnings}


@app.get("/api/courses/{course_id}/documents")
def list_documents(course_id: int, conn=Depends(get_conn), user=User):
    _course(conn, course_id, user)
    rows = conn.execute("SELECT * FROM documents WHERE course_id = ? ORDER BY id", (course_id,)).fetchall()
    return [dict(r) for r in rows]


@app.delete("/api/documents/{document_id}", status_code=204)
def delete_document(document_id: int, conn=Depends(get_conn), s: Settings = Depends(get_settings), user=User):
    """Remove a document: its pages, the uploaded file and its rendered slide images. Questions drop their
    citations of it; a question left citing nothing is deleted if you never answered it, and otherwise leaves
    review but keeps your answers (so your progress on the concept still counts)."""
    d = _document(conn, document_id, user)
    course_id = d["course_id"]
    conn.execute("UPDATE courses SET profile_json = NULL WHERE id = ?", (course_id,))  # the course's field is re-read from what's left
    conn.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
    conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))
    for q in conn.execute("SELECT id, citations_json FROM questions WHERE course_id = ?", (course_id,)).fetchall():
        cites = json.loads(q["citations_json"] or "[]")
        kept = [c for c in cites if c.get("document_id") != document_id]
        if len(kept) == len(cites):
            continue
        if kept:
            conn.execute("UPDATE questions SET citations_json = ? WHERE id = ?", (json.dumps(kept), q["id"]))
        elif conn.execute("SELECT 1 FROM attempts WHERE question_id = ?", (q["id"],)).fetchone():
            conn.execute("UPDATE questions SET citations_json = '[]' WHERE id = ?", (q["id"],))
            conn.execute("DELETE FROM review_cards WHERE question_id = ?", (q["id"],))
        else:
            conn.execute("DELETE FROM questions WHERE id = ?", (q["id"],))
    conn.commit()
    folder = s.uploads_dir / str(course_id)
    for f in [folder / f"{document_id}_{d['filename']}", *(folder / "renders").glob(f"{document_id}_*")]:
        f.unlink(missing_ok=True)


@app.get("/api/documents/{document_id}/pages/{page}")
def get_page(document_id: int, page: int, conn=Depends(get_conn), user=User):
    _document(conn, document_id, user)
    row = conn.execute(
        """SELECT d.filename, c.page, c.text FROM chunks c JOIN documents d ON d.id = c.document_id
           WHERE c.document_id = ? AND c.page = ?""",
        (document_id, page),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Page not found")
    return dict(row)


@app.get("/api/documents/{document_id}/pages/{page}/image")
def page_image(document_id: int, page: int, conn=Depends(get_conn), s: Settings = Depends(get_settings), user=User):
    """The slide/page as a PNG (PDF materials only), rendered once and cached next to the upload."""
    d = _document(conn, document_id, user)
    if d["kind"] != "pdf" or not 1 <= page <= d["page_count"]:
        raise HTTPException(404, "No image for this page")
    folder = s.uploads_dir / str(d["course_id"])
    cache = folder / "renders" / f"{document_id}_{page}_v2.png"  # v2: renders before the pdfium lock could be blank
    if not cache.exists():
        src = folder / f"{document_id}_{d['filename']}"
        if not src.exists():
            raise HTTPException(404, "Original file not found")
        from .pdf import open_pdf

        with open_pdf(str(src)) as doc:
            img = doc[page - 1].render(scale=1.5).to_pil()
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(f".{threading.get_ident()}.tmp")
        img.save(tmp, "PNG", optimize=True)
        tmp.replace(cache)  # atomic, so a parallel request never reads a half-written file
    return FileResponse(cache, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@app.patch("/api/courses/{course_id}")
def rename_course(course_id: int, body: CourseIn, conn=Depends(get_conn), user=User):
    _course(conn, course_id, user)
    conn.execute("UPDATE courses SET name = ? WHERE id = ?", (body.name.strip(), course_id))
    conn.commit()
    return dict(_course(conn, course_id, user))


@app.post("/api/courses/{course_id}/ask")
def ask(course_id: int, body: AskIn, conn=Depends(get_conn), llm: LLM = Depends(get_llm), user=User):
    _course(conn, course_id, user)
    wanted = tools.detect(body.question)  # "make flashcards on B+ trees" -> the flashcard tool, not an answer
    if wanted:
        return _make_tool(conn, llm, course_id, wanted[0], wanted[1], body.question, user)
    history = _recent_chat(conn, course_id)
    hits = _find_sources(conn, course_id, body.question, _with_context(body.question, history))
    me = learner.profile(conn, user["id"])
    result = _llm_call(study.answer_question, llm, body.question, hits, "", None, history, learner.answer_prompt(me))
    result["suggestions"] = learner.rank_suggestions(result.get("suggestions", []), me)
    return _save_chat(conn, course_id, body.question, [], result, [])


def _find_sources(conn: db.Conn, course_id: int, question: str, search_text: str) -> list:
    if retrieval.is_broad(question):
        hits = retrieval.search_broad(conn, course_id, search_text)
    else:
        hits = retrieval.search(conn, course_id, search_text, k=8)
    figures.mark_figures(conn, get_settings().uploads_dir, hits)
    return hits


def _recent_chat(conn: db.Conn, course_id: int, n: int = 4) -> list[tuple[str, str]]:
    rows = conn.execute("SELECT question, answer FROM chat_messages WHERE course_id = ? ORDER BY id DESC LIMIT ?",
                        (course_id, n)).fetchall()
    return [(r["question"], r["answer"]) for r in reversed(rows)]


def _with_context(question: str, history: list[tuple[str, str]]) -> str:
    """Short follow-ups ("why?", "explain the second step") search with the previous question too."""
    if history and len(question.split()) < 8:
        return f"{question} {history[-1][0]}"
    return question


def _save_chat(conn: db.Conn, course_id: int, question: str, files: list[str], result: dict,
               notes: list[str], item: dict | None = None) -> dict:
    cur = conn.execute(
        """INSERT INTO chat_messages (course_id, question, attachments_json, answer, citations_json, notes_json,
                                     visuals_json, suggestions_json, item_id, steps_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (course_id, question, json.dumps(files), result["answer"], json.dumps(result["citations"]), json.dumps(notes),
         json.dumps(result.get("visuals", [])), json.dumps(result.get("suggestions", [])),
         item["id"] if item else None, json.dumps(result.get("steps", []))),
    )
    conn.commit()
    out = {**result, "notes": notes, "id": cur.lastrowid, "question": question, "attachments": files}
    if item:
        out["item"] = {"id": item["id"], "kind": item["kind"], "title": item["title"]}
    return out


class ToolIn(BaseModel):
    kind: Literal["flashcards", "cheatsheet", "exam", "conceptmap"]
    topic: str = Field(default="", max_length=200)


def _make_tool(conn: db.Conn, llm: LLM, course_id: int, kind: str, topic: str, request: str, user) -> dict:
    me = learner.profile(conn, user["id"])
    try:
        item = _llm_call(tools.create, conn, llm, course_id, kind, topic.strip(), learner.tool_prompt(me, kind))
    except LookupError as e:
        raise HTTPException(400, str(e))
    except ValueError as e:
        raise HTTPException(502, str(e))
    nxt = {"flashcards": "Quiz me on", "cheatsheet": "Quiz me on", "conceptmap": "Quiz me on", "exam": "Quiz me on"}
    about = topic.strip() or "this material"
    suggestions = [s for s in [
        {"text": f"Make a cheat sheet on {about}", "kind": "other"} if kind != "cheatsheet" else None,
        {"text": f"Make a mock exam on {about}", "kind": "other"} if kind != "exam" else None,
        {"text": f"{nxt[kind]} {about}", "kind": "quiz", "topic": topic.strip()} if topic.strip() else None,
    ] if s][:3]
    result = {"answer": tools.summary(item), "citations": [], "visuals": [],
              "suggestions": learner.rank_suggestions(suggestions, me)}
    return _save_chat(conn, course_id, request, [], result, [], item)


@app.post("/api/courses/{course_id}/tools")
def make_tool(course_id: int, body: ToolIn, conn=Depends(get_conn), llm: LLM = Depends(get_llm), user=User):
    """The chat's Create menu: flashcards, cheat sheet, mock exam or concept map, optionally on a topic."""
    _course(conn, course_id, user)
    label = tools.LABEL[body.kind].lower()
    request = f"Create a {label}" + (f" on {body.topic.strip()}" if body.topic.strip() else "")
    if body.kind == "flashcards":
        request = "Create flashcards" + (f" on {body.topic.strip()}" if body.topic.strip() else "")
    return _make_tool(conn, llm, course_id, body.kind, body.topic, request, user)


def _item(conn: db.Conn, item_id: int, user) -> db.Row:
    row = conn.execute("""SELECT i.* FROM study_items i JOIN courses c ON c.id = i.course_id
                          WHERE i.id = ? AND c.user_id = ?""", (item_id, user["id"])).fetchone()
    if not row:
        raise HTTPException(404, "Not found")
    return row


def _item_out(conn: db.Conn, row: db.Row) -> dict:
    content = json.loads(row["content_json"])
    out = {"id": row["id"], "course_id": row["course_id"], "kind": row["kind"], "title": row["title"],
           "topic": row["topic"], "created_at": row["created_at"], **content}
    if row["kind"] == "exam":
        out["questions"] = tools.exam_view(conn, content, _question_out)
    return out


@app.get("/api/courses/{course_id}/study-items")
def list_study_items(course_id: int, conn=Depends(get_conn), user=User):
    _course(conn, course_id, user)
    return [{"id": r["id"], "kind": r["kind"], "title": r["title"], "topic": r["topic"], "created_at": r["created_at"]}
            for r in conn.execute("SELECT * FROM study_items WHERE course_id = ? ORDER BY id DESC", (course_id,))]


@app.get("/api/study-items/{item_id}")
def get_study_item(item_id: int, conn=Depends(get_conn), user=User):
    return _item_out(conn, _item(conn, item_id, user))


@app.delete("/api/study-items/{item_id}", status_code=204)
def delete_study_item(item_id: int, conn=Depends(get_conn), user=User):
    """Remove something made with Create. A flashcard deck takes its cards out of review with it;
    a mock exam's questions stay in Practice (they hold your answers and progress)."""
    row = _item(conn, item_id, user)
    content = json.loads(row["content_json"])
    if row["kind"] == "flashcards":
        ids = [c["id"] for c in content.get("cards", [])]
        conn.executemany("DELETE FROM questions WHERE id = ? AND type = 'flashcard'", [(i,) for i in ids])
    elif row["kind"] == "exam" and content.get("submitted") is None:  # never taken: nothing to keep
        conn.executemany("DELETE FROM questions WHERE id = ?", [(i,) for i in content.get("question_ids", [])])
    conn.execute("UPDATE chat_messages SET item_id = NULL WHERE item_id = ?", (item_id,))
    conn.execute("DELETE FROM study_items WHERE id = ?", (item_id,))
    conn.commit()


class ExamAnswersIn(BaseModel):
    answers: dict[str, str] = Field(max_length=60)


@app.post("/api/study-items/{item_id}/submit")
def submit_exam(item_id: int, body: ExamAnswersIn, conn=Depends(get_conn), llm: LLM = Depends(get_llm), user=User):
    """Hand in a mock exam: multiple choice is marked exactly, written answers by the AI in one batch.
    Every answer is logged and its question joins spaced review."""
    row = _item(conn, item_id, user)
    if row["kind"] != "exam":
        raise HTTPException(400, "Not an exam")
    content = json.loads(row["content_json"])
    if content.get("submitted") is None:
        answers = {k: v[:5000] for k, v in body.answers.items()}
        content["submitted"] = _llm_call(tools.grade_exam, conn, llm, content, answers)
        conn.execute("UPDATE study_items SET content_json = ? WHERE id = ?", (json.dumps(content), item_id))
        conn.commit()
    return _item_out(conn, _item(conn, item_id, user))


@app.get("/api/courses/{course_id}/chat")
def chat_history(course_id: int, conn=Depends(get_conn), user=User):
    """The course's Ask conversation, oldest first."""
    _course(conn, course_id, user)
    rows = conn.execute("SELECT * FROM chat_messages WHERE course_id = ? ORDER BY id", (course_id,)).fetchall()
    items = {r["id"]: {"id": r["id"], "kind": r["kind"], "title": r["title"]}
             for r in conn.execute("SELECT id, kind, title FROM study_items WHERE course_id = ?", (course_id,))}
    return [{"id": r["id"], "question": r["question"], "attachments": json.loads(r["attachments_json"]),
             "answer": r["answer"], "citations": json.loads(r["citations_json"]), "notes": json.loads(r["notes_json"]),
             "visuals": json.loads(r["visuals_json"] or "[]"),
             "suggestions": json.loads(r["suggestions_json"] or "[]"),
             "item": items.get(r["item_id"]),
             "steps": json.loads(r["steps_json"] or "[]"),
             "created_at": r["created_at"]} for r in rows]


@app.get("/api/courses/{course_id}/starters")
def chat_starters(course_id: int, conn=Depends(get_conn), user=User):
    """Suggested first questions, built from the course's lecture names and slide headings (no AI call)."""
    _course(conn, course_id, user)
    return learner.rank_suggestions(suggest.starters(conn, course_id), learner.profile(conn, user["id"]))


class SuggestionEventIn(BaseModel):
    event: Literal["shown", "clicked", "ignored", "typed_own"]
    source: Literal["starter", "followup"]
    kind: str = Field(default="", max_length=20)
    text: str = Field(default="", max_length=2000)
    chat_message_id: int | None = None


class SuggestionEventsIn(BaseModel):
    events: list[SuggestionEventIn] = Field(max_length=20)


@app.post("/api/courses/{course_id}/suggestion-events", status_code=204)
def log_suggestion_events(course_id: int, body: SuggestionEventsIn, conn=Depends(get_conn), user=User):
    _course(conn, course_id, user)
    own = {r[0] for r in conn.execute("SELECT id FROM chat_messages WHERE course_id = ?", (course_id,))}
    if any(e.chat_message_id is not None and e.chat_message_id not in own for e in body.events):
        raise HTTPException(404, "Message not found")  # only this course's own chat messages
    conn.executemany(
        """INSERT INTO suggestion_events (course_id, chat_message_id, source, event, kind, text)
           VALUES (?, ?, ?, ?, ?, ?)""",
        [(course_id, e.chat_message_id, e.source, e.event, e.kind, e.text) for e in body.events])
    conn.commit()


@app.get("/api/courses/{course_id}/suggestion-stats")
def suggestion_stats(course_id: int, conn=Depends(get_conn), user=User):
    """How often each kind of suggestion is tapped vs passed over, and how often the student asks their own."""
    _course(conn, course_id, user)
    rows = conn.execute("""SELECT kind, event, COUNT(*) n FROM suggestion_events WHERE course_id = ?
                           GROUP BY kind, event""", (course_id,)).fetchall()
    by_kind: dict[str, dict[str, int]] = {}
    for r in rows:
        by_kind.setdefault(r["kind"] or "own", {})[r["event"]] = r["n"]
    return by_kind


@app.delete("/api/courses/{course_id}/chat", status_code=204)
def clear_chat(course_id: int, conn=Depends(get_conn), user=User):
    _course(conn, course_id, user)
    conn.execute("DELETE FROM chat_messages WHERE course_id = ?", (course_id,))
    conn.commit()


@app.post("/api/courses/{course_id}/ask-files")
def ask_with_files(course_id: int, question: str = Form(default="", max_length=2000),
                   files: list[UploadFile] = File(default=[]), conn=Depends(get_conn),
                   llm: LLM = Depends(get_llm), s: Settings = Depends(get_settings), user=User):
    """Ask with attachments: a photo of an exam question or figure, a PDF page, slides, a Word doc, notes."""
    _course(conn, course_id, user)
    raw = []
    for f in files:
        data = f.file.read(s.max_upload_mb * 1024 * 1024 + 1)
        if len(data) > s.max_upload_mb * 1024 * 1024:
            raise HTTPException(413, f"{f.filename} is larger than {s.max_upload_mb} MB")
        raw.append((Path(f.filename or "file").name, data))
    try:
        parsed = attachments.parse(raw)
    except attachments.AttachmentError as e:
        raise HTTPException(400, str(e))
    images = parsed.images
    if images and not llm.supports_vision:
        parsed.notes.append("This AI model can't see images, so photos and figures were skipped.")
        images = []
    typed = question.strip()
    if not typed and not parsed.text and not images and not raw:
        raise HTTPException(400, "Type a question or attach a file.")
    if raw and not parsed.text and not images:
        raise HTTPException(400, "None of the attached files could be read. " + " ".join(parsed.notes))
    # Search the course with the typed question plus what the attachments say (e.g. the exam question's text).
    # Photos carry no searchable text, so when the attachments are mostly images the model names the topic first.
    history = _recent_chat(conn, course_id)
    search_text = f"{_with_context(typed, history) if typed else ''}\n{parsed.text[:2000]}"
    if images and len(parsed.text) < 200:
        search_text += " " + _describe_for_search(llm, typed, images)
    hits = _find_sources(conn, course_id, typed, search_text)
    question = typed or "Answer the question shown in the attached file(s). Work it out step by step."
    me = learner.profile(conn, user["id"])
    result = _llm_call(study.answer_question, llm, question, hits, parsed.text, images, history,
                       learner.answer_prompt(me))
    result["suggestions"] = learner.rank_suggestions(result.get("suggestions", []), me)
    return _save_chat(conn, course_id, typed, [name for name, _ in raw], result, parsed.notes)


def _describe_for_search(llm: LLM, question: str, images: list[str]) -> str:
    """Photos carry no text for search, so ask the model for keywords first."""
    try:
        data = llm.json_with_images(
            'TASK: keywords\nReturn JSON {"keywords": "..."} with 5-15 technical keywords naming the topic of the '
            "question and figures in the images (e.g. data structure names, algorithm names, key terms).",
            question or "What is this about?", images[:3], temperature=0)
        return str(data.get("keywords", ""))
    except LLMError:
        return ""


@app.post("/api/courses/{course_id}/questions/generate", status_code=201)
def generate(course_id: int, body: GenerateIn, conn=Depends(get_conn), llm: LLM = Depends(get_llm), user=User):
    _course(conn, course_id, user)
    me = learner.profile(conn, user["id"])
    plan = learner.practice_plan(conn, user["id"], course_id, me)
    k = max(4, body.count)
    if body.topic:
        hits = retrieval.search(conn, course_id, body.topic, k=k)
    else:
        # sample extra pages, then drop agendas/summaries/reading lists: questions should be about the subject
        hits = retrieval.sample(conn, course_id, k=k * 2, document_id=body.document_id)
        hits = ([h for h in hits if not quality.is_admin_page(h.text)] or hits)[:k]
        if plan["focus"] and body.document_id is None:
            # What this student should practise next (a weak concept, or one asked about in chat) leads, mixed
            # with pages from across the course so practice stays interleaved.
            focus = retrieval.search(conn, course_id, plan["focus"][0]["concept"], k=2)
            known = {h.chunk_id for h in focus}
            hits = (focus + [h for h in hits if h.chunk_id not in known])[:k]
    if not hits:
        raise HTTPException(400, "No matching material. Upload documents first, or try a different topic.")
    ids = _llm_call(study.generate_questions, conn, llm, course_id, hits, body.count, True, plan,
                    learner.practice_prompt(plan, me))
    if not ids:
        return []
    rows = conn.execute(f"SELECT * FROM questions WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
    return [_question_out(r, with_answer=False) for r in rows]


@app.get("/api/courses/{course_id}/questions")
def list_questions(course_id: int, answered: bool = True, conn=Depends(get_conn), user=User):
    """Questions you've answered, most recent first, with your latest answer.
    Unanswered ones are hidden by default so this list never spoils practice."""
    _course(conn, course_id, user)
    rows = conn.execute(
        f"""SELECT q.*, a.response AS last_response, a.score AS last_score, a.feedback AS last_feedback,
                   a.created_at AS last_answered, (SELECT count(*) FROM attempts x WHERE x.question_id = q.id) AS n
            FROM questions q
            {'JOIN' if answered else 'LEFT JOIN'} attempts a
              ON a.id = (SELECT max(id) FROM attempts WHERE question_id = q.id)
            WHERE q.course_id = ?
            ORDER BY coalesce(a.id, 0) DESC, q.id DESC""",
        (course_id,),
    ).fetchall()
    out = []
    for r in rows:
        q = _question_out(r, with_answer=True)
        if r["last_answered"]:
            q["last_attempt"] = {"response": r["last_response"], "score": r["last_score"],
                                 "feedback": r["last_feedback"], "at": r["last_answered"], "attempts": r["n"]}
        out.append(q)
    return out


@app.get("/api/courses/{course_id}/review")
def due_for_review(course_id: int, limit: int = 20, concept: str | None = None, drill: bool = False,
                   conn=Depends(get_conn), user=User):
    """Questions due now (FSRS), oldest due first. Answers are hidden until attempted.
    With a concept, only that concept; drill=true also includes questions not yet due (focused practice)."""
    _course(conn, course_id, user)
    sql = "SELECT q.* FROM questions q JOIN review_cards r ON r.question_id = q.id WHERE q.course_id = ?"
    args: list = [course_id]
    if concept:
        sql += " AND q.concept = ?"
        args.append(concept)
    if not drill:
        sql += " AND r.due <= ?"
        args.append(datetime.now(timezone.utc).isoformat())
    sql += " ORDER BY r.due LIMIT ?"
    args.append(limit)
    # A question missed last time is not asked again as is: the app swaps it for a new one on the same concept.
    return [_question_out(r, with_answer=False) | {"needs_variant": study.needs_retry(conn, r["id"])}
            for r in conn.execute(sql, args).fetchall()]


@app.get("/api/courses/{course_id}/mastery")
def mastery(course_id: int, conn=Depends(get_conn), user=User):
    """Per-concept mastery, weakest first. Concepts never practised come last."""
    _course(conn, course_id, user)
    return study.concept_mastery(conn, course_id)


@app.post("/api/questions/{question_id}/attempt")
def attempt(question_id: int, body: AttemptIn, conn=Depends(get_conn), llm: LLM = Depends(get_llm), user=User):
    q = _question(conn, question_id, user)
    if q["type"] == "flashcard":  # flip cards are rated by the student, not graded by the AI
        rating = study.Rating[(body.self_rating or "good").capitalize()]
        score = {study.Rating.Again: 0.0, study.Rating.Hard: 0.5}.get(rating, 1.0)
        next_due = study.schedule(conn, question_id, rating)
        conn.execute("INSERT INTO attempts (question_id, response, score, correct, feedback, rating) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (question_id, body.response, score, int(score >= 0.9), "", int(rating)))
        conn.commit()
        return {"score": score, "correct": score >= 0.9, "feedback": "", "rating": rating.name.lower(),
                "next_due": next_due, **_question_out(q, with_answer=True)}
    cites = json.loads(q["citations_json"])
    source_text = "\n\n".join(
        r["text"] for c in cites
        for r in conn.execute("SELECT text FROM chunks WHERE document_id = ? AND page = ?",
                              (c["document_id"], c["page"]))
    )
    score, feedback = _llm_call(study.grade, llm, q, body.response, source_text,
                                learner.grade_prompt(learner.profile(conn, user["id"])))
    rating = (study.Rating[body.self_rating.capitalize()] if body.self_rating else study.rating_for(score))
    next_due = study.schedule(conn, question_id, rating)
    conn.execute(
        "INSERT INTO attempts (question_id, response, score, correct, feedback, rating) VALUES (?, ?, ?, ?, ?, ?)",
        (question_id, body.response, score, int(score >= 0.9), feedback, int(rating)),
    )
    conn.commit()
    return {"score": score, "correct": score >= 0.9, "feedback": feedback, "rating": rating.name.lower(),
            "next_due": next_due, **_question_out(q, with_answer=True)}


@app.post("/api/questions/{question_id}/retry", status_code=201)
def retry(question_id: int, conn=Depends(get_conn), llm: LLM = Depends(get_llm), user=User):
    """After a miss: write a different question on the same concept and give it the missed one's place in review,
    so the retest checks the idea rather than memory of that one question."""
    q = _question(conn, question_id, user)
    if not study.needs_retry(conn, question_id):
        raise HTTPException(409, "This question was not missed, or it already has a retry.")
    me = learner.profile(conn, user["id"])
    plan = learner.practice_plan(conn, user["id"], q["course_id"], me)
    if q["difficulty"]:  # the retest checks the idea at the level it was missed at
        plan = plan | {"level": q["difficulty"], "level_label": learner.LEVELS[q["difficulty"]]}
    new_id = _llm_call(study.retry_question, conn, llm, question_id, learner.practice_prompt(plan, me))
    if not new_id:
        raise HTTPException(502, "The AI didn't return a usable new question. Try again in a moment.")
    row = conn.execute("SELECT * FROM questions WHERE id = ?", (new_id,)).fetchone()
    return _question_out(row, with_answer=False) | {"retry_of": question_id}


@app.post("/api/questions/{question_id}/flag")
def flag(question_id: int, conn=Depends(get_conn), user=User):
    """The student thinks the answer key is wrong. Kept for review, never silently deleted."""
    _question(conn, question_id, user)
    conn.execute("UPDATE questions SET flagged = 1 WHERE id = ?", (question_id,))
    conn.commit()
    return {"ok": True}


# ---------- exam preparation (plan.py) ----------

class ExamDateIn(BaseModel):
    exam_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


@app.put("/api/courses/{course_id}/exam-date")
def set_exam_date(course_id: int, body: ExamDateIn, conn=Depends(get_conn), user=User):
    """When the exam is (or None to clear it). Study now gets longer and retests sooner as it gets close."""
    _course(conn, course_id, user)
    if body.exam_date and plan.days_left(body.exam_date) is None:
        raise HTTPException(400, "Not a valid date.")
    conn.execute("UPDATE courses SET exam_date = ? WHERE id = ?", (body.exam_date, course_id))
    conn.commit()
    return {"exam_date": body.exam_date, "days_left": plan.days_left(body.exam_date)}


def _diagnostic_out(conn: db.Conn, course_id: int) -> dict | None:
    d = plan.diagnostic_summary(conn, course_id)
    if d is None:
        return None
    ids = d["remaining"]
    rows = {r["id"]: r for r in conn.execute(
        f"SELECT * FROM questions WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
    return d | {"questions": [_question_out(rows[i], with_answer=False) for i in ids if i in rows]}


@app.get("/api/courses/{course_id}/diagnostic")
def get_diagnostic(course_id: int, conn=Depends(get_conn), user=User):
    """The latest diagnostic: questions still to answer and results by topic, or null if none was taken."""
    _course(conn, course_id, user)
    return _diagnostic_out(conn, course_id)


@app.post("/api/courses/{course_id}/diagnostic", status_code=201)
def start_diagnostic(course_id: int, conn=Depends(get_conn), llm: LLM = Depends(get_llm), user=User):
    """Find my weak spots: about 10 quick questions, one from each part of the course. An unfinished diagnostic is
    continued rather than replaced; a finished one can be taken again (with new questions)."""
    _course(conn, course_id, user)
    current = plan.diagnostic_summary(conn, course_id)
    if current and not current["finished"]:
        return _diagnostic_out(conn, course_id)
    if not conn.execute("SELECT 1 FROM chunks WHERE course_id = ? LIMIT 1", (course_id,)).fetchone():
        raise HTTPException(400, "Upload your course materials first.")
    if not _llm_call(plan.make_diagnostic, conn, llm, course_id):
        raise HTTPException(502, "The AI didn't return usable questions. Try again in a moment.")
    return _diagnostic_out(conn, course_id)


@app.post("/api/courses/{course_id}/study-now")
def study_now(course_id: int, conn=Depends(get_conn), llm: LLM = Depends(get_llm), user=User):
    """One mixed session: due reviews, weak concepts, and fresh retests of concepts that have rested, interleaved."""
    c = _course(conn, course_id, user)
    out = plan.study_now(conn, llm, user["id"], course_id, c["exam_date"])
    out["items"] = [_question_out(p["row"], with_answer=False)
                    | {"reason": p["reason"], "needs_variant": study.needs_retry(conn, p["row"]["id"])}
                    for p in out["items"]]
    return out


@app.get("/api/courses/{course_id}/readiness")
def readiness(course_id: int, conn=Depends(get_conn), user=User):
    """Exam readiness now and per day over the last month, the exam countdown, and the diagnostic baseline."""
    c = _course(conn, course_id, user)
    return plan.readiness(conn, course_id, c["exam_date"])


# ---------- how you learn (learner.py) ----------

class LearnerIn(BaseModel):
    enabled: bool | None = None
    overrides: dict[str, str | None] | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=600)


def _learner_out(conn: db.Conn, user) -> dict:
    me = learner.profile(conn, user["id"])
    courses = conn.execute("SELECT id, name FROM courses WHERE user_id = ? ORDER BY created_at DESC, id DESC",
                           (user["id"],)).fetchall()
    plans = [{"course_id": c["id"], "name": c["name"], "plan": learner.practice_plan(conn, user["id"], c["id"], me)}
             for c in courses]
    # Exactly what the tutor is given, so the student can see there is nothing hidden.
    preview = {"chat": learner.answer_prompt(me), "feedback": learner.grade_prompt(me),
               "practice": learner.practice_prompt(plans[0]["plan"], me) if plans else ""}
    return me | {"courses": plans, "prompt_preview": preview, "kind_labels": learner.KIND_LABEL}


@app.get("/api/learner-profile")
def get_learner_profile(conn=Depends(get_conn), user=User):
    """How the tutor thinks you learn, why, what it changes, and exactly what it tells the AI."""
    return _learner_out(conn, user)


@app.patch("/api/learner-profile")
def update_learner_profile(body: LearnerIn, conn=Depends(get_conn), user=User):
    """Correct a trait (or set it back to "auto"), add notes in your own words, or turn personalization off."""
    try:
        learner.save(conn, user["id"], enabled=body.enabled, overrides=body.overrides, notes=body.notes)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _learner_out(conn, user)


@app.post("/api/learner-profile/reset")
def reset_learner_profile(conn=Depends(get_conn), user=User):
    """Start fresh: forget what was learned from your activity so far (your chats, answers and study tools stay;
    your own settings and notes stay too)."""
    learner.save(conn, user["id"], reset=True)
    return _learner_out(conn, user)


class LearningEventIn(BaseModel):
    kind: Literal["feedback", "steps", "figure_open", "item_open", "item_export", "item_copy"]
    detail: str = Field(default="", max_length=60)
    chat_message_id: int | None = None


class LearningEventsIn(BaseModel):
    events: list[LearningEventIn] = Field(max_length=20)


FEEDBACK = {"helpful", "unhelpful", "too_long", "too_short", "more_examples", "simpler"}


@app.post("/api/courses/{course_id}/learning-events", status_code=204)
def log_learning_events(course_id: int, body: LearningEventsIn, conn=Depends(get_conn), user=User):
    """What you do that says something about how you learn: answer feedback, step-by-step reveals, slides
    enlarged, study tools opened or exported."""
    _course(conn, course_id, user)
    own = {r[0] for r in conn.execute("SELECT id FROM chat_messages WHERE course_id = ?", (course_id,))}
    for e in body.events:
        if e.chat_message_id is not None and e.chat_message_id not in own:
            raise HTTPException(404, "Message not found")
        if e.kind == "feedback" and e.detail not in FEEDBACK:
            raise HTTPException(400, "Unknown feedback")
        if e.kind == "steps" and e.detail not in ("next", "all"):
            raise HTTPException(400, "Unknown step event")
    learner.log_events(conn, user["id"], course_id, [e.model_dump() for e in body.events])


@app.get("/api/courses/{course_id}/practice-plan")
def practice_plan(course_id: int, conn=Depends(get_conn), user=User):
    """The difficulty, question mix and focus the next practice questions are written with, and why."""
    _course(conn, course_id, user)
    return learner.practice_plan(conn, user["id"], course_id)


# Serve the built web app from the same server when it's present (single-service deploy).
# Unknown non-API paths fall back to index.html so client-side routes like /courses/1/practice work on reload.
_static = Path(__file__).resolve().parent.parent / "static"
if _static.is_dir():
    app.mount("/assets", StaticFiles(directory=_static / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        f = (_static / path).resolve()
        if path and f.is_file() and f.is_relative_to(_static.resolve()):
            return FileResponse(f)
        return FileResponse(_static / "index.html")
