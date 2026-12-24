from datetime import timezone

from fastapi import HTTPException
from pydantic import BaseModel
from app.database.db_connection import connect_to_database
class documents(BaseModel):
    document_id:str
    company_id: str
    uploaded_by:str
    filename:str
    version:int
    status:str
    pinecone_namespace:str
    total_chunks:int
    # SHA-256 of the uploaded file (hex); see migration 007.
    content_sha256: str | None = None

_INSERT_DOCUMENT = """
    INSERT INTO documents (
        document_id, company_id, uploaded_by, filename, version, status,
        pinecone_namespace, total_chunks, content_sha256
    )
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
    RETURNING *;
"""


def _insert_values(data: documents) -> tuple:
    return (data.document_id, data.company_id, data.uploaded_by, data.filename, data.version,
            data.status, data.pinecone_namespace, data.total_chunks, data.content_sha256)


def find_duplicate(company_id: str, content_sha256: str, filename: str) -> dict | None:
    """The company's live (ready or archived) document that an upload would duplicate, if any.

    ``kind`` is "content" when the same bytes are already stored, which wins over "filename" when
    another document only has the same name (compared case-insensitively, as migration 007 does)."""
    with connect_to_database(autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT document_id::text, filename, version, status, total_chunks,
                       content_sha256 IS NOT DISTINCT FROM %s AS same_content
                FROM documents
                WHERE company_id = %s AND status <> 'deleted'
                  AND (content_sha256 = %s OR lower(filename) = lower(%s))
                ORDER BY same_content DESC, uploaded_at DESC
                LIMIT 1;
                """,
                (content_sha256, company_id, content_sha256, filename),
            )
            row = cur.fetchone()
    if row is None:
        return None
    document_id, name, version, status, total_chunks, same_content = row
    return {"kind": "content" if same_content else "filename", "document_id": document_id,
            "filename": name, "version": version, "status": status, "total_chunks": total_chunks}


def replace_document(old_document_id: str, data: documents) -> dict | None:
    """Marks the old document deleted and records ``data`` in its place, in one transaction, so the
    company never has both or neither. None when the old document is no longer live (deleted
    meanwhile): nothing is changed then."""
    with connect_to_database() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE documents
                SET status = 'deleted', deleted_at = NOW(), updated_at = NOW()
                WHERE document_id = %s AND company_id = %s AND status <> 'deleted';
                """,
                (old_document_id, data.company_id),
            )
            if cur.rowcount == 0:
                return None
            cur.execute(_INSERT_DOCUMENT, _insert_values(data))
            record = cur.fetchone()
    return {"success": True, "message": record}


def create_documents(data: documents):
    try:
        with connect_to_database() as conn:
            with conn.cursor() as cur:
                cur.execute(_INSERT_DOCUMENT, _insert_values(data))

                record = cur.fetchone()
                if record is None:
                    return False
                conn.commit()

                return {
                    "success": True,
                    "message": record
                }

    except Exception as e:
        raise e

def delete_documents_from_database(document_id, company_id):
    try:
        with connect_to_database() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE documents
                    SET status = 'deleted', deleted_at = NOW()
                    WHERE document_id = %s AND company_id = %s;
                    """,
                    (document_id, company_id),
                )
                if cur.rowcount == 0:
                    return False
                conn.commit()
                return {"success": True, "message": f"the document {document_id} has been deleted from the pinecone database"}
    except Exception as e:
        raise HTTPException(400, str(e))

def get_documents(company_id:str):
    try:
        with connect_to_database() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                SELECT * FROM documents
                WHERE company_id = %s AND status !='deleted';
                """,(company_id,))
                if cur.rowcount == 0:
                    return False
                record = cur.fetchall()
                return {"success": True, "record": record}
    except Exception as e:
        raise HTTPException(400,str(e))

def archive_documents_from_database(document_id:str, company_id:str):
    try:
        with connect_to_database() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE documents
                    SET status = 'archived'
                    WHERE document_id = %s
                    AND company_id = %s
                    RETURNING *;
                    """,
                    (document_id, company_id)
                )
                record = cur.fetchone()
                if record is None:
                    return False
                conn.commit()
                return {"success": True,"message":"document archived successfully from pinecone database"}

    except Exception as e:
        return {"success": False, "message": f"Error archiving document: {e}"}


def unrchive_documents_from_database(document_id:str, company_id:str):
    try:
        with connect_to_database() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE documents
                    SET status = 'ready'
                    WHERE document_id = %s
                    AND company_id = %s;
                    """,
                    (document_id, company_id)
                )

                conn.commit()

                return {"success": True}

    except Exception as e:
        return {"success": False, "message": f"Error unarchiving document: {e}"}



def _utc_iso(value) -> str | None:
    """uploaded_at is a timestamp without time zone, written by the database in UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def list_company_documents(company_id: str) -> list[dict]:
    """The company's live (ready or archived) documents, newest first, with who uploaded them."""
    with connect_to_database(autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT d.document_id::text, d.filename, d.version, d.status, d.total_chunks,
                       d.uploaded_at, u.full_name, d.review_by, d.reviewed_at, reviewer.full_name
                FROM documents d
                LEFT JOIN users u ON u.user_id = d.uploaded_by
                LEFT JOIN users reviewer ON reviewer.user_id = d.reviewed_by
                WHERE d.company_id = %s AND d.status <> 'deleted'
                ORDER BY d.uploaded_at DESC NULLS LAST, d.filename;
                """,
                (company_id,),
            )
            rows = cur.fetchall()
    # review_by, reviewed_at and reviewed_by come from migration 010 (document review reminders).
    return [
        {"document_id": document_id, "filename": filename, "version": version, "status": status,
         "total_chunks": total_chunks, "uploaded_at": _utc_iso(uploaded_at), "uploaded_by": uploaded_by,
         "review_by": review_by.isoformat() if review_by else None, "reviewed_at": _utc_iso(reviewed_at),
         "reviewed_by": reviewed_by}
        for (document_id, filename, version, status, total_chunks, uploaded_at, uploaded_by,
             review_by, reviewed_at, reviewed_by) in rows
    ]
