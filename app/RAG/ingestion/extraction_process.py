"""
extraction_process
===================

Document extraction helpers used to turn a raw uploaded file into
either a Docling document object (primary path, used by the
`/upload` API endpoint) or plain text (legacy per-format helpers,
currently unused by the active pipeline but preserved as-is).

Dependencies:
    - docling.document_converter.DocumentConverter
    - PyPDF2
    - docx (python-docx)
"""


import logging
import shutil
import threading

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, TesseractCliOcrOptions
from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption

from app.RAG.ingestion import ocr_lines
from app.RAG.ingestion.scan_check import scanned_pages

logger = logging.getLogger(__name__)

# One converter for the process: building one loads Docling's pipelines and models, which the
# previous code repeated for every upload. Docling doesn't document DocumentConverter as safe for
# concurrent use, so the lock lets one conversion run at a time, whichever thread calls; uploads
# also run on a single dedicated worker (Admin_document_operations._INGEST_EXECUTOR).
_converter = None
_converter_lock = threading.Lock()


# Reads scanned pages in Arabic and English (installed in the Dockerfile). Chosen 2026-12-29 over
# RapidOCR, Docling's default: its default model can't read Arabic, and its Arabic model dropped the
# numbers ("21 days" became "days"). Known limit: Arabic-Indic digits (\u0660-\u0669) in scans are often
# misread or lost, and so are some single-digit percentages in Arabic ("7%" became "907").
_OCR_LANGUAGES = ["ara", "eng"]


def _build_converter() -> DocumentConverter:
    if not shutil.which("tesseract"):
        logger.warning("Tesseract is not installed: scanned PDFs may come out empty or without their Arabic text")
        return DocumentConverter()
    ocr_lines.install()
    options = PdfPipelineOptions(ocr_options=TesseractCliOcrOptions(lang=_OCR_LANGUAGES))
    return DocumentConverter(format_options={
        InputFormat.PDF: PdfFormatOption(pipeline_options=options),
        InputFormat.IMAGE: ImageFormatOption(pipeline_options=options),
    })


def _convert(file_path: str):
    global _converter
    with _converter_lock:
        if _converter is None:
            _converter = _build_converter()
        return _converter.convert(file_path)


def _keep_text_inside_pictures(document, pages: list[int]) -> None:
    """On these (scanned) pages, moves text out of pictures into the page itself.

    Docling sometimes takes a whole scanned page, or part of it, for one picture (seen with English
    and Arabic on the same page) and files the text it read under that picture, where the chunker
    skips it. Other pages are left alone: there, text inside a picture is mostly diagram labels.
    """
    for picture in document.pictures:
        if not picture.prov or picture.prov[0].page_no not in pages:
            continue
        # Captions already reach the chunks as part of the picture.
        captions = {ref.cref for ref in picture.captions}
        moved = [ref for ref in picture.children if ref.cref not in captions]
        if not moved:
            continue
        parent = picture.parent.resolve(document)
        position = next(i for i, ref in enumerate(parent.children) if ref.cref == picture.self_ref) + 1
        parent.children[position:position] = moved
        picture.children = [ref for ref in picture.children if ref.cref in captions]
        for ref in moved:
            ref.resolve(document).parent = picture.parent


def extract_to_objects(file_path: str):
    """
    Extract a document into a Docling document object.

    This is the primary extraction path used by the `/upload` API
    endpoint; its output is passed directly into
    `app.chunking.Parse_Documents.Parse_Doc_for_Rag`.

    Args:
        file_path (str): Path to the input document.

    Returns:
        Document | None: Extracted document object, or None if extraction fails.
    """
    try:
        result = _convert(file_path)
        scans = scanned_pages(file_path)
        if scans:
            _keep_text_inside_pictures(result.document, scans)
        return result.document

    except Exception as e:
        print(f"Error extracting '{file_path}': {e}")
        return None


