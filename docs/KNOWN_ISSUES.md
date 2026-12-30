# Known Issues (Pre-Existing, Intentionally Untouched)

These are quirks/bugs present in the **original** project. Per the
reorganization brief ("do not change any business logic/behavior"),
**none of these were fixed**. They're documented here so they're visible
rather than silently inherited.

## 1. `embedd_chunks` returns a leading empty placeholder

`app/embedding/embedding_model.py::embedd_chunks` initializes
`rag = [{}]` and appends to it, so the returned list always has an empty
dict at index 0. Callers compensate by slicing `[1:]`
(see `api.py`'s `/upload` endpoint and `insert_chunks(embedd_docs[1:])`).
If `embedd_chunks`'s output is ever used elsewhere without the same
slicing convention, this will silently insert a malformed record.

## 2. `extract_pdf` is broken and unused

`app/ingestion/extraction_process.py::extract_pdf` has a bug:
`text += page` appends the `PdfReader` page object (not `content`, the
extracted text) to a string, which would raise a `TypeError` if this
function were ever called. It is **not called anywhere in the active
`/upload` pipeline** — `extract_to_objects` (Docling-based) is used
instead. `extract_txt` and `extract_word` are similarly unused by the
current pipeline but do not have the same bug.

## 3. `clean_text` docstring doesn't match its logic

`app/ingestion/clean_text.py::clean_text` computes
`puncuations = string.punctuation` but never uses that variable. The
actual filtering only removes `*` characters (not all punctuation) and
lowercases the rest.

## 4. `Parse_Doc_for_Rag` has an unused intermediate variable

In `app/chunking/Parse_Documents.py`, the line
`Object_chunk = vectors.append(...)` assigns the (always `None`) return
value of `list.append()` to a variable that is never read. Harmless, but
preserved as-is rather than simplified, per the "no logic changes" rule.

## 5. `/upload` writes files to the current working directory

`api.py`'s `/upload` endpoint saves the uploaded file using
`open(file.filename, "wb")` — the **original client-provided filename**,
written relative to wherever the process's CWD happens to be, with no
path sanitization and no collision handling (concurrent uploads with the
same filename will overwrite each other). This is unchanged from the
original.

## 6. `Dockerfile` has a `WORKDIR` typo

`WORKDIR / app` (note the space) creates/uses a directory literally
named `app` at the filesystem root, rather than `/app`. The container
still builds and runs, since all subsequent Docker instructions are
relative to whatever `WORKDIR` resolves to — but this is almost
certainly not what was intended. See `docs/SETUP.md`.

## 7. `requierments.txt` filename typo

Kept as-is (not renamed to `requirements.txt`) since the `Dockerfile`
explicitly references this exact filename, and renaming it without also
updating the `Dockerfile` would break the build — and updating the
`Dockerfile` reference was outside the scope of "reorganize without
changing functionality" for this pass.

## 8. Scanned PDFs: Arabic is not reliable yet (found 2026-12-29)

Scans are read with Tesseract (`app/RAG/ingestion/extraction_process.py`). Clean English scans work.
Still open, from test pages run through the app's own reading and chunking code:

- **Arabic numbers can come out wrong.** In a 150 dpi scan "21 days" became "1", with some stray Latin
  letters in the text. At 300 dpi most numbers were right, but some single-digit percentages were not
  ("7%" became "907").
- **Arabic-Indic digits** (U+0660 to U+0669) are often misread or lost.
- **A word can be misread** as stray Latin letters, for example the Arabic word for "receives" became
  "Gb gall".

Fixed 2026-12-30: pages mixing English and Arabic lost all their text, and Arabic next to an English
column came out as scrambled words (`extraction_process.py`, `ocr_lines.py`).

Since 2026-12-30 the Documents page warns the admin when an uploaded PDF has scanned pages, and refuses a
scan no text could be read from (`app/RAG/ingestion/scan_check.py`).
A scanned page that gives no text inside a longer document is only covered by the general warning.

Until this is solved, prefer the original Word file or a PDF with selectable text for Arabic policies.
