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
    # Who can get answers from it (migration 012): everyone, or only these departments (none:
    # admins and HR only). Saved in the same transaction as the record, so an employee can never
    # see a restricted upload, not even for a moment.
    restricted: bool = False
    department_ids: list[str] = []

_INSERT_DOCUMENT = """
    INSERT INTO documents (
        document_id, company_id, uploaded_by, filename, version, status,
        pinecone_namespace, total_chunks, content_sha256, restricted
    )
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    RETURNING *;
"""


def _insert_values(data: documents) -> tuple:
    return (data.document_id, data.company_id, data.uploaded_by, data.filename, data.version,
            data.status, data.pinecone_namespace, data.total_chunks, data.content_sha256, data.restricted)


def _insert_document(cur, data: documents, inherit_from: str | None = None):
    """Inserts the record and its departments. A replacement (``inherit_from``, the old version) that
    doesn't choose departments itself keeps the old version's access, so replacing a file never
    opens it to more people."""
    restricted, department_ids = data.restricted, list(data.department_ids)
    if inherit_from and not restricted:
        cur.execute("SELECT restricted FROM documents WHERE document_id = %s AND company_id = %s",
                    (inherit_from, data.company_id))
        row = cur.fetchone()
        if row and row[0]:
            restricted = True
            cur.execute("SELECT department_id::text FROM document_departments WHERE document_id = %s",
                        (inherit_from,))
            department_ids = [r[0] for r in cur.fetchall()]
    cur.execute(_INSERT_DOCUMENT, _insert_values(data.model_copy(update={"restricted": restricted})))
    record = cur.fetchone()
    if record is not None and restricted and department_ids:
        cur.execute(
            """INSERT INTO document_departments (document_id, department_id, company_id)
               SELECT %s, department_id, company_id FROM departments
               WHERE company_id = %s AND department_id = ANY(%s::uuid[])""",
            (data.document_id, data.company_id, sorted(set(department_ids))),
        )
    return record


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
            record = _insert_document(cur, data, inherit_from=old_document_id)
    return {"success": True, "message": record}


def create_documents(data: documents):
    try:
        with connect_to_database() as conn:
            with conn.cursor() as cur:
                record = _insert_document(cur, data)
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

def get_filename(company_id: str, document_id: str) -> str | None:
    """A company's document's file name, whatever its status (for the audit log)."""
    with connect_to_database(autocommit=True) as con, con.cursor() as cur:
        cur.execute("SELECT filename FROM documents WHERE company_id = %s AND document_id::text = %s",
                    (company_id, str(document_id)))
        row = cur.fetchone()
    return row[0] if row else None


def get_live_document(company_id: str, document_id: str) -> dict | None:
    """A company's ready or archived document and the namespace its text is in; None if it isn't
    the company's, or was deleted."""
    with connect_to_database(autocommit=True) as con, con.cursor() as cur:
        cur.execute(
            """SELECT d.document_id::text, d.filename, d.version, d.status, c.namespace
               FROM documents d JOIN companies c ON c.company_id = d.company_id
               WHERE d.company_id = %s AND d.document_id = %s AND d.status <> 'deleted'""",
            (company_id, str(document_id)),
        )
        row = cur.fetchone()
    return dict(zip(("document_id", "filename", "version", "status", "namespace"), row)) if row else None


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
                       d.uploaded_at, u.full_name, d.review_by, d.reviewed_at, reviewer.full_name,
                       d.restricted,
                       COALESCE((SELECT array_agg(dd.department_id::text ORDER BY dd.department_id)
                                 FROM document_departments dd
                                 WHERE dd.document_id = d.document_id AND dd.company_id = d.company_id), '{}')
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
         "reviewed_by": reviewed_by, "restricted": bool(restricted), "department_ids": list(department_ids)}
        for (document_id, filename, version, status, total_chunks, uploaded_at, uploaded_by,
             review_by, reviewed_at, reviewed_by, restricted, department_ids) in rows
    ]
