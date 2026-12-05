"""
query
=====

Handles similarity search against the Pinecone index for a user
question.
"""

from app.RAG.embedding.embedding_model import encoder_model
from app.RAG.vector_database.pinecone_client import index

# Minimum cosine score for a chunk to reach the LLM. When no chunk passes, the question gets the
# no-documents reply without an LLM call. Calibrated for BAAI/bge-base-en-v1.5 on 2026-12-05 with
# scripts/retrieval_calibration (99 questions, hand-labeled chunks); re-run it when the embedding
# model changes, since scores are model-specific.
#   - bge scores even unrelated text at 0.40-0.60, so the old 0.30 never filtered anything.
#   - 0.55 kept all 53 answerable English questions (lowest top-1 score 0.587) and stopped 24 of
#     38 unanswerable ones (12 of 15 off-topic). Above ~0.58 answerable questions start to be refused.
#   - Per-chunk filtering is weak: relevant and irrelevant chunks overlap (irrelevant p90 0.725 vs
#     relevant median 0.726), so this mostly acts as a per-question gate. At 0.55 it dropped 1 of
#     112 relevant chunks.
_MIN_SCORE = 0.55
_NOT_ARCHIVED = {"status": {"$ne": "archived"}}


def pinecone_query(
    employee_question: str,
    top_k: int = 5,
    employee_namespace: str | None = None,
    query_vector=None,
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

    Returns:
        list[dict]: Ranked matches with ``text``, ``retrieval_score``,
        ``document_id``, and ``chunk_index``.  Empty when nothing useful
        was found.
    """
    query_embedded = query_vector if query_vector is not None else encoder_model.encode(employee_question)
    response = index.query(
        vector=query_embedded.tolist(),
        top_k=top_k,
        include_metadata=True,
        namespace=employee_namespace,
        # Exclude archived chunks in Pinecone, so they no longer take top_k slots that the check
        # below then empties. "$ne" also matches chunks without a status, which the check below
        # treats as ready too (verified on the live index).
        filter=_NOT_ARCHIVED,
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
        docs.append({
            "text": match.metadata["text"],
            "retrieval_score": match.score,
            "document_id": match.metadata["document_id"],
            "chunk_index": match.metadata["chunk_index"],
        })

    return docs


if __name__ == '__main__':
    query_test = pinecone_query("purpose and scope", employee_namespace="supplycmd")
    print(query_test)
