"""pdfium (the PDF renderer) is not thread-safe, and FastAPI runs requests on a thread pool: the app loads
several slide images at once, and parallel renders came back blank or as the wrong page. Every use of
pdfium goes through open_pdf, which holds one process-wide lock while the document is open."""
import threading
from contextlib import contextmanager

LOCK = threading.RLock()


@contextmanager
def open_pdf(source):
    import pypdfium2 as pdfium

    with LOCK:
        doc = pdfium.PdfDocument(source)
        try:
            yield doc
        finally:
            doc.close()
