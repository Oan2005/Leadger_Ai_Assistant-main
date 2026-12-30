"""
insertion
=========

Upserts embedded chunks into the Pinecone index, using the shared
`index` handle from `pinecone_client`.
"""

from app.RAG.vector_database.pinecone_client import connect_to_namespace,index
from fastapi import HTTPException


def status_documents(document_id: str, namespace_name: str):
    try:
        # Validate input
        if not document_id:
            raise HTTPException(
                status_code=400,
                detail="Document ID is required."
            )

        if not namespace_name:
            raise HTTPException(
                status_code=400,
                detail="Namespace name is required."
            )

        # Fetch document chunk from Pinecone
        try:
            fetched_data = index.fetch_by_metadata(
                filter={
                    "document_id": {"$eq": document_id},
                    "chunk_index": {"$eq": 2},
                },
                namespace=namespace_name
            )

        except Exception as e:
            print(f"Pinecone fetch error: {e}")

            raise HTTPException(
                status_code=503,
                detail="Unable to retrieve document status."
            )

        # Convert vectors to dictionary
        vectors = dict(fetched_data.vectors)

        # Expected vector ID
        vector_id = f"{document_id}-2"

        # Check if the expected chunk exists
        if vector_id not in vectors:
            raise HTTPException(
                status_code=404,
                detail="Document chunk not found."
            )

        # Check metadata exists
        metadata = vectors[vector_id].get("metadata")

        if not metadata:
            raise HTTPException(
                status_code=500,
                detail="Document metadata is missing."
            )

        # Check status exists
        status = metadata.get("status")

        if status is None:
            raise HTTPException(
                status_code=500,
                detail="Document status is missing."
            )

        return status

    except HTTPException:
        # Keep our intentional HTTP errors
        # without converting them into 500
        raise

    except Exception as e:
        # Unexpected error
        print(f"Unexpected document status error: {e}")

        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while retrieving document status."
        )
# Pinecone caps each upsert request by vector count and payload size (2 MB). Without batch_size the
# SDK sends every chunk of a document in one request, so large documents failed to upload.
UPSERT_BATCH_SIZE = 100


def insert_chunks(embedded_chunks, namespace_name: str):

    namespace_name = namespace_name.lower()

    response = index.upsert(
        vectors=embedded_chunks,
        namespace=namespace_name,
        batch_size=UPSERT_BATCH_SIZE,
        show_progress=False,
    )

    return {"upserted_count": getattr(response, "upserted_count", len(embedded_chunks))}


def _set_document_status(document_id: str, namespace_name: str, status: str) -> int:
    """Set ``status`` on every chunk of a document in one request; returns how many matched.

    The old fetch_by_metadata loop only read the first page of chunks, so long documents were
    left partly archived (and kept informing answers), and it sent one update per chunk."""
    response = index.update(
        filter={"document_id": {"$eq": document_id}},
        set_metadata={"status": status},
        namespace=namespace_name,
    )
    return response.matched_records or 0
# Each fetched chunk carries its 1024-number vector (about 20 KB), so pages are kept small.
FETCH_PAGE_SIZE = 100


def fetch_document_chunks(document_id: str, namespace_name: str) -> list[dict]:
    """The metadata of every chunk of a document (ready or archived), in reading order.

    Matches come back a page at a time and in no useful order, so all pages are read, then sorted."""
    chunks, token = [], None
    while True:
        page = index.fetch_by_metadata(
            filter={"document_id": {"$eq": document_id}},
            namespace=namespace_name,
            limit=FETCH_PAGE_SIZE,
            pagination_token=token,
        )
        chunks += [dict(vector.metadata or {}) for vector in page.vectors.values()]
        token = page.pagination.next if page.pagination else None
        if not token:
            break
    # Pinecone returns numbers as floats.
    return sorted(chunks, key=lambda chunk: int(chunk.get("chunk_index", 0)))


def delete_chunks(document_id, namespace_name):
    try:
        response = index.delete(
            filter={
                "document_id": {"$eq": document_id}
            },
            namespace=namespace_name
        )

        return {
            "status": "success",
            "document_id": document_id,
            "message": "Document chunks deleted successfully."
        }

    except Exception as e:
        print(e)
        raise e
def archive_chunks(document_id, namespace_name):
    try:
        archived_count = _set_document_status(document_id, namespace_name, "archived")

        return {
            "status": "success",
            "document_id": document_id,
            "archived_chunks": archived_count
        }

    except Exception as e:
        print(e)
        raise
def unarchive_documents(document_id: str, namespace_name: str):
    try:
        # -----------------------------
        # Validate input
        # -----------------------------
        if not document_id:
            raise HTTPException(
                status_code=400,
                detail="Document ID is required."
            )

        if not namespace_name:
            raise HTTPException(
                status_code=400,
                detail="Namespace name is required."
            )

        # -----------------------------
        # Update every chunk (all pages) in one request
        # -----------------------------
        try:
            document_count = _set_document_status(document_id, namespace_name, "ready")

        except Exception as e:
            print(f"Pinecone update error: {e}")

            raise HTTPException(
                status_code=503,
                detail="Failed to unarchive document."
            )

        # -----------------------------
        # Check document exists
        # -----------------------------
        if document_count == 0:
            raise HTTPException(
                status_code=404,
                detail="Document not found."
            )

        # -----------------------------
        # Success
        # -----------------------------
        return {
            "status": True,
            "message": "Document unarchived successfully.",
            "document_id": document_id,
            "updated_chunks": document_count
        }

    except HTTPException:
        raise

    except Exception as e:
        print(f"Unexpected unarchive error: {e}")

        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while unarchiving the document."
        )
# def status_documents(document_id, namespace_name):
#     try:
#         fetched_data = index.fetch_by_metadata(
#             filter={
#                 "document_id": {"$eq": document_id},
#                 "chunk_index":{"$eq":2},
#             },
#             namespace = namespace_name
#         )
#         response = dict(fetched_data.vectors)
#         return response[f"{document_id}-2"]["metadata"]["status"]
#     except Exception as e:
#         print(e)
#         raise
#



if __name__ == "__main__":
    print(status_documents(document_id="7fc638cd-2ec1-4a83-9ef1-db4dfed2747b",namespace_name="supplycmd"))
