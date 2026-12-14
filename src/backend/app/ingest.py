"""Turn uploaded course files into page-level text with page numbers kept for citations."""
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

SUPPORTED = {".pdf": "pdf", ".pptx": "pptx", ".txt": "text", ".md": "text"}
TEXT_PAGE_CHARS = 2500  # plain-text files are split into pseudo-pages of this size


@dataclass
class Page:
    number: int  # 1-based page or slide number
    text: str


class UnsupportedFile(ValueError):
    pass


def kind_for(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED:
        raise UnsupportedFile(f"Unsupported file type '{ext}'. Use PDF, PPTX, TXT or MD.")
    return SUPPORTED[ext]


def extract_pages(filename: str, data: bytes) -> list[Page]:
    kind = kind_for(filename)
    if kind == "pdf":
        return _pdf(data)
    if kind == "pptx":
        return _pptx(data)
    return _text(data.decode("utf-8", errors="replace"))


def _clean(text: str) -> str:
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _pdf(data: bytes) -> list[Page]:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(data))
    return [Page(i + 1, _clean(p.extract_text() or "")) for i, p in enumerate(reader.pages)]


def _pptx(data: bytes) -> list[Page]:
    from pptx import Presentation

    prs = Presentation(BytesIO(data))
    pages = []
    for i, slide in enumerate(prs.slides):
        parts = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                parts.append(shape.text_frame.text)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    parts.append(" | ".join(c.text for c in row.cells))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                parts.append(f"Speaker notes: {notes}")
        pages.append(Page(i + 1, _clean("\n".join(parts))))
    return pages


def _text(text: str) -> list[Page]:
    text = text.strip()
    if not text:
        return [Page(1, "")]
    pages, buf = [], ""
    for para in text.split("\n\n"):
        if buf and len(buf) + len(para) > TEXT_PAGE_CHARS:
            pages.append(buf)
            buf = ""
        buf = f"{buf}\n\n{para}" if buf else para
    if buf:
        pages.append(buf)
    return [Page(i + 1, _clean(p)) for i, p in enumerate(pages)]
