"""Calibrates approved-answer matching (app/RAG/approved_answers.py).

    python -m scripts.approved_answers_calibration.run            # embeddings only (no LLM calls)
    python -m scripts.approved_answers_calibration.run --llm      # also the LLM check, as in production

Reports, for each test question in cases.py, the closest approved answer in its language and its
similarity, then for a range of thresholds how many rewordings would reach the LLM check and how
many wrong answers would. With --llm it runs approved_answers.select() exactly as chat does and
counts wrong answers (must be 0) and rewordings served.
"""
import sys

from app.RAG import approved_answers as aa
from app.RAG.embedding.embedding_model import encoder_model
from app.RAG.language import reply_language
from scripts.approved_answers_calibration.cases import APPROVED, TESTS

N = None


def embed(text: str):
    return aa.unit(encoder_model.encode(aa.normalize(text) or text))


def build() -> dict[str, list[aa.Approved]]:
    by_language: dict[str, list[aa.Approved]] = {}
    for key, (questions, answer) in APPROVED.items():
        phrasings = tuple(aa.Phrasing(key, q, aa.normalize(q), embed(q)) for q in questions)
        by_language.setdefault(reply_language(answer), []).append(aa.Approved(key, answer, phrasings))
    return by_language


def main(argv: list[str]) -> int:
    use_llm = "--llm" in argv
    answers = build()
    rows = []
    for question, ok in TESTS:
        vector = embed(question)
        pool = answers.get(reply_language(question), [])
        best = max(
            ((float(sum(a * b for a, b in zip(vector, p.embedding))), approved.answer_id, aa.covers(aa.normalize(question), approved))
             for approved in pool for p in approved.phrasings),
            default=(0.0, N, False),
        )
        rows.append((question, ok, vector, pool, best))

    print("Closest approved answer per test (similarity, = when its numbers and qualifiers are covered):")
    for question, ok, _, _, (sim, key, intent) in sorted(rows, key=lambda r: -r[4][0]):
        expected = key in ok
        print(f"  {sim:.3f} {'=' if intent else 'x'} {'ok ' if expected else 'BAD'} {key or '-':18} {question}")

    print("\nThreshold sweep (before the LLM check): rewordings reaching the check / wrong candidates reaching it")
    for threshold in (0.70, 0.72, 0.75, 0.78, 0.80, 0.82, 0.85, 0.88, 0.90):
        reach_good = reach_bad = 0
        for question, ok, _, _, (sim, key, intent) in rows:
            if sim >= threshold and intent:
                if key in ok and key is not N:
                    reach_good += 1
                else:
                    reach_bad += 1
        print(f"  {threshold:.2f}: {reach_good:3d} good, {reach_bad:3d} would need the LLM to refuse")

    if not use_llm:
        return 0

    print(f"\nWith the LLM check (threshold {aa.CANDIDATE_SIMILARITY}, up to {aa.MAX_CHECKS} checks):")
    wrong = served = reworded = 0
    for question, ok, vector, pool, _ in rows:
        hit = aa.select(question, vector, pool, aa.llm_says_same)
        got = hit.answer_id if hit else N
        if got not in ok:
            wrong += 1
            print(f"  WRONG  got {got!s:18} expected {sorted(map(str, ok))}  {question}")
        elif got is not N:
            served += 1
            if hit.kind == "close":
                reworded += 1
                print(f"  served {got:18} ({hit.similarity:.3f}) {question}")
    wanted = sum(1 for _, ok in TESTS if ok - {N})
    print(f"\n{len(TESTS)} tests: {wrong} wrong, {served} of {wanted} answerable served ({reworded} rewordings).")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
