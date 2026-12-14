"""Your data: download everything StudyAI holds about you, or delete your account and all of it."""
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from . import auth, db
from .config import Settings, get_settings

router = APIRouter(prefix="/api/auth/me", tags=["account"])

# What a course holds, table by table, and how to find this course's rows in it.
COURSE_TABLES = {
    "documents": "SELECT * FROM documents WHERE course_id = ? ORDER BY id",
    "questions": "SELECT * FROM questions WHERE course_id = ? ORDER BY id",
    "attempts": """SELECT a.* FROM attempts a JOIN questions q ON q.id = a.question_id
                   WHERE q.course_id = ? ORDER BY a.id""",
    "review_cards": """SELECT r.* FROM review_cards r JOIN questions q ON q.id = r.question_id
                       WHERE q.course_id = ? ORDER BY r.question_id""",
    "study_items": "SELECT * FROM study_items WHERE course_id = ? ORDER BY id",
    "chat_messages": "SELECT * FROM chat_messages WHERE course_id = ? ORDER BY id",
    "suggestion_events": "SELECT * FROM suggestion_events WHERE course_id = ? ORDER BY id",
    "diagnostics": "SELECT * FROM diagnostics WHERE course_id = ? ORDER BY id",
}
JSON_COLUMNS = re.compile(r"_json$")


def _rows(conn: db.Conn, sql: str, args: tuple) -> list[dict]:
    out = []
    for r in conn.execute(sql, args).fetchall():
        row = {}
        for k in r.keys():
            v = r[k]
            if JSON_COLUMNS.search(k) and isinstance(v, str):
                try:
                    k, v = k[:-5], json.loads(v)
                except ValueError:
                    pass
            row[k] = v
        out.append(row)
    return out


def _safe(name: str) -> str:
    return re.sub(r"[^\w.\- ]+", "_", name).strip()[:80] or "course"


@router.get("/export")
def export(user=Depends(auth.current_user), conn: db.Conn = Depends(auth.get_db),
           s: Settings = Depends(get_settings)):
    """A ZIP of everything: your account details, and for each course its uploaded files, questions, answers,
    review schedule, chat history and study tools, as JSON a person or another program can read."""
    account = {k: user[k] for k in ("id", "email", "name", "avatar_url", "created_at") if k in user.keys()}
    account["sign_in_methods"] = (["password"] if user["password_hash"] else []) + [
        r["provider"] for r in conn.execute("SELECT provider FROM oauth_identities WHERE user_id = ?", (user["id"],))]
    courses = conn.execute("SELECT * FROM courses WHERE user_id = ? ORDER BY id", (user["id"],)).fetchall()

    tmp = tempfile.NamedTemporaryFile(prefix="studyai-export-", suffix=".zip", delete=False)
    tmp.close()
    with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("account.json", json.dumps(account, indent=2))
        from . import learner

        z.writestr("learning-profile.json", json.dumps({
            "profile": learner.profile(conn, user["id"]),
            "events": _rows(conn, "SELECT * FROM learning_events WHERE user_id = ? ORDER BY id", (user["id"],)),
        }, indent=2, default=str))
        z.writestr("ai-usage.json", json.dumps(
            _rows(conn, "SELECT day, calls FROM ai_usage WHERE user_id = ? ORDER BY day", (user["id"],)), indent=2))
        for c in courses:
            folder = f"courses/{c['id']} {_safe(c['name'])}"
            data = {"id": c["id"], "name": c["name"], "created_at": c["created_at"], "exam_date": c["exam_date"]}
            data |= {table: _rows(conn, sql, (c["id"],)) for table, sql in COURSE_TABLES.items()}
            z.writestr(f"{folder}/course.json", json.dumps(data, indent=2, default=str))
            for d in data["documents"]:
                src = s.uploads_dir / str(c["id"]) / f"{d['id']}_{d['filename']}"
                if src.is_file():
                    z.write(src, f"{folder}/files/{d['id']}_{d['filename']}")
        z.writestr("README.txt",
                   "Your StudyAI data.\n\naccount.json: your account.\nlearning-profile.json: how the tutor thinks you "
                   "learn, your own settings for it, and the signals it learned from.\nai-usage.json: how many AI requests you made each day (for the daily limit).\ncourses/<id> <name>/course.json: the course's "
                   "documents, questions (with answer keys), your answers (attempts), review schedule, chat and "
                   "study tools.\ncourses/<id> <name>/files/: the files you uploaded, as you uploaded them.\n")
    return FileResponse(tmp.name, media_type="application/zip", filename="studyai-export.zip",
                        background=BackgroundTask(Path(tmp.name).unlink, missing_ok=True))


def delete_user_data(conn: db.Conn, uploads_dir: Path, user_id: int) -> None:
    """Remove a user and everything they own: courses (and so every document, question, answer, chat and
    review card in them), sign-in methods, sessions, email links, their learning profile and its signals, their AI usage counts, and the
    uploaded files on disk."""
    course_ids = [r["id"] for r in conn.execute("SELECT id FROM courses WHERE user_id = ?", (user_id,))]
    for cid in course_ids:
        conn.execute("DELETE FROM chunks WHERE course_id = ?", (cid,))  # also clears the search index
    conn.execute("DELETE FROM courses WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM learning_events WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM learner_profiles WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM ai_usage WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))  # sessions, identities and email links cascade
    conn.commit()
    for cid in course_ids:
        shutil.rmtree(uploads_dir / str(cid), ignore_errors=True)


class DeleteIn(BaseModel):
    password: str = Field(default="", max_length=200)
    confirm_email: str = Field(default="", max_length=254)


@router.post("/delete", status_code=204)
def delete_account(body: DeleteIn, request: Request, response: Response, user=Depends(auth.current_user),
                   conn: db.Conn = Depends(auth.get_db), s: Settings = Depends(get_settings)):
    """Delete your account and everything in it. Cannot be undone. Accounts with a password confirm with it;
    Google/GitHub-only accounts type their email. A guest can delete its data without either."""
    if not user["is_guest"]:
        if user["password_hash"]:
            if not auth.check_password(body.password, user["password_hash"]):
                raise HTTPException(401, "Password is wrong.")
        elif body.confirm_email.strip().lower() != user["email"]:
            raise HTTPException(400, "Type your email address to confirm.")
    delete_user_data(conn, s.uploads_dir, user["id"])
    response.delete_cookie(auth.COOKIE, path="/")
