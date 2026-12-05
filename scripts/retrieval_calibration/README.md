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
- `gold.py`: hand labels listing the chunks that help answer each `A` question. A label is a document abbreviation plus a chunk index (`LV3` is chunk 3 of the leave policy).

## Choosing the threshold

Choose the highest threshold that refuses no answerable question, then leave some margin below the weakest one. Refusing a covered question costs more than letting an unanswerable one through, because the LLM still declines questions its documents don't answer.

Result on 2026-12-05 with `BAAI/bge-base-en-v1.5`:

- 0.55 refuses 0 of 53 answerable questions. It keeps 24 of 38 unanswerable ones away from the LLM, 12 of them off-topic.
- The weakest answerable questions are vague ones like "purpose and scope", with a top score of 0.587–0.599.
- Arabic questions retrieve almost nothing relevant: 1 of 6 has a relevant chunk in the top 5. This model is English-only.

## When to re-run

Re-run when any of these change:

- **The embedding model** (for example, the planned multilingual model). Scores are specific to each model, so the number will move.
- **Chunking**, including lowercasing. Chunk indices may shift, so check `gold.py` first.
- **Re-uploaded documents.** They get new document IDs. The report warns about this, and `DOCS` in `gold.py` needs updating.
