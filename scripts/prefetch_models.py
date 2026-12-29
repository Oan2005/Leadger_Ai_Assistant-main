"""Downloads the models the app loads at runtime into the Hugging Face cache (HF_HOME), so a fresh
container starts without fetching about 1 GB on its first request. Run at image build time (Dockerfile).

    python scripts/prefetch_models.py
"""
import os
import sys
import time


def main() -> int:
    name = os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3")
    started = time.time()

    # Embedding model (app/RAG/embedding/embedding_model.py) and its tokenizer, which the chunker
    # also uses (app/RAG/chunking/Parse_Documents.py).
    from transformers import AutoTokenizer

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from app.RAG.embedding.embedding_model import EMBEDDING_MODEL_NAME, encoder_model

    encoder_model.encode("ready?")  # fails the build if the model can't run
    AutoTokenizer.from_pretrained(name)
    print(f"embedding model {EMBEDDING_MODEL_NAME} ready ({time.time() - started:.0f} s)")

    # Docling's PDF pipeline (layout, table structure and OCR models). Word, PowerPoint, Excel, HTML
    # and Markdown need no models. If this API changes, uploads still work: Docling then downloads
    # the models on the first PDF instead.
    try:
        from docling.datamodel.base_models import InputFormat
        from docling.document_converter import DocumentConverter

        DocumentConverter().initialize_pipeline(InputFormat.PDF)
        print(f"docling PDF models ready ({time.time() - started:.0f} s)")
    except Exception as e:  # noqa: BLE001
        print(f"WARNING: docling models not prefetched ({type(e).__name__}: {e}); "
              "they will download on the first PDF upload", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
