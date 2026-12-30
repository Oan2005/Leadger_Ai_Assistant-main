"""
scan_check
==========

Finds the pages of a PDF that are pictures of text (scans, photos). Their text comes from OCR, which
can get numbers wrong or miss text (docs/KNOWN_ISSUES.md #8), so the admin who uploads one is warned.
"""
import logging

logger = logging.getLogger(__name__)

# A page with fewer selectable characters than this has no real text of its own. Not 0: scanners and
# PDF tools often stamp a page number or a date on top of the picture.
_MIN_TEXT_CHARS = 50
# ... and its pictures cover at least this share of the page, so a nearly empty page with a logo
# doesn't count.
_MIN_IMAGE_SHARE = 0.3


def _is_scanned(page) -> bool:
    import pypdfium2.raw as pdfium_c

    text = page.get_textpage().get_text_range()
    if sum(not c.isspace() for c in text) >= _MIN_TEXT_CHARS:
        return False
    width, height = page.get_size()
    covered = 0.0
    for image in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = image.get_bounds()
        covered += max(0.0, right - left) * max(0.0, top - bottom)
    return covered >= _MIN_IMAGE_SHARE * width * height


def scanned_pages(file_path: str) -> list[int]:
    """The page numbers (from 1) of a PDF that are scans; none for other file types.

    Best effort: a PDF that can't be checked has none, and the upload goes on as usual.
    Call it from the ingest worker only: PDFium is not safe to use from several threads.
    """
    if not str(file_path).lower().endswith(".pdf"):
        return []
    try:
        import pypdfium2  # installed with Docling, which reads PDFs with it

        pdf = pypdfium2.PdfDocument(file_path)
        try:
            return [i + 1 for i in range(len(pdf)) if _is_scanned(pdf[i])]
        finally:
            pdf.close()
    except Exception:  # noqa: BLE001 -- the check must never block an upload
        logger.warning("Could not check a PDF for scanned pages", exc_info=True)
        return []


def scanned_page_count(file_path: str) -> int:
    """How many pages of a PDF are scans (see scanned_pages)."""
    return len(scanned_pages(file_path))
