"""
citations
=========

Turns the document numbers an answer cites (``"sources": [1, 3]`` in the LLM's JSON, numbered as in
the prompt's context) into the list shown under the answer: one entry per cited file, with the
sections the cited chunks come from.

Measured 2026-12-11 on 92 questions (scratchpad cite_eval): 80% of English and 76% of Arabic
citations point at a chunk that answers the question, against 47% / 45% when every retrieved chunk
is listed, and the answer cites at least one relevant chunk on 75 of 76 answerable questions.
"""

from .response_cache import says_not_found

# Parse_Documents.py stores "Root" for a chunk that sits under no heading.
_NO_HEADING = "Root"


def cited_sources(numbers, docs: list[dict], answer: str) -> list[dict]:
    """``[{"document_id", "filename", "sections": [str]}]`` in the order first cited.

    Empty when the answer says the information was not found: such an answer can still cite a
    loosely related chunk, which would make the refusal look sourced."""
    if not numbers or not docs or says_not_found(answer):
        return []
    entries: dict[str, dict] = {}
    for number in numbers:
        if not isinstance(number, int) or not 1 <= number <= len(docs):
            continue
        doc = docs[number - 1]
        document_id = str(doc.get("document_id") or "")
        if not document_id:
            continue
        entry = entries.setdefault(document_id, {
            "document_id": document_id,
            "filename": doc.get("source") or None,
            "sections": [],
        })
        section = (doc.get("headings") or "").strip()
        if section and section != _NO_HEADING and section not in entry["sections"]:
            entry["sections"].append(section)
    return list(entries.values())
