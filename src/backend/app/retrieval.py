"""Find the pages most relevant to a query with full-text search: SQLite FTS5 (BM25) locally, Postgres
full-text search (ts_rank over a weighted tsvector) when hosted. Slide titles weigh more than body text in both.

Deliberately simple for v1. The roadmap's later step swaps or blends this with
vector search and the concept graph, behind the same function signature.
"""
import re
from dataclasses import dataclass

from .db import Conn

_STOP = set(
    "a an and are as at be by for from how i in is it of on or that the this to was what when where which who why with "
    "does do explain describe define".split()
)


@dataclass
class Hit:
    chunk_id: int
    document_id: int
    filename: str
    page: int
    text: str
    figure: bool = False  # set by figures.mark_figures for PDF pages with a diagram or picture


def _terms(text: str) -> list[str]:
    terms = [t for t in re.findall(r"\w+", text.lower()) if t not in _STOP and len(t) > 1]
    return list(dict.fromkeys(v for t in terms for v in _variants(t)))


def _fts_query(text: str) -> str:
    """Non-empty when the text has searchable words (an OR query in FTS5 syntax)."""
    return " OR ".join(f'"{t}"' for t in _terms(text))


def _query(conn: Conn, mode: str, words: list[str]) -> str:
    """A full-text query in the database's own syntax. mode: 'or' (any word), 'and' (all), 'phrase' (in a row)."""
    if conn.postgres:
        words = [f"({' <-> '.join(p)})" if len(p := [x for x in w.split("_") if x]) > 1 else p[0]
                 for w in words if any(x for x in w.split("_"))]
        if not words:
            return ""
        return {"or": " | ", "and": " & ", "phrase": " <-> "}[mode].join(words)
    if mode == "phrase":
        return '"' + " ".join(words) + '"'
    return {"or": " OR ", "and": " AND "}[mode].join(f'"{w}"' for w in words)


_COLS = "c.id, c.document_id, d.filename, c.page, c.text"


def match(conn: Conn, query: str, where: str, args: tuple, k: int) -> list:
    """Best-ranked pages for a full-text query (from _query), within `where` (e.g. 'c.course_id = ?')."""
    if conn.postgres:
        return conn.execute(
            f"""SELECT {_COLS} FROM chunks c JOIN documents d ON d.id = c.document_id,
                       to_tsquery('english', ?) q
                WHERE c.tsv @@ q AND {where} ORDER BY ts_rank(c.tsv, q, 1) DESC, c.id LIMIT ?""",
            (query, *args, k)).fetchall()
    return conn.execute(
        f"""SELECT {_COLS} FROM chunks_fts f JOIN chunks c ON c.id = f.rowid JOIN documents d ON d.id = c.document_id
            WHERE chunks_fts MATCH ? AND {where} ORDER BY bm25(chunks_fts, 4.0, 1.0) LIMIT ?""",
        (query, *args, k)).fetchall()


def _variants(term: str) -> list[str]:
    """Plural forms the stemmer doesn't join (leaf/leaves, index/indices, child/children)."""
    out = [term]
    for a, b in (("f", "ves"), ("fe", "ves"), ("ex", "ices"), ("ix", "ices"), ("child", "children")):
        if term.endswith(a):
            out.append(term[: -len(a)] + b)
        elif term.endswith(b):
            out.append(term[: -len(b)] + a)
    return out


def search(conn: Conn, course_id: int, query: str, k: int = 6) -> list[Hit]:
    terms = _terms(query)
    if not terms:
        return []
    rows = match(conn, _query(conn, "or", terms), "c.course_id = ?", (course_id,), k)
    return _with_continuations(conn, [Hit(*r) for r in rows])


