# Approved answers calibration

Sets how `app/RAG/approved_answers.py` decides that an employee's question should get an answer HR approved. The risk is one-sided. Serving an approved answer to a question that only *sounds* similar gives the employee a confident, wrong answer with an "Approved by HR" badge. Missing a rewording only means the assistant answers from the documents as usual.

```
PYTHONIOENCODING=utf-8 python -m scripts.approved_answers_calibration.run         # similarity only (no LLM calls)
PYTHONIOENCODING=utf-8 python -m scripts.approved_answers_calibration.run --llm   # the full check chat uses
```

Run it from the repository root. It embeds with the real `EMBEDDING_MODEL`. `--llm` also calls OpenRouter with `OPENAI_API_KEY` (about 50 short calls). Nothing is written. It exits 1 if any approved answer is served to a question it shouldn't get.

## Files

- `cases.py`:
  - 20 made-up approved answers: 14 English and 6 Arabic.
  - 81 labelled test questions. These are rewordings, near-misses (same topic, different group, amount or condition, such as "after probation" against "during probation"), personal-record questions, other topics and two prompt-injection attempts.
  - Each test lists the answers it may get. `None` means the assistant should answer.
- `run.py`:
  - Prints the closest approved answer for each test.
  - Prints a threshold sweep.
  - With `--llm`, runs the real `select()` and reports what was served, the number of LLM checks and their latency.

## How a question is matched

1. **Exact:** the normalised question equals one of the approved questions. This is always served.
2. **Close:**
   - The best similarity to any of the answer's questions must be at least `CANDIDATE_SIMILARITY`.
   - `covers()` must pass: every number and qualifier in the question (such as "part-time" or "after probation") must appear in the approved questions or the answer.
   - `google/gemini-2.5-flash-lite` must then reply `SAME`. At most `MAX_CHECKS` candidates are checked per question.

Similarity alone is not safe. "What is the notice period after probation?" scores 0.95 against the approved "during probation" question.

| Date | Model | Threshold | Wrong answers served | Answerable served | LLM check latency |
|---|---|---|---|---|---|
| 2026-12-24 | `BAAI/bge-m3` + `google/gemini-2.5-flash-lite` | 0.75 | 0 of 81 (stable over 3 runs) | 23 of 38 (20 of them rewordings) | median 348 ms, p90 401 ms |

Answerable questions that aren't served still get the assistant's normal answer. To cover a rewording the check refuses, HR adds it as another question on the approved answer. "Try a question" on the Approved answers page shows what an employee would get.
