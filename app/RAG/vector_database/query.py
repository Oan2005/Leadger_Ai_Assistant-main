"""
query
=====

Handles similarity search against the Pinecone index for a user
question.
"""

from app.RAG import document_access
from app.RAG.embedding.embedding_model import encoder_model
from app.RAG.vector_database.pinecone_client import index

# Minimum cosine score for a chunk to reach the LLM. When no chunk passes, the question gets the
# no-documents reply without an LLM call. Scores are model-specific: re-run
# scripts/retrieval_calibration whenever the embedding model changes.
#
# BAAI/bge-m3, calibrated 2026-12-11 on 97 answerable questions (53 English, 44 Arabic) and 58
# unanswerable ones (38 English, 20 Arabic), with hand-labeled chunks:
#   - 0.47 refuses 1 answerable question (an Arabic outlier at 0.377) and keeps 30 of 58
#     unanswerable ones away from the LLM.
#   - It stays below the weakest real question, "provide the NO MFA access policy" (0.492); at
#     0.50 that one is refused too.
#   - Per-chunk filtering stays weak: relevant and irrelevant chunks overlap (irrelevant p90 0.612
#     vs relevant median 0.615), so this mostly acts as a per-question gate.
# Lowered to 0.45 on 2026-12-29 for the compressed bge-m3 (app/RAG/embedding/onnx_encoder.py), whose
# scores run about 0.006 lower: at 0.47 it refused 4 of 50 answerable supplycmd questions the full
# model let through, at 0.45 none. Unanswerable ones reaching the LLM went from 8 to 11 of 28.
# Previously 0.55 for BAAI/bge-base-en-v1.5 (English only, 2026-12-05).
_MIN_SCORE = 0.45
_NOT_ARCHIVED = {"status": {"$ne": "archived"}}


def pinecone_query(
    employee_question: str,
    top_k: int = 5,
    employee_namespace: str | None = None,
    query_vector=None,
    access: "document_access.DocumentAccess | None" = None,
) -> list[dict]:
    """
    Embed a user question and retrieve the top-k most similar chunks.

    Returns an empty list when no matches exist or all scores are below
    the relevance threshold, so callers can handle the no-documents case
    without catching exceptions.

    Args:
        employee_question: The user's question text.
        top_k: Number of top matches to retrieve (default 5).
        employee_namespace: Pinecone namespace to search within.
        query_vector: The question's embedding, when the caller already computed it.
        access: For an employee, the documents they may see (app/RAG/document_access.py); only
            those are searched, and anything else Pinecone returns is dropped. None searches every
            document (admins and HR).

    Returns:
        list[dict]: Ranked matches with ``text``, ``retrieval_score``,
        ``document_id``, ``chunk_index``, ``source`` and ``headings``.  Empty when nothing useful
        was found.
    """
    if access is not None and not access.visible:
        return []  # nothing this person may see (Pinecone refuses an empty $in)
    # Exclude archived chunks in Pinecone, so they no longer take top_k slots that the check
    # below then empties. "$ne" also matches chunks without a status, which the check below
    # treats as ready too (verified on the live index).
    search_filter = _NOT_ARCHIVED
    if access is not None:
        search_filter = {"$and": [_NOT_ARCHIVED, document_access.pinecone_filter(access)]}
    query_embedded = query_vector if query_vector is not None else encoder_model.encode(employee_question)
    response = index.query(
        vector=query_embedded.tolist(),
        top_k=top_k,
        include_metadata=True,
        namespace=employee_namespace,
        filter=search_filter,
    )

    if not response.matches:
        return []

    docs = []
    for match in response.matches:
        # Skip archived chunks so they never reach the LLM
        status = (match.metadata or {}).get("status", "ready")
        if status == "archived":
            continue
        if match.score < _MIN_SCORE:
            continue
        # Checked again here, so a filter mistake can never show a document to the wrong person.
        if access is not None and not access.allows((match.metadata or {}).get("document_id")):
            continue
        docs.append({
            "text": match.metadata["text"],
            "retrieval_score": match.score,
            "document_id": match.metadata["document_id"],
            "chunk_index": match.metadata["chunk_index"],
            # For citations (app/RAG/citations.py): the uploaded file name and the heading path.
            "source": match.metadata.get("source"),
            "headings": match.metadata.get("headings"),
        })

    return docs


if __name__ == '__main__':
    query_test = pinecone_query("purpose and scope", employee_namespace="supplycmd")
    print(query_test)
