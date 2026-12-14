"""Files attached to an Ask question: a photo of an exam question, a diagram, a PDF page, slides, notes.

Each attachment becomes some text (for retrieval and the prompt) and/or images (for the model to look at).
"""
import base64
import io
from dataclasses import dataclass, field
from pathlib import Path

from . import ingest

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".heif"}
TEXT_EXT = {".txt", ".md", ".csv", ".json", ".py", ".java", ".c", ".cpp", ".sql", ".js", ".ts", ".html"}
ACCEPTED = IMAGE_EXT | TEXT_EXT | {".pdf", ".pptx", ".docx"}

MAX_FILES = 5
MAX_IMAGES = 8           # across all attachments
MAX_TEXT_CHARS = 12000   # across all attachments
PDF_RENDER_PAGES = 4     # short PDFs (e.g. one exam page) are also sent as images, so figures are seen
MAX_SIDE = 1600          # px; keeps phone photos readable but small
PAGE_MAX_SIDE = 2200     # full document pages need more pixels for small figures


class AttachmentError(ValueError):
    pass


@dataclass
class Parsed:
    text_parts: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)  # base64 JPEG
    notes: list[str] = field(default_factory=list)   # things the user should know

    @property
    def text(self) -> str:
        return "\n\n".join(self.text_parts)[:MAX_TEXT_CHARS]


def _jpeg_b64(img, max_side: int = MAX_SIDE) -> str:
    from PIL import ImageOps

    img = ImageOps.exif_transpose(img)  # phone photos carry their rotation in EXIF
    img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def _image_bytes(data: bytes) -> str:
    from PIL import Image

    try:
        import pillow_heif  # iPhone photos

        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    try:
        return _jpeg_b64(Image.open(io.BytesIO(data)))
    except Exception as e:
        raise AttachmentError(f"couldn't open the image ({e.__class__.__name__})")


def _add_image(out: Parsed, b64: str, name: str) -> None:
    if len(out.images) >= MAX_IMAGES:
        if not any("image limit" in n for n in out.notes):
            out.notes.append(f"Only the first {MAX_IMAGES} images were used (image limit).")
        return
    out.images.append(b64)


def parse(files: list[tuple[str, bytes]]) -> Parsed:
    if len(files) > MAX_FILES:
        raise AttachmentError(f"Attach at most {MAX_FILES} files.")
    out = Parsed()
    for name, data in files:
        ext = Path(name).suffix.lower()
        try:
            if ext in IMAGE_EXT:
                _add_image(out, _image_bytes(data), name)
            elif ext == ".pdf":
                _pdf(out, name, data)
            elif ext == ".pptx":
                _pptx(out, name, data)
            elif ext == ".docx":
                _docx(out, name, data)
            elif ext in TEXT_EXT:
                out.text_parts.append(f"[{name}]\n{data.decode('utf-8', errors='replace')}")
            elif ext in (".ppt", ".doc"):
                raise AttachmentError("old Office format; save it as .pptx/.docx or PDF first")
            else:
                raise AttachmentError("unsupported type; use a photo, PDF, PowerPoint, Word or text file")
        except AttachmentError as e:
            out.notes.append(f"{name}: {e}")
    return out


def _pdf(out: Parsed, name: str, data: bytes) -> None:
    pages = ingest.extract_pages(name, data)
    out.text_parts.append(f"[{name}]\n" + "\n\n".join(f"(page {p.number})\n{p.text}" for p in pages if p.text))
    if len(pages) <= PDF_RENDER_PAGES:
        from .pdf import open_pdf

        with open_pdf(data) as doc:
            images = [doc[i].render(scale=2.5).to_pil() for i in range(len(doc))]
        for img in images:
            _add_image(out, _jpeg_b64(img, PAGE_MAX_SIDE), name)
    else:
        out.notes.append(f"{name}: {len(pages)} pages, so only its text was used. Attach the page you mean for figures.")


def _pptx(out: Parsed, name: str, data: bytes) -> None:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    out.text_parts.append(f"[{name}]\n" + "\n\n".join(f"(slide {p.number})\n{p.text}"
                                                       for p in ingest.extract_pages(name, data) if p.text))
    for slide in Presentation(io.BytesIO(data)).slides:
        for shape in slide.shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                try:
                    _add_image(out, _image_bytes(shape.image.blob), name)
                except AttachmentError:
                    pass  # e.g. WMF/EMF vector images


def _docx(out: Parsed, name: str, data: bytes) -> None:
    import docx

    d = docx.Document(io.BytesIO(data))
    parts = [p.text for p in d.paragraphs if p.text.strip()]
    for t in d.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text for c in row.cells))
    out.text_parts.append(f"[{name}]\n" + "\n".join(parts))
    for rel in d.part.rels.values():
        if "image" in rel.reltype:
            try:
                _add_image(out, _image_bytes(rel.target_part.blob), name)
            except AttachmentError:
                pass
