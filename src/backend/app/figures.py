"""Which PDF pages carry a diagram, table drawing or picture (not just bullet text)?

The tutor only sees page text, so without this it can't tell a RAID layout diagram from a bullet slide.
We count vector drawing objects and non-background images on the page; the answer is cached per chunk.
"""
import sqlite3
from pathlib import Path

from .retrieval import Hit

MIN_PATHS = 20  # lines/boxes/arrows: slide templates use few or none
MIN_IMAGE_AREA = 0.12  # share of the page covered by pictures, ignoring full-page backgrounds


def page_has_figure(pdf_path: Path, page: int) -> bool:
    import pypdfium2.raw as raw

    from .pdf import open_pdf

    with open_pdf(str(pdf_path)) as doc:
        p = doc[page - 1]
        w, h = p.get_size()
        area = (w * h) or 1
        paths, image_area = 0, 0.0
        for o in p.get_objects(max_depth=3):
            if o.type == raw.FPDF_PAGEOBJ_PATH:
                paths += 1
            elif o.type == raw.FPDF_PAGEOBJ_IMAGE:
                left, bottom, right, top = o.get_bounds()
                share = max(0.0, (right - left) * (top - bottom)) / area
                if share < 0.9:
                    image_area += share
        return paths >= MIN_PATHS or image_area >= MIN_IMAGE_AREA


def mark_figures(conn: sqlite3.Connection, uploads_dir: Path, hits: list[Hit]) -> None:
    """Set hit.figure for PDF hits, computing and caching it the first time a page is seen."""
    for h in hits:
        if not h.filename.lower().endswith(".pdf"):
            continue
        row = conn.execute("SELECT c.figure, d.course_id FROM chunks c JOIN documents d ON d.id = c.document_id "
                           "WHERE c.id = ?", (h.chunk_id,)).fetchone()
        if row is None:
            continue
        if row[0] is None:
            src = uploads_dir / str(row[1]) / f"{h.document_id}_{h.filename}"
            try:
                value = int(page_has_figure(src, h.page))
            except Exception:
                value = 0
            conn.execute("UPDATE chunks SET figure = ? WHERE id = ?", (value, h.chunk_id))
            conn.commit()
        else:
            value = row[0]
        h.figure = bool(value)
