"""Storage. SQLite by default (one file, no server: easy to run locally), or Postgres when DATABASE_URL is set
(for hosting many users). The app's SQL is written once, in a dialect both understand; `Conn` smooths over the
few differences (placeholders, new-row ids, full-text search lives in retrieval.py)."""
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA foreign_keys = ON;

-- Accounts. A user signs in with email + password, Google or GitHub (or several, linked by email).
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,       -- lower-cased
    name TEXT NOT NULL DEFAULT '',
    avatar_url TEXT NOT NULL DEFAULT '',
    password_hash TEXT,               -- NULL for accounts that only use Google/GitHub
    is_guest INTEGER NOT NULL DEFAULT 0,  -- 1 = a browser using StudyAI before signing up (placeholder email)
    email_verified INTEGER NOT NULL DEFAULT 0,  -- 1 = proven: Google/GitHub said so, or they opened a link we emailed
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS oauth_identities (
    provider TEXT NOT NULL,           -- 'google' or 'github'
    subject TEXT NOT NULL,            -- the provider's id for the person
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (provider, subject)
);

-- Signed-in devices. Only a hash of the token is stored.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- One-time links sent by email: confirm an address ('verify') or set a new password ('reset').
-- Only a hash of the token is stored, like sessions.
CREATE TABLE IF NOT EXISTS email_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL CHECK (purpose IN ('verify', 'reset')),
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Everything else (materials, questions, answers, review schedule, chat, suggestion log) belongs to a course,
-- and a course belongs to a user. NULL owner = data from before accounts, hidden until claimed (app/claim.py).
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    profile_json TEXT,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS courses_user ON courses(user_id);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    kind TEXT NOT NULL,
    page_count INTEGER NOT NULL DEFAULT 0,
    empty_pages INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- One chunk per page/slide so every citation points at a real page.
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    course_id INTEGER NOT NULL,
    page INTEGER NOT NULL,
    text TEXT NOT NULL,
    figure INTEGER,
    title TEXT NOT NULL DEFAULT ''   -- the slide/page heading, weighted higher in search
);

-- Full-text index (BM25 ranking) used for retrieval. Zero extra services or model downloads.
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    title, text, content='chunks', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, title, text) VALUES (new.id, new.title, new.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, title, text) VALUES ('delete', old.id, old.title, old.text);
END;

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    type TEXT NOT NULL CHECK (type IN ('mcq', 'short', 'application', 'flashcard')),
    prompt TEXT NOT NULL,
    options_json TEXT,            -- MCQ choices
    answer TEXT NOT NULL,         -- answer key
    explanation TEXT NOT NULL DEFAULT '',
    concept TEXT NOT NULL DEFAULT '',
    skill TEXT NOT NULL DEFAULT '',   -- 'knowledge' or 'application'
    citations_json TEXT NOT NULL, -- [{document_id, filename, page}]
    confidence REAL NOT NULL DEFAULT 1.0,
    flagged INTEGER NOT NULL DEFAULT 0,  -- low confidence or reported wrong by the user
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Things made with the chat's Create menu: flashcard decks, cheat sheets, mock exams, concept maps.
CREATE TABLE IF NOT EXISTS study_items (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('flashcards', 'cheatsheet', 'exam', 'conceptmap')),
    title TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    content_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- FSRS spaced-repetition state, one card per question.
CREATE TABLE IF NOT EXISTS review_cards (
    question_id INTEGER PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
    card_json TEXT NOT NULL,
    due TEXT NOT NULL
);