def topic_search(conn: Conn, course_id: int, topic: str, k: int) -> list[Hit]:
    """Pages about a named topic, strictest match first: the exact phrase ("B+ trees" as words in a row),
    then all of its words, then any of them. Plain OR search alone lets "trees" pull in left-deep join trees."""
    words = [t for t in re.findall(r"\w+", topic.lower()) if t not in _STOP]
    if not words:
        return []
    queries = []
    if 1 < len(words) <= 5:
        queries.append(_query(conn, "phrase", words))
    if len(words) > 1:
        queries.append(_query(conn, "and", words))
    queries.append(_query(conn, "or", [v for w in words for v in _variants(w)]))
    hits: list[Hit] = []
    seen: set[int] = set()
    for q in queries:
        for r in match(conn, q, "c.course_id = ?", (course_id,), k):
            if r[0] not in seen:
                seen.add(r[0])
                hits.append(Hit(*r))
        if len(hits) >= max(3, k * 2 // 3):
            break
    return hits[:k]


def _with_continuations(conn: Conn, hits: list[Hit], extra: int = 3) -> list[Hit]:
    """Add the next slide when it has the same heading as a hit ("Insertion in B+ Trees" over two slides):
    the second one is often the diagram, with too little text to be found on its own."""
    have = {(h.document_id, h.page) for h in hits}
    out: list[Hit] = []
    added = 0
    for h in hits:
        out.append(h)
        if added >= extra:
            continue
        row = conn.execute(
            """SELECT n.id, n.document_id, d.filename, n.page, n.text FROM chunks c
               JOIN chunks n ON n.document_id = c.document_id AND n.page = c.page + 1 AND length(n.title) >= 8
                    AND length(c.title) >= 8
                    AND (n.title = c.title OR instr(n.title, c.title) > 0 OR instr(c.title, n.title) > 0)
               JOIN documents d ON d.id = n.document_id WHERE c.id = ?""", (h.chunk_id,)).fetchone()
        if row and (row[1], row[3]) not in have:
            have.add((row[1], row[3]))
            out.append(Hit(*row))
            added += 1
    return out


def sample(conn: Conn, course_id: int, k: int = 4, document_id: int | None = None) -> list[Hit]:
    """Random non-trivial pages, used to generate questions when no topic is given."""
    sql = """
        SELECT c.id, c.document_id, d.filename, c.page, c.text
        FROM chunks c JOIN documents d ON d.id = c.document_id
        WHERE c.course_id = ? AND length(c.text) > 200
    """
    args: list = [course_id]
    if document_id is not None:
        sql += " AND c.document_id = ?"
        args.append(document_id)
    sql += " ORDER BY random() LIMIT ?"
    args.append(k)
    return [Hit(*r) for r in conn.execute(sql, args).fetchall()]


def format_sources(hits: list[Hit], max_chars: int = 2500) -> str:
    return "\n\n".join(
        f"[S{i}] ({h.filename}, page {h.page}){' [page has a diagram/figure]' if h.figure else ''}\n{h.text[:max_chars]}"
        for i, h in enumerate(hits, 1)
    )


BROAD = re.compile(r"\b(study guide|summar|overview|all (the )?topics|course topics|review sheet|cheat ?sheet|"
                   r"what (does|is) (this|the) course|outline|key concepts|main topics)\b", re.I)


_BROAD_WORDS = set(
    "make me create give write generate study guide summary summarize summarise overview all topics topic course "
    "class review sheet cheat cheatsheet outline key concepts main please can you could us our lectures lecture "
    "materials notes help prepare exam midterm final test quiz".split()
)


def search_broad(conn: Conn, course_id: int, query: str, per_doc: int = 2, cap: int = 18) -> list[Hit]:
    """For "make me a study guide"-type requests: a few relevant pages from every document,
    instead of the top pages from whichever lecture happens to match best."""
    docs = [r[0] for r in conn.execute("SELECT id FROM documents WHERE course_id = ? ORDER BY id", (course_id,))]
    terms = _terms(" ".join(t for t in re.findall(r"\w+", query.lower()) if t not in _BROAD_WORDS))
    hits: list[Hit] = []
    for doc_id in docs:
        if terms:
            hits += [Hit(*r) for r in match(conn, _query(conn, "or", terms), "c.document_id = ?", (doc_id,), per_doc)]
    if hits:
        return hits[:cap]
    for doc_id in docs:  # e.g. "make me a study guide" matches nothing: use each document's densest pages
        hits += [Hit(*r) for r in conn.execute(
            """SELECT c.id, c.document_id, d.filename, c.page, c.text FROM chunks c
               JOIN documents d ON d.id = c.document_id WHERE c.document_id = ?
               ORDER BY length(c.text) DESC LIMIT ?""", (doc_id, per_doc)).fetchall()]
    return hits[:cap]


def is_broad(question: str) -> bool:
    return bool(BROAD.search(question))
