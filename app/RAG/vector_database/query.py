"""
query
=====

Handles similarity search against the Pinecone index for a user
question.
"""

from app.RAG.embedding.embedding_model import encoder_model
from app.RAG.vector_database.pinecone_client import index

# Minimum score threshold — matches below this are considered irrelevant
_MIN_SCORE = 0.30


def pinecone_query(employee_question: str, top_k: int = 5, employee_namespace: str | None = None) -> list[dict]:
    """
    Embed a user question and retrieve the top-k most similar chunks.

    Returns an empty list when no matches exist or all scores are below
    the relevance threshold, so callers can handle the no-documents case
    without catching exceptions.

    Args:
        employee_question: The user's question text.
        top_k: Number of top matches to retrieve (default 5).
        employee_namespace: Pinecone namespace to search within.

    Returns:
        list[dict]: Ranked matches with ``text``, ``retrieval_score``,
        ``document_id``, and ``chunk_index``.  Empty when nothing useful
        was found.
    """
    query_embedded = encoder_model.encode(employee_question)
    response = index.query(
        vector=query_embedded.tolist(),
        top_k=top_k,
        include_metadata=True,
        namespace=employee_namespace,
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
