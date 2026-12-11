"""
pinecone_client
================

Initializes the shared Pinecone client and index handle used by
`pincecone_operations.py` and `query.py`.

SECURITY NOTE (deviation from "no logic changes", approved by project
owner — see docs/SECURITY_NOTE.md):
    The original file had a live Pinecone API key hardcoded in plain
    text. It has been replaced here with a read from the
    `PINECONE_API_KEY` environment variable. This changes *where the
    key comes from*, not any runtime behavior of the client/index
    once the variable is set — see docs/ENVIRONMENT.md for setup.
    The `index.describe_index_stats()` call on import, and the index
    name "hr", are preserved exactly as in the original.
"""

import os,logging
from pinecone import Pinecone, ServerlessSpec
from dotenv import load_dotenv
from app.RAG.vector_database.pinecone_errors import http_status
logger = logging.getLogger(__name__)
# load .env keys
load_dotenv()
pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
# hr-m3 holds BAAI/bge-m3 vectors (1024 dims); the original "hr" index (bge-base-en-v1.5, 768)
# is kept unchanged for rollback. Must match EMBEDDING_MODEL (see app/RAG/embedding/embedding_model.py).
INDEX_NAME = os.getenv("PINECONE_INDEX", "hr-m3")
index = pc.Index(INDEX_NAME)


# def create_namespace(namespace: str):
#     namespace = namespace.strip().lower()
#
#     try:
#         # Get existing namespaces
#         namespaces = index.list_namespaces().namespaces
#
#         # Check if namespace already exists
#         check = [
#             name for name in namespaces
#             if namespace == name.name
#         ]
#
#         if len(check) == 1:
#             return False
#
#         # Create namespace
#         request = index.create_namespace(name=namespace)
#
#         if request.name == namespace:
#             return True
#
#         raise RuntimeError(
#             "Namespace creation returned an unexpected response."
#         )
#
#     except Exception:
#         logger.exception(
#             "Error occurred during namespace creation: %s",
#             namespace
#         )
#         raise
def _namespace_names(response):
    """Yield namespace names from ``index.list_namespaces()``, which returns a generator of pages
    in the installed SDK (older SDKs returned one page). Reading ``.namespaces`` straight off the
    generator found nothing, so the duplicate check below never matched."""
    pages = [response] if hasattr(response, "namespaces") or isinstance(response, dict) else response
    for page in pages:
        items = page.get("namespaces", []) if isinstance(page, dict) else (getattr(page, "namespaces", None) or [])
        for ns in items:
            yield ns.get("name") if isinstance(ns, dict) else getattr(ns, "name", None)


def namespace_exists(namespace: str) -> bool:
    namespace = namespace.strip().lower()
    return any(name == namespace for name in _namespace_names(index.list_namespaces(prefix=namespace)))


def create_namespace(namespace: str):
    """Create the company's namespace. Returns False when it already exists, so a new company
    never shares (and reads) another company's vectors."""
    namespace = namespace.strip().lower()
    try:
        if namespace_exists(namespace):
            return False
        index.create_namespace(name=namespace)
        return True
    except Exception as e:
        # Another signup created it between the check and the create.
        if http_status(e) == 409:
            return False
        raise Exception(f"error occured during namespace creation as {e}")



def connect_to_namespace(namespace:str):
    try:
        if pc.has_index(namespace):
            return pc.Index(namespace)
        else:
            return "index does not exist. please double check the index name before connecting"
    except Exception as e:
        print(e)
        raise f"error occured during connecting to namespace as {e}"






