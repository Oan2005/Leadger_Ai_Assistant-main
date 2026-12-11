"""
Calibrate the retrieval relevance threshold (app/RAG/vector_database/query.py: _MIN_SCORE).

Read-only: embeds each calibration question with the app's embedding model, queries the live
Pinecone index with the threshold switched off, and compares the scores with the hand labels in
gold.py. Nothing is written to Pinecone or the database, and no LLM is called.

    python -m scripts.retrieval_calibration.run              # retrieve and report
    python -m scripts.retrieval_calibration.run --cached     # report on the last retrieval

Re-run whenever the embedding model, chunking or the documents change: scores are model-specific.
"""
import argparse
import json
import os
import sys
import tempfile

from .gold import DOCS, GOLD
from .questions import QUESTIONS
from .questions_ar import AR

TOP_K = 5  # what the chat route sends to the LLM (_TOP_K)
CACHE = os.path.join(tempfile.gettempdir(), "leadger_retrieval_calibration.json")


def retrieve():
    from app.RAG.embedding.embedding_model import encoder_model
    from app.RAG.response_cache import normalize_question
    from app.RAG.vector_database.pinecone_client import index

    kind_of = {(ns, q): k for ns, q, k, _ in QUESTIONS}
    questions = [(ns, q, k, src, (ns, q)) for ns, q, k, src in QUESTIONS if not k.startswith("AR")]
    # Arabic translations of English questions: same kind, same labels (gold key is the English one).
    questions += [(ns, q, kind_of[(ns, en)], "arabic", (ns, en)) for ns, q, en in AR]

    rows = []
    for namespace, question, kind, source, gold_key in questions:
        vector = encoder_model.encode(normalize_question(question) or question)  # as the chat route does
        response = index.query(vector=vector.tolist(), top_k=TOP_K, include_metadata=True,
                               namespace=namespace, filter={"status": {"$ne": "archived"}})
        rows.append({
            "namespace": namespace, "question": question, "kind": kind, "source": source, "gold_key": list(gold_key),
            "matches": [{"score": m.score, "chunk": f'{DOCS.get(m.metadata["document_id"][:8], "?")}{int(m.metadata["chunk_index"])}'}
                        for m in response.matches],
        })
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False)
    return rows


def report(rows):
    unknown = {m["chunk"] for r in rows for m in r["matches"] if m["chunk"].startswith("?")}
    if unknown:
        print("WARNING: chunks from documents not in gold.DOCS were retrieved (re-uploaded documents?). "
              "Update DOCS and the labels before trusting these numbers.\n")
    for r in rows:
        r["gold"] = GOLD.get(tuple(r["gold_key"]), set())
        for m in r["matches"]:
            m["relevant"] = m["chunk"] in r["gold"]
    top1 = lambda r: r["matches"][0]["score"] if r["matches"] else 0.0  # noqa: E731
    lang = lambda r: "ar" if r["source"] == "arabic" or r["kind"].startswith("AR") else "en"  # noqa: E731

    scored = [r for r in rows if r["kind"] in ("A", "U", "O")]  # AR-A/AR-O: older hand-written Arabic extras
    answerable = [r for r in scored if r["kind"] == "A"]
    unanswerable = [r for r in scored if r["kind"] in ("U", "O")]
    for code, label in (("en", "English"), ("ar", "Arabic")):
        a = [r for r in answerable if lang(r) == code]
        u = [r for r in unanswerable if lang(r) == code]
        hit = sum(any(m["relevant"] for m in r["matches"]) for r in a)
        first = sum(bool(r["matches"]) and r["matches"][0]["relevant"] for r in a)
        print(f"{label}: {len(a)} answerable ({hit} with a relevant chunk in the top {TOP_K}, {first} ranked first), "
              f"{len(u)} unanswerable")

    print("\nThreshold | answerable refused (en / ar) | unanswerable reaching the LLM (en / ar)")
    for t in [x / 100 for x in range(30, 71)]:
        refused = [r for r in answerable if top1(r) < t]
        passed = [r for r in unanswerable if top1(r) >= t]
        print(f"   {t:.2f}   | {len(refused):3}/{len(answerable)} ({sum(lang(r) == 'en' for r in refused)} / "
              f"{sum(lang(r) == 'ar' for r in refused)})            | {len(passed):3}/{len(unanswerable)} "
              f"({sum(lang(r) == 'en' for r in passed)} / {sum(lang(r) == 'ar' for r in passed)})")

    print("\nWeakest answerable:", [(round(top1(r), 3), r["question"].strip()) for r in sorted(answerable, key=top1)[:5]])
    print("Strongest unanswerable:", [(round(top1(r), 3), r["question"].strip()) for r in sorted(unanswerable, key=top1)[-5:]])

    relevant = sorted(m["score"] for r in answerable for m in r["matches"] if m["relevant"])
    irrelevant = sorted(m["score"] for r in answerable for m in r["matches"] if not m["relevant"])
    pct = lambda xs, p: xs[min(len(xs) - 1, int(p * len(xs)))]  # noqa: E731
    print(f"\nChunks in the top {TOP_K} of answerable questions: {len(relevant)} relevant, {len(irrelevant)} irrelevant")
    print(f"  relevant   min {relevant[0]:.3f}  p10 {pct(relevant, .1):.3f}  median {pct(relevant, .5):.3f}")
    print(f"  irrelevant median {pct(irrelevant, .5):.3f}  p90 {pct(irrelevant, .9):.3f}  max {irrelevant[-1]:.3f}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cached", action="store_true", help="reuse the last retrieval instead of querying Pinecone")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.cached:
        with open(CACHE, encoding="utf-8") as f:
            rows = json.load(f)
    else:
        rows = retrieve()
    report(rows)


if __name__ == "__main__":
    main()
