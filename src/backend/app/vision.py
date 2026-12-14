"""Re-read slides whose extracted text is unusable, by sending page images to a vision-capable model.

PowerPoint-to-PDF exports often break math fonts (Cambria Math): text extraction returns
runs like "𝑅𝑅𝑅𝑅#2" instead of "record#2". Scanned PDFs return no text at all. For those
pages we render an image and ask the model to transcribe it.
"""
import base64
import io
import logging
import re
import time

from .ingest import Page
from .llm import LLM, UsageLimitReached

log = logging.getLogger("studyai.vision")

MATH_ALNUM = re.compile("[\U0001D400-\U0001D7FF]")  # Mathematical Alphanumeric Symbols block
BATCH = 3  # pages per request: fewer requests against free-tier limits, small enough to stay complete
RETRIES = 2
RETRY_WAIT_S = 20
SCALE = 1.4  # ~1000px wide for a 16:9 slide

TRANSCRIBE_SYSTEM = """TASK: transcribe
You are given images of lecture slides, in order, plus the text a PDF tool extracted from each one.
The extracted text has the right words but its math symbols are garbled (e.g. "𝑅𝑅𝑅𝑅") or missing.
Produce a corrected, complete transcription of each slide so a student could study from the text alone.
- First line: the slide title.
- Include EVERY bullet and sub-bullet (indent sub-bullets with two spaces), in order. Do not summarise or add facts.
- Ignore footers, logos and slide numbers.
- Write every formula in LaTeX between $...$ (e.g. $\\lceil \\log_F N \\rceil$).
- Write tables as Markdown tables.
- For diagrams, add one line "Diagram: ..." describing what it shows (labels, arrows, values).
Return JSON: {"pages": [{"index": number, "text": string}]} with one entry per image, index starting at 0."""


_WORD = re.compile(r"[a-z]{4,}")
MATH_RUN = re.compile("[\U0001D400-\U0001D7FF][\U0001D400-\U0001D7FF \t]*")


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def merge(original: str, transcription: str) -> str:
    """Prefer the AI transcription, but never lose words the PDF text had.

    Small vision models sometimes drop titles or sub-bullets. If the transcription misses
    more than 5% of the original's words, keep the original (with garbled math marked) and
    append the transcription, which carries the readable formulas and diagram notes."""
    orig_words = _words(original)
    if not orig_words or len(orig_words & _words(transcription)) / len(orig_words) >= 0.95:
        return transcription
    cleaned = MATH_RUN.sub("[formula] ", original).strip()
    return f"{cleaned}\n\nSlide as read from its image (formulas in LaTeX):\n{transcription}"


def needs_vision(page: Page) -> bool:
    return len(page.text) < 20 or bool(MATH_ALNUM.search(page.text))


def _render(pdf_bytes: bytes, numbers: list[int]) -> dict[int, str]:
    from .pdf import open_pdf

    out = {}
    with open_pdf(pdf_bytes) as doc:
        images = {n: doc[n - 1].render(scale=SCALE).to_pil().convert("RGB") for n in numbers}
    for n, img in images.items():
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80)
        out[n] = base64.b64encode(buf.getvalue()).decode()
    return out


def repair_pdf_pages(llm: LLM, pdf_bytes: bytes, pages: list[Page]) -> tuple[int, int]:
    """Replace unusable page text in place. Returns (pages needing repair, pages repaired)."""
    todo = [p for p in pages if needs_vision(p)]
    if not todo or not llm.supports_vision:
        return len(todo), 0
    by_number = {p.number: p for p in pages}
    repaired = 0
    for i in range(0, len(todo), BATCH):
        batch = [p.number for p in todo[i : i + BATCH]]
        images = _render(pdf_bytes, batch)
        hint = "\n\n".join(f"[{j}] EXTRACTED TEXT:\n{by_number[n].text or '(none)'}" for j, n in enumerate(batch))
        data = None
        for attempt in range(RETRIES + 1):
            try:
                data = llm.json_with_images(TRANSCRIBE_SYSTEM, hint, [images[n] for n in batch], temperature=0)
                break
            except UsageLimitReached:
                return len(todo), repaired  # today's AI calls are used up: keep the extracted text, upload still works
            except Exception as e:  # usually a free-tier per-minute limit: wait, then retry
                log.warning("vision repair failed for pages %s (attempt %d): %s", batch, attempt + 1, e)
                if attempt < RETRIES:
                    time.sleep(RETRY_WAIT_S)
        if data is None:
            continue  # keep the original text rather than fail the upload
        for r in (data or {}).get("pages", []):
            try:
                n = batch[int(r["index"])]
            except (KeyError, TypeError, ValueError, IndexError):
                continue
            text = (r.get("text") or "").strip()
            if len(text) >= 20:
                by_number[n].text = merge(by_number[n].text, text)
                repaired += 1
    return len(todo), repaired
