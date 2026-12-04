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


import threading

from docling.document_converter import DocumentConverter

# One converter for the process: building one loads Docling's pipelines and models, which the
# previous code repeated for every upload. Docling doesn't document DocumentConverter as safe for
# concurrent use, so the lock lets one conversion run at a time, whichever thread calls; uploads
# also run on a single dedicated worker (Admin_document_operations._INGEST_EXECUTOR).
_converter = None
_converter_lock = threading.Lock()


def _convert(file_path: str):
    global _converter
    with _converter_lock:
        if _converter is None:
            _converter = DocumentConverter()
        return _converter.convert(file_path)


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
        pages = len(result.document.pages)

        return result.document

    except Exception as e:
        print(f"Error extracting '{file_path}': {e}")
        return None