-- Chat (Ask) history per course, so a study session survives tab switches and reloads.
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',  -- file names only
    answer TEXT NOT NULL,
    citations_json TEXT NOT NULL DEFAULT '[]',
    notes_json TEXT NOT NULL DEFAULT '[]',
    visuals_json TEXT NOT NULL DEFAULT '[]',     -- slides worth showing next to the answer
    suggestions_json TEXT NOT NULL DEFAULT '[]', -- next-step prompts offered after this answer
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- How the student uses suggested prompts: which were shown, tapped, passed over, or replaced by their own
-- question. A signal for later milestones (how this student likes to learn).
CREATE TABLE IF NOT EXISTS suggestion_events (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    chat_message_id INTEGER,          -- the answer the suggestion followed; NULL for starters
    source TEXT NOT NULL,             -- 'starter' or 'followup'
    event TEXT NOT NULL CHECK (event IN ('shown', 'clicked', 'ignored', 'typed_own')),
    kind TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',    -- the suggestion, or for typed_own the student's own question
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Every answer is logged from day one: later milestones (mastery, strategy
-- experiments) need this history.
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    response TEXT NOT NULL,
    score REAL NOT NULL,
    correct INTEGER NOT NULL,
    feedback TEXT NOT NULL DEFAULT '',
    rating INTEGER NOT NULL,
    strategy TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- How each student learns (app/learner.py). One row per user: their own corrections, notes and on/off switch.
-- What the tutor has learned is worked out from their activity each time, never pooled across users.
CREATE TABLE IF NOT EXISTS learner_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL DEFAULT 1,             -- 0 = the student turned personalization off
    overrides_json TEXT NOT NULL DEFAULT '{}',      -- traits the student set themselves: {"depth": "brief"}
    notes TEXT NOT NULL DEFAULT '',                 -- "things the tutor should know about me", in their words
    reset_at TEXT,                                  -- "start fresh": activity before this is not learned from
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Signals the app doesn't otherwise keep: answer feedback (too long, more examples...), step-by-step reveals,
-- slides enlarged, study tools opened or exported.
CREATE TABLE IF NOT EXISTS learning_events (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    course_id INTEGER REFERENCES courses(id) ON DELETE CASCADE,
    chat_message_id INTEGER,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS learning_events_user ON learning_events(user_id);

-- The 10-minute diagnostic offered on a new course (app/plan.py): which questions it asked. Results come from attempts.
CREATE TABLE IF NOT EXISTS diagnostics (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    question_ids_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- AI requests per user per UTC day, for the per-user limit (app/usage.py, AI_CALLS_PER_DAY).
CREATE TABLE IF NOT EXISTS ai_usage (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    calls INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);
"""


# Columns added after a table was first created: (table, column, definition).
MIGRATIONS = [
    ("chat_messages", "visuals_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("chunks", "figure", "INTEGER"),  # 1 = page has a diagram/picture, NULL = not checked yet
    ("chunks", "title", "TEXT NOT NULL DEFAULT ''"),
    ("chat_messages", "suggestions_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("courses", "profile_json", "TEXT"),  # the course's field and its application-question styles (cached)
    ("questions", "skill", "TEXT NOT NULL DEFAULT ''"),  # 'knowledge' or 'application'
    ("chat_messages", "item_id", "INTEGER"),  # a study item made from the chat (flashcards, exam...)
    ("courses", "user_id", "INTEGER REFERENCES users(id) ON DELETE CASCADE"),  # accounts
    ("users", "is_guest", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "email_verified", "INTEGER NOT NULL DEFAULT 0"),
    ("chat_messages", "steps_json", "TEXT NOT NULL DEFAULT '[]'"),  # a problem's hint and steps, shown one by one
    ("questions", "difficulty", "INTEGER"),  # 1-5, the level it was written at for this student (learner.py)
    ("courses", "exam_date", "TEXT"),  # YYYY-MM-DD, set by the student; paces Study now (plan.py)
]


def page_title(text: str) -> str:
    """A slide's heading is its first non-empty line; plain documents get their first line too."""
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:150]
    return ""


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _allow_flashcards(conn, existing: set[str]) -> None:
    """Older databases only allowed mcq/short/application questions. SQLite can't change a CHECK constraint,
    so the table is rebuilt (foreign keys off, so answers and review cards pointing at it are kept)."""
    if "questions" not in existing:
        return
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'questions'").fetchone()[0]
    if "flashcard" in sql:
        return
    cols = [r[1] for r in conn.execute("PRAGMA table_info(questions)")]
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    new_sql = sql.replace("'application')", "'application', 'flashcard')").replace(
        "CREATE TABLE questions", "CREATE TABLE questions_new", 1).replace(
        "CREATE TABLE IF NOT EXISTS questions", "CREATE TABLE questions_new", 1)
    conn.executescript(f"""BEGIN;
        {new_sql};
        INSERT INTO questions_new ({', '.join(cols)}) SELECT {', '.join(cols)} FROM questions;
        DROP TABLE questions;
        ALTER TABLE questions_new RENAME TO questions;
        COMMIT;""")
    conn.execute("PRAGMA foreign_keys = ON")


def _init_sqlite(conn: "Conn") -> None:
    existing = _tables(conn)
    for table, column, definition in MIGRATIONS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if table in existing and column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    _allow_flashcards(conn, existing)
    # Older databases indexed only the page text: rebuild the search index with titles.
    rebuild = "chunks_fts" in existing and "title" not in {
        r[1] for r in conn.execute("PRAGMA table_info(chunks_fts)")}
    if rebuild:
        conn.executescript("DROP TRIGGER IF EXISTS chunks_ai; DROP TRIGGER IF EXISTS chunks_ad; "
                           "DROP TABLE chunks_fts;")
        conn.executemany("UPDATE chunks SET title = ? WHERE id = ?",
                         [(page_title(t), i) for i, t in conn.execute("SELECT id, text FROM chunks")])
    conn.executescript(SCHEMA)
    for table, column, definition in MIGRATIONS:  # columns that only exist as migrations
        if column not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    if rebuild:
        conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
    conn.commit()


@contextmanager
def closing(conn):
    try:
        yield conn
    finally:
        conn.close()


# ---------- Postgres ----------

_NOW_PG = "to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD HH24:MI:SS')"  # same text format as SQLite's datetime('now')

# The SQLite schema, translated: identity ids (explicit ids still allowed, so local data imports keep its ids),
# double-precision scores, and a weighted full-text column instead of the FTS5 table.
PG_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS users (
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    avatar_url TEXT NOT NULL DEFAULT '',
    password_hash TEXT,
    is_guest INTEGER NOT NULL DEFAULT 0,
    email_verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE TABLE IF NOT EXISTS oauth_identities (
    provider TEXT NOT NULL,
    subject TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT {_NOW_PG},
    PRIMARY KEY (provider, subject)
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE TABLE IF NOT EXISTS email_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL CHECK (purpose IN ('verify', 'reset')),
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    name TEXT NOT NULL,
    profile_json TEXT,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE INDEX IF NOT EXISTS courses_user ON courses(user_id);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    kind TEXT NOT NULL,
    page_count INTEGER NOT NULL DEFAULT 0,
    empty_pages INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    course_id INTEGER NOT NULL,
    page INTEGER NOT NULL,
    text TEXT NOT NULL,
    figure INTEGER,
    title TEXT NOT NULL DEFAULT '',
    tsv tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('english', title), 'A') || setweight(to_tsvector('english', text), 'B')) STORED
);
CREATE INDEX IF NOT EXISTS chunks_tsv ON chunks USING gin(tsv);
CREATE INDEX IF NOT EXISTS chunks_course ON chunks(course_id);
CREATE INDEX IF NOT EXISTS chunks_doc_page ON chunks(document_id, page);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    type TEXT NOT NULL CHECK (type IN ('mcq', 'short', 'application', 'flashcard')),
    prompt TEXT NOT NULL,
    options_json TEXT,
    answer TEXT NOT NULL,
    explanation TEXT NOT NULL DEFAULT '',
    concept TEXT NOT NULL DEFAULT '',
    skill TEXT NOT NULL DEFAULT '',
    citations_json TEXT NOT NULL,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    flagged INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE INDEX IF NOT EXISTS questions_course ON questions(course_id);
CREATE TABLE IF NOT EXISTS study_items (
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('flashcards', 'cheatsheet', 'exam', 'conceptmap')),
    title TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    content_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE TABLE IF NOT EXISTS review_cards (
    question_id INTEGER PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
    card_json TEXT NOT NULL,
    due TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    answer TEXT NOT NULL,
    citations_json TEXT NOT NULL DEFAULT '[]',
    notes_json TEXT NOT NULL DEFAULT '[]',
    visuals_json TEXT NOT NULL DEFAULT '[]',
    suggestions_json TEXT NOT NULL DEFAULT '[]',
    item_id INTEGER,
    created_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE INDEX IF NOT EXISTS chat_course ON chat_messages(course_id);
CREATE TABLE IF NOT EXISTS suggestion_events (
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    chat_message_id INTEGER,
    source TEXT NOT NULL,
    event TEXT NOT NULL CHECK (event IN ('shown', 'clicked', 'ignored', 'typed_own')),
    kind TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    response TEXT NOT NULL,
    score DOUBLE PRECISION NOT NULL,
    correct INTEGER NOT NULL,
    feedback TEXT NOT NULL DEFAULT '',
    rating INTEGER NOT NULL,
    strategy TEXT,
    created_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE INDEX IF NOT EXISTS attempts_question ON attempts(question_id);
CREATE TABLE IF NOT EXISTS learner_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL DEFAULT 1,
    overrides_json TEXT NOT NULL DEFAULT '{{}}',
    notes TEXT NOT NULL DEFAULT '',
    reset_at TEXT,
    updated_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE TABLE IF NOT EXISTS learning_events (
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    course_id INTEGER REFERENCES courses(id) ON DELETE CASCADE,
    chat_message_id INTEGER,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE INDEX IF NOT EXISTS learning_events_user ON learning_events(user_id);
CREATE TABLE IF NOT EXISTS diagnostics (
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    question_ids_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT {_NOW_PG}
);
CREATE TABLE IF NOT EXISTS ai_usage (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    calls INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);
"""

# Tables whose rows get a generated `id` (an INSERT into them returns it as cursor.lastrowid).
ID_TABLES = {"users", "courses", "documents", "chunks", "questions", "study_items", "chat_messages",
             "suggestion_events", "attempts", "learning_events", "diagnostics"}


def _pg_definition(definition: str) -> str:
    return definition.replace("datetime('now')", _NOW_PG).replace(" REAL", " DOUBLE PRECISION")


def _init_pg(conn: "Conn") -> None:
    conn.execute("SELECT pg_advisory_lock(726301)")  # several workers starting at once don't race
    try:
        for stmt in PG_SCHEMA.split(";"):
            if stmt.strip():
                conn.execute(stmt)
        for table, column, definition in MIGRATIONS:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {_pg_definition(definition)}")
        conn.commit()
    finally:
        conn.execute("SELECT pg_advisory_unlock(726301)")
        conn.commit()


# ---------- one connection type for both ----------

def is_postgres(target: "str | Path") -> bool:
    return isinstance(target, str) and target.startswith(("postgres://", "postgresql://"))


class Row:
    """A result row readable by position or by column name, like sqlite3.Row (so dict(row) works)."""
    __slots__ = ("_values", "_index")

    def __init__(self, values, index: dict[str, int]):
        self._values = tuple(values)
        self._index = index

    def __getitem__(self, key):
        return self._values[self._index[key] if isinstance(key, str) else key]

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def keys(self):
        return list(self._index)

    def __repr__(self):
        return f"Row({dict(zip(self._index, self._values))})"


def _pg_row_factory(cursor):
    index = {c.name: i for i, c in enumerate(cursor.description or [])}
    return lambda values: Row(values, index)


_INSERT = re.compile(r"^\s*INSERT\s+INTO\s+(\w+)", re.I)


def _pg_sql(sql: str) -> str:
    """'?' placeholders become %s (outside quoted strings), literal % is escaped, instr() becomes strpos()."""
    out, quoted = [], False
    for ch in sql:
        if ch == "'":
            quoted = not quoted
        if ch == "?" and not quoted:
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        else:
            out.append(ch)
    return re.sub(r"\binstr\(", "strpos(", "".join(out))


class Cursor:
    def __init__(self, cur, lastrowid=None):
        self._cur = cur
        self.lastrowid = lastrowid if lastrowid is not None else getattr(cur, "lastrowid", None)

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self) -> list:
        return self._cur.fetchall()

    def __iter__(self):
        return iter(self._cur.fetchall())


class Conn:
    """A database connection with sqlite3's interface (execute/executemany/commit, '?' placeholders,
    cursor.lastrowid, rows by name), backed by SQLite or Postgres.

    On Postgres the pooled connection is taken on first use and handed back by idle(), which the app calls before
    every AI request: a chat can wait 10-60 s on the model, and holding a connection that long would let a handful
    of chats use up the whole pool and freeze everyone else, sign-in included. The next query takes one again."""

    def __init__(self, raw, postgres: bool, release=None, acquire=None):
        self._raw = raw
        self.postgres = postgres
        self._release = release
        self._acquire = acquire

    @property
    def raw(self):
        if self._raw is None:
            if self._acquire is None:
                raise RuntimeError("connection is closed")
            self._raw = self._acquire()
        return self._raw

    def execute(self, sql: str, params: Any = ()) -> Cursor:
        if not self.postgres:
            return Cursor(self.raw.execute(sql, params))
        m = _INSERT.match(sql)
        returning = bool(m and m.group(1).lower() in ID_TABLES and "returning" not in sql.lower())
        cur = self.raw.execute(_pg_sql(sql) + (" RETURNING id" if returning else ""), tuple(params))
        if returning:
            return Cursor(cur, cur.fetchone()[0])
        return Cursor(cur)

    def executemany(self, sql: str, seq) -> None:
        if not self.postgres:
            self.raw.executemany(sql, seq)
            return
        with self.raw.cursor() as cur:
            cur.executemany(_pg_sql(sql), [tuple(p) for p in seq])

    def executescript(self, script: str) -> None:
        if self.postgres:
            raise NotImplementedError("executescript is SQLite-only")
        self.raw.executescript(script)

    def commit(self) -> None:
        if self._raw is not None:
            self._raw.commit()

    def rollback(self) -> None:
        if self._raw is not None:
            self._raw.rollback()

    def idle(self) -> None:
        """About to wait on something slow (an AI call): save what's been written so far and, on Postgres, give the
        connection back to the pool. Nothing is lost; the next query quietly takes a connection again."""
        if self._raw is None:
            return
        self._raw.commit()
        if self.postgres and self._release:
            raw, self._raw = self._raw, None
            self._release(raw)

    def close(self) -> None:
        raw, self._raw, self._acquire = self._raw, None, None
        if raw is None:
            return
        if self._release:
            self._release(raw)
        else:
            raw.close()


_pools: dict[str, Any] = {}


def _pg_pool(url: str, size: int | None):
    if url in _pools and size and _pools[url].max_size != size:
        _pools[url].resize(min_size=1, max_size=size)
    if url not in _pools:
        from psycopg_pool import ConnectionPool

        def configure(c):
            c.row_factory = _pg_row_factory

        _pools[url] = ConnectionPool(url, min_size=1, max_size=size or 20, configure=configure, open=True,
                                     kwargs={"autocommit": False})
    return _pools[url]


def connect(target: "str | Path", pool_size: int | None = None) -> Conn:
    """target: a Postgres URL (postgresql://...) or the path of a SQLite file.
    pool_size: the most Postgres connections this process keeps open (default 20)."""
    if is_postgres(target):
        pool = _pg_pool(str(target), pool_size)

        def release(c):
            if not c.closed:
                c.rollback()  # never hand an open transaction to the next request
            pool.putconn(c)

        return Conn(None, postgres=True, release=release, acquire=pool.getconn)
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(path, check_same_thread=False, timeout=15)  # wait for a writer instead of failing
    raw.row_factory = sqlite3.Row
    raw.execute("PRAGMA foreign_keys = ON")
    raw.execute("PRAGMA journal_mode = WAL")  # readers don't block the writer (parallel slide loads, chats)
    return Conn(raw, postgres=False)


def init_db(target: "str | Path") -> None:
    with closing(connect(target)) as conn:
        if conn.postgres:
            _init_pg(conn)
        else:
            _init_sqlite(conn)


def close_pools() -> None:
    for pool in _pools.values():
        pool.close()
    _pools.clear()
