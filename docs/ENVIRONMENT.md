# Environment Variables

Copy `.env.example` to `.env` and fill in real values, or export these
variables in your shell/deployment environment before running the app.

| Variable | Required | Description |
|---|---|---|
| `PINECONE_API_KEY` | **Yes** | API key for the Pinecone project hosting the index in `PINECONE_INDEX`. Read by `app/vector_database/pinecone_client.py`. **This did not exist in the original project** — the key was previously hardcoded in source. See `docs/SECURITY_NOTE.md`. |
| `PINECONE_INDEX` | No | Pinecone index to read and write. Default `hr-m3` (1024 dims, `BAAI/bge-m3` vectors). Must match `EMBEDDING_MODEL`. The original `hr` index (768 dims, `BAAI/bge-base-en-v1.5`) is kept for rollback. |
| `EMBEDDING_MODEL` | No | Sentence-transformers model for chunks, questions and the chunker's token counts. Default `BAAI/bge-m3` (multilingual). To roll back, set `BAAI/bge-base-en-v1.5` together with `PINECONE_INDEX=hr`. Changing it requires re-embedding (`python -m scripts.migrate_embeddings`) and recalibrating (`scripts/retrieval_calibration`). |
| `EMBEDDING_PRECISION` | No | `int8` (default) runs the compressed `BAAI/bge-m3`: about 0.9 GB of memory instead of 2.2 GB, and much faster on a CPU. `full` runs the original weights. Both use the same Pinecone index, so switching needs no re-embedding. The Docker image contains only one of them: choose it with `docker build --build-arg EMBEDDING_PRECISION=full`, not in `.env`. Ignored for other models. |
| `SMTP_HOST` | No | SMTP server for invitation emails. Default `smtp.gmail.com`. |
| `SMTP_PORT` | No | `587` (STARTTLS, default) or `465` (SSL). If one can't be reached the other is tried automatically. |
| `SMTP_USER` | For email | Mailbox login, e.g. `you@gmail.com`. If unset, no email is sent and the admin copies the invite link from the dialog instead. |
| `SMTP_PASSWORD` | For email | For Gmail, a 16-character [app password](https://myaccount.google.com/apppasswords) (requires 2-Step Verification), not your normal password. |
| `SMTP_FROM` | No | Sender address. Defaults to `SMTP_USER`; Gmail only allows your own address or a verified alias. |
| `SUPPORT_EMAIL` | No | Where replies to invitation and password-reset emails go, e.g. `support@yourdomain.com`. Defaults to the sender. |
| `APP_BASE_URL` | No | Public URL of the frontend, used to build invite links, the links in the weekly report and reminder emails, and the address Google and Microsoft send people back to (`APP_BASE_URL/auth/callback`). Default `https://numeric-oven-suitcase.ngrok-free.dev`. |
| `LLM_CACHE_ENABLED` | No | `false` turns the chat answer cache off. Default on. Needs the table from `app/database/migrations/001_llm_response_cache.sql` and the `sources` column from `005_llm_response_cache_sources.sql`; without them chat still works and the cache just misses. |
| `LLM_PROVIDER` | No | Which service runs the LLM calls: `openrouter` (default, uses `OPENAI_API_KEY`) or `groq` (uses `GROQ_API_KEY`). Groq's free plan is for testing only: about 100 requests a day and 8,000 tokens a minute per model. The models of each are in `app/llm_provider.py`. |
| `GROQ_API_KEY` | With `groq` | API key from https://console.groq.com. |
| `ANALYSIS_MODEL` | No | OpenRouter model for the background conversation analysis. Default `google/gemini-2.5-flash-lite`, with `openai/gpt-oss-20b` as fallback. Uses `OPENAI_API_KEY`, like chat. Conversations whose analysis failed can be analysed later with `python scripts/backfill_analysis.py`. |
| `LLM_CACHE_SEMANTIC` | No | `false` keeps only exact-question hits. Default on. |
| `LLM_CACHE_TTL_HOURS` | No | How long a cached answer may be reused. Default `168` (7 days). |
| `SCHEDULED_EMAILS_ENABLED` | No | `false` stops the app from sending the weekly HR report and document review reminders (Pro and Max plans). Default on. Turn it off when the emails are sent by `python scripts/send_scheduled_emails.py` from cron instead, or on a copy of the app that shares the production database. |
| `SCHEDULED_EMAILS_INTERVAL_SECONDS` | No | How often the app checks whether a report or reminder is due. Default `600` (10 minutes), minimum `60`. |
| `TEST_EMAIL_RATE_PER_HOUR` | No | How many test copies of the weekly report one person can email themselves per hour. Default `5`. |
| `APPROVED_ANSWERS_ENABLED` | No | `false` stops chat from giving HR's approved answers (Pro and Max plans); every question then goes to the assistant as before. Default on. Needs the tables from `app/database/migrations/011_approved_answers.sql`; without them chat still works and simply finds no approved answer. |
| `APPROVED_ANSWERS_CLOSE_MATCHES` | No | `false` gives an approved answer only when the question matches one of its questions word for word (after normalising case and punctuation). Default on: a reworded question (similarity at least `0.75`) gets it too, after a one-word check by `google/gemini-2.5-flash-lite` that both ask the same thing. If that check fails or times out, only exact matches are used. Calibrated with `python -m scripts.approved_answers_calibration.run --llm`. |
| `ANSWER_CHECK_RATE_PER_HOUR` | No | How many questions one HR user or admin can test with "Try a question" on the Approved answers page per hour. Default `60`. |
| `SSO_PROVIDERS` | No | Which "Continue with ..." buttons the sign-in page shows (Max plan): `google`, `azure` (Microsoft) or `google,azure`. Default empty: no buttons, and admins can't turn the feature on. Each provider must also be set up in Supabase first; see `docs/SSO_SETUP.md`. |
| `SLACK_CLIENT_ID`, `SLACK_CLIENT_SECRET`, `SLACK_SIGNING_SECRET` | No | The Slack app employees ask from (Max plan), from its "Basic Information" page. Without all of them and `SLACK_TOKEN_KEY`, Slack is off. See `docs/SLACK_SETUP.md`. |
| `SLACK_TOKEN_KEY` | With Slack | Encrypts the Slack tokens stored in the database. Make one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Keep it: with a different key every company has to connect Slack again. |
| `AUDIT_LOG_ENABLED` | No | `false` stops the app from writing the audit log. Default on. The log is written on every plan (so a company that upgrades already has its history); only reading it needs Max. Needs the table from `app/database/migrations/013_audit_log_and_sso.sql`; without it actions still work and nothing is recorded. |
| `AUDIT_RETENTION_DAYS` | No | Audit log entries older than this are removed (checked at most every 6 hours). Default `365`; `0` keeps them forever. |

Using Resend's SMTP instead of Gmail: `SMTP_HOST=smtp.resend.com`, `SMTP_PORT=465`,
`SMTP_USER=resend` (the literal word), `SMTP_PASSWORD=<API key>`, and `SMTP_FROM` on a
domain verified in Resend. Until a domain is verified, Resend only delivers to the
account owner's own address. The server logs a warning at startup when these
settings can't work together.

## Not environment-configurable (unchanged from original)

The following values remain hardcoded in source, exactly as in the
original project, since changing them was out of scope for this
reorganization:

- Pinecone namespace: `"__default__"` (`insertion.py`)
- n8n webhook URLs (`app/vector_database/llm_response/LLM.py`):
  - `webhook_url` — main chat webhook
  - `webhook_greeting_url` — greeting webhook
- Chunk size: `max_tokens=256` (`Parse_Documents.py`); the tokenizer follows `EMBEDDING_MODEL`

If you want these configurable via environment variables too, that would
be a behavior-preserving follow-up change, but it was not requested and
was not made here.
