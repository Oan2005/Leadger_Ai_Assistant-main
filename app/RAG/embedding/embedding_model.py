"""
embedding_model
================

Loads the embedding model (EMBEDDING_MODEL, default `BAAI/bge-m3`) once at
import time and uses it to embed chunk text for storage in Pinecone.

Note: The same `embedding_model` instance is imported directly by
`app.vector_database.query` to embed user questions at query time,
ensuring embedding space consistency between ingestion and retrieval.

Dependencies:
    - sentence_transformers.SentenceTransformer

Input:
    - chunks: list of `Final_Document`-like objects with `.id` and
      `.metadata["text"]`.

Output:
    - list[dict]: Pinecone-ready vector records with `id`, `values`,
      and `metadata`. NOTE: the first element of the returned list is
      always an empty `{}` placeholder (existing behavior — callers
      such as `main.py` slice it off with `embedd_docs[1:]`).
"""

import os

from sentence_transformers import SentenceTransformer
from transformers import logging
logging.set_verbosity_error()
# Multilingual (Arabic and English), 1024 dims; must match the Pinecone index in PINECONE_INDEX.
# Chosen 2026-12-11 over bge-base-en-v1.5 (English-only) with scripts/retrieval_calibration: the best
# chunk was relevant for 39 of 44 Arabic test questions, versus 1 of 44. To roll back, set
# EMBEDDING_MODEL=BAAI/bge-base-en-v1.5 and PINECONE_INDEX=hr together.
EMBEDDING_MODEL_NAME = os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3")
encoder_model = SentenceTransformer(EMBEDDING_MODEL_NAME)


def embedd_chunks(chunks: list):
    """
    Embed a list of document chunks into Pinecone-ready vector records.

    Uses batch encoding so all texts are processed in a single forward
    pass through the transformer, which is significantly faster than
    encoding each chunk individually.

    Returns:
        list[dict]: A list beginning with an empty placeholder dict,
        followed by one ``{"id", "values", "metadata"}`` record per input
        chunk. (Existing placeholder behaviour preserved for callers that
        slice with ``[1:]``.)
    """
    if not chunks:
        return [{}]

    texts = [chunk.metadata["text"] for chunk in chunks]
    vectors = encoder_model.encode(texts, batch_size=32, show_progress_bar=False)

    rag = [{}]
    for chunk, vec in zip(chunks, vectors):
        rag.append({
            "id": chunk.id if chunk.id else "",
            "values": vec.tolist(),
            "metadata": chunk.metadata,
        })
    return rag
