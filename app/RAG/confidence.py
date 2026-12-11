"""
confidence
==========

The confidence shown with an answer, stored with the conversation and used by the response cache.

It blends two signals:

* retrieval support: how strongly the best chunk matched the question. A linear ramp from 0 at the
  relevance threshold (no chunk passes below it) to 1 at RETRIEVAL_FULL_SUPPORT.
* the LLM's own rating of how well the documents it was given support its answer.

The blend is their product, so an answer is only "well supported" when the documents match the
question strongly AND the model says they back its answer. Measured on the O7 benchmark answers
(2026-12-05), the LLM's rating alone flipped between 0.0 and 1.0 for the same refusal and rated
answers from loosely related chunks at 0.75-0.85; retrieval alone cannot tell when the model found
the chunks insufficient. Calibrate RETRIEVAL_FULL_SUPPORT with scripts/retrieval_calibration.
"""
from app.RAG.vector_database.query import _MIN_SCORE

# Top-1 score from which retrieval fully supports an answer. In the calibration set (bge-base-en-v1.5,
# 2026-12-05) no unanswerable question scored above 0.643, and every answerable one at or above
# 0.65 had a relevant chunk retrieved; 0.68 leaves a margin.
RETRIEVAL_FULL_SUPPORT = 0.68

# Part of the cache fingerprint: bump when the formula changes, so answers stored with confidence
# computed the old way are not served.
VERSION = "llm-x-retrieval-ramp-v1"


def retrieval_support(top_score: float) -> float:
    """0 at the relevance threshold, rising linearly to 1 at RETRIEVAL_FULL_SUPPORT."""
    span = RETRIEVAL_FULL_SUPPORT - _MIN_SCORE
    return min(1.0, max(0.0, (top_score - _MIN_SCORE) / span))


def blended_confidence(llm_confidence: float, docs: list[dict]) -> float:
    """The answer's confidence given the LLM's own rating and the chunks it was given."""
    if not docs:
        return 0.0
    top_score = max(float(d["retrieval_score"]) for d in docs)
    return round(float(llm_confidence) * retrieval_support(top_score), 3)
