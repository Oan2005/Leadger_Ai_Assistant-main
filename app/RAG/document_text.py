"""Turns a document's stored chunks back into readable sections (GET /documents/{id}/content).

The uploaded file itself isn't kept: this is the text the assistant answers from, including any
mistakes made while reading a scan."""

_NO_HEADING = "Root"  # what Parse_Documents.py stores for a chunk outside any heading


def _headings(chunk: dict) -> list[str]:
    path = str(chunk.get("headings") or "").replace("*", "")
    return [] if path in ("", _NO_HEADING) else path.split(" > ")


def _body(chunk: dict, headings: list[str]) -> str:
    """The chunk's text without the heading path each chunk starts with."""
    text = str(chunk.get("text") or "")
    prefix = "\n".join(headings)
    # Compared without case: text stored before 2026-12-11 was lowercased, its headings weren't.
    if prefix and text[:len(prefix)].lower() == prefix.lower() and text[len(prefix):len(prefix) + 1] in ("", "\n"):
        text = text[len(prefix):]
    return text.strip()


def sections_from_chunks(chunks: list[dict]) -> list[dict]:
    """``[{"headings": [...], "passages": [...]}]`` from chunks in reading order; neighbouring chunks
    under the same headings share a section."""
    sections: list[dict] = []
    for chunk in chunks:
        headings = _headings(chunk)
        if not sections or sections[-1]["headings"] != headings:
            sections.append({"headings": headings, "passages": []})
        body = _body(chunk, headings)
        if body:
            sections[-1]["passages"].append(body)
    return [s for s in sections if s["headings"] or s["passages"]]
