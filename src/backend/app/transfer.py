"""Bring the local SQLite data (data/studyai.db) into Postgres, keeping every id, so uploaded files
(stored as uploads/<course id>/<document id>_<name>) and citations still line up.

Runs by itself the first time the server starts on an empty Postgres database, or by hand:
    python -m app.transfer [path/to/studyai.db]
Courses made before accounts have no owner; give them to your account with python -m app.claim.
"""
import sqlite3
import sys
from pathlib import Path

from . import db

# Parents before children, so foreign keys are satisfied as rows arrive.
TABLES = ["users", "oauth_identities", "courses", "documents", "chunks", "questions", "study_items",
          "review_cards", "chat_messages", "suggestion_events", "attempts", "learner_profiles", "learning_events",
          "diagnostics", "ai_usage"]


def _has_data(pg: db.Conn) -> bool:
    return bool(pg.execute("SELECT EXISTS (SELECT 1 FROM courses) OR EXISTS (SELECT 1 FROM users)").fetchone()[0])


def import_local_data(sqlite_path: Path, pg_url: str, force: bool = False) -> dict[str, int]:
    """Copy every table. Does nothing (returns {}) when there's no SQLite file or Postgres already has data."""
    sqlite_path = Path(sqlite_path)
    if not sqlite_path.is_file():
        return {}
    db.init_db(sqlite_path)  # bring an old local database up to the current columns first
    db.init_db(pg_url)
    src = sqlite3.connect(sqlite_path)
    src.row_factory = sqlite3.Row
    counts: dict[str, int] = {}
    with db.closing(db.connect(pg_url)) as pg:
        if _has_data(pg) and not force:
            src.close()
            return {}
        src_tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table in TABLES:
            if table not in src_tables:
                continue
            pg_cols = [r[0] for r in pg.execute(
                """SELECT column_name FROM information_schema.columns
                   WHERE table_name = ? AND is_generated = 'NEVER' ORDER BY ordinal_position""", (table,))]
            cols = [c for c in (r[1] for r in src.execute(f"PRAGMA table_info({table})")) if c in pg_cols]
            rows = [tuple(r) for r in src.execute(f"SELECT {', '.join(cols)} FROM {table}")]
            for fk, parent in PARENTS.get(table, []):  # leftovers whose parent is gone would break a foreign key
                rows = _with_parent(pg, rows, cols, fk, parent)
            if rows:
                pg.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
                               "ON CONFLICT DO NOTHING", rows)
            counts[table] = len(rows)
            if table in db.ID_TABLES:  # new rows continue after the imported ids
                pg.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                           f"(SELECT coalesce(max(id), 0) + 1 FROM {table}), false)")
        pg.commit()
    src.close()
    if any(counts.values()):
        print(f"Copied local data from {sqlite_path} into Postgres: "
              + ", ".join(f"{n} {t}" for t, n in counts.items() if n))
    return counts


PARENTS = {
    "oauth_identities": [("user_id", "users")], "courses": [("user_id", "users")],
    "documents": [("course_id", "courses")], "chunks": [("document_id", "documents")],
    "questions": [("course_id", "courses")], "study_items": [("course_id", "courses")],
    "review_cards": [("question_id", "questions")], "chat_messages": [("course_id", "courses")],
    "suggestion_events": [("course_id", "courses")], "attempts": [("question_id", "questions")],
    "learner_profiles": [("user_id", "users")], "learning_events": [("user_id", "users"), ("course_id", "courses")],
    "diagnostics": [("course_id", "courses")],
}


def _with_parent(pg: db.Conn, rows: list[tuple], cols: list[str], fk: str, parent: str) -> list[tuple]:
    if fk not in cols:
        return rows
    have = {r[0] for r in pg.execute(f"SELECT id FROM {parent}")}
    i = cols.index(fk)
    return [r for r in rows if r[i] is None or r[i] in have]


if __name__ == "__main__":
    from .config import get_settings

    s = get_settings()
    if not db.is_postgres(s.db_target):
        sys.exit("Set DATABASE_URL to your Postgres database first (see README).")
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else s.db_path
    if not path.is_file():
        sys.exit(f"No local database at {path}")
    if not import_local_data(path, s.db_target):
        print("Nothing copied: Postgres already has data (or the local database is empty).")
