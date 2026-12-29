# Retrieval threshold calibration

Sets `_MIN_SCORE` in `app/RAG/vector_database/query.py`. That is the cosine score a chunk needs to reach the LLM. When no chunk passes it, the chat route skips the LLM. Greetings and thanks then get a friendly reply (`app/RAG/small_talk.py`), and everything else gets the "contact HR" reply.

```
python -m scripts.retrieval_calibration.run            # embed + query Pinecone (read-only), then report
python -m scripts.retrieval_calibration.run --cached   # report again on the last retrieval
```

Run it from the repository root with the real `.env`. It only reads: no writes to Pinecone or the database, and no LLM calls.

## Files

- `questions.py`: 99 questions for the `leadger` and `supplycmd` namespaces. 30 are real questions from the `conversations` table and the rest are synthetic. Each one has a kind:
  - `A`: answerable from that namespace's documents
  - `U`: sounds like an HR or IT question, but no document covers it
  - `O`: off-topic, chit-chat or abuse
  - `AR-*`: Arabic, reported separately
- `questions_ar.py`: 64 Arabic translations of English questions (44 answerable, 20 unanswerable). They share the English question's kind and labels.
- `gold.py`: hand labels listing the chunks that help answer each `A` question. A label is a document abbreviation plus a chunk index (`LV3` is chunk 3 of the leave policy).

## Choosing the threshold

Choose the highest threshold that refuses no answerable question, then leave some margin below the weakest one. Refusing a covered question costs more than letting an unanswerable one through, because the LLM still declines questions its documents don't answer.

The same script also sets `RETRIEVAL_FULL_SUPPORT` in `app/RAG/confidence.py`: the strongest unanswerable question's score plus a small margin.

| Date | Model | Threshold | Full support | Answerable refused | Unanswerable kept from the LLM |
|---|---|---|---|---|---|
| 2026-12-29 | `BAAI/bge-m3` compressed to int8 (index `hr-m3`, full-model vectors) | 0.45 | 0.58 | 13 of 50, same as or fewer than the full model at 0.47 (17); labels predate the re-uploaded documents | 17 of 28 |
| 2026-12-11 | `BAAI/bge-m3` (index `hr-m3`) | 0.47 | 0.58 | 1 of 97 (an Arabic outlier) | 30 of 58 |
| 2026-12-05 | `BAAI/bge-base-en-v1.5` (index `hr`) | 0.55 | 0.68 | 0 of 53 (English only) | 24 of 38 |

With bge-m3, the best chunk is relevant for 39 of 44 Arabic questions, versus 1 of 44 with the English-only model.

## When to re-run

Re-run when any of these change:

- **The embedding model.** Scores are specific to each model, so the number will move.
- **Chunking**, including lowercasing. Chunk indices may shift, so check `gold.py` first.
- **Re-uploaded documents.** They get new document IDs. The report warns about this, and `DOCS` in `gold.py` needs updating.
