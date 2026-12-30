"""
Admin document routes.
=======================

Admin-only endpoints for ingesting, archiving, and unarchiving
company documents in the knowledge base. HR can list and read them.
"""
from app.auth.user_auth import caller_profile, require_hr_admin
import asyncio
import contextvars
import functools
import hashlib
import logging
import os.path
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

from fastapi import Query
from psycopg2.errors import UniqueViolation

from .route_services import APIRouter, UploadFile, File, Depends, HTTPException
from .route_services import Parse_Doc_for_Rag
from .route_services import (
    archive_chunks,
    insert_chunks,
    unarchive_documents_op,
)
from .route_services import create_documents, documents, archive_documents_from_database, \
    unrchive_documents_from_database, delete_documents_from_database
from .route_services import embedd_chunks, extract_to_objects
from .route_services import get_namespace_by_company_id
from .route_services import get_user_by_id, require_admin
from ..RAG.vector_database.pincecone_operations import delete_chunks, fetch_document_chunks, status_documents
from ..database.crud.company_crud import can_add_to_namespace
from ..RAG.response_cache import invalidate_document
from ..RAG.document_text import sections_from_chunks
from ..RAG.ingestion.scan_check import scanned_page_count
from ..database.crud.documents_crud import find_duplicate, get_live_document, list_company_documents, replace_document
from ..rate_limit import limit_upload
from ..plans import DEPARTMENT_DOCUMENTS
from ..usage_limits import ensure_feature, storage_limit_error
from .departments_route import check_departments
from .. import audit
from ..database.crud.documents_crud import get_filename

admin_router = APIRouter(tags=["admin-documents"])
logger = logging.getLogger(__name__)

_UNREADABLE_SCAN = ("This file is a scan and no text could be read from it. "
                    "Upload the original Word file or a PDF with selectable text.")


def _discard_vectors(document_id: str, namespace: str) -> bool:
    """Best-effort removal of a failed upload's chunks. Returns False (and logs the document ID
    for manual cleanup) when Pinecone can't be reached."""
    try:
        delete_chunks(document_id, namespace)
        return True
    except Exception:
        logger.exception("Could not remove the chunks of failed upload %s in namespace %s", document_id, namespace)
        return False


#works good
#should be optimized
#old one
# @admin_router.post("/upload")
# async def upload_documents(
#     file: UploadFile = File(...),
#     current_user=Depends(require_admin),
# ):
#     """
#     Upload and ingest a document into the company's vector database.
#     """
#
#     # Get user/company information
#     requested_info = get_user_by_id(current_user.id)
#
#     company_id = requested_info["users"][0][1]
#     uploaded_by = requested_info["users"][0][0]
#
#     # Get company's Pinecone namespace
#     get_namespace = get_namespace_by_company_id(company_id)
#     company_namespace = str(get_namespace["namespace"][0]).lower()
#
#     # Read uploaded file
#     contents = await file.read()
#
#     with open(file.filename, "wb") as f:
#         f.write(contents)
#     # Extract
#     extract = extract_to_objects(file.filename)
#     # Parse / chunk
#     parse_docs = Parse_Doc_for_Rag(
#         objects=extract,
#         file_path=file.filename,
#         company_id=company_id
#     )
#     # Embed
#     vectors = parse_docs["vectors"]
#     embedd_docs = embedd_chunks(vectors)
#
#     # Insert into company's namespace
#     result = insert_chunks(
#         embedd_docs[1:],
#         namespace_name=company_namespace
#     )
#
#     # Create document record
#     doc_id = parse_docs["document_id"]
#
#     doc = documents(
#         document_id=doc_id,
#         company_id=company_id,
#         uploaded_by=uploaded_by,
#         filename=file.filename,
#         version=1,
#         status="ready",
#         pinecone_namespace=company_namespace,
#         total_chunks=len(embedd_docs),
#     )
#
#     insertion_request = create_documents(data=doc)
#
#     if insertion_request["success"]:
#         return {"status": "Success"}
#
#     return {"message": insertion_request}
#new endpoint
# Uploads run here, one at a time, never on the event loop or in the request threadpool. Docling
# parsing and embedding a document took ~9 s of CPU for a 24 KB .docx and froze every other request
# (even GET /) while it ran. A single worker also isolates the shared Docling converter and the
# chunker's tokenizer, which are not documented as safe for concurrent use.
_INGEST_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ingest")


@admin_router.post("/upload", dependencies=[Depends(limit_upload)])
async def upload_documents(
    file: UploadFile = File(...),
    replace: bool = Query(False, description="Replace the company's document with the same file name, as its next version."),
    restricted: bool = Query(False, description="Only some departments can get answers from it (Max plan)."),
    departments: str | None = Query(None, description="With restricted: comma-separated department ids. None: admins and HR only."),
    current_user=Depends(require_admin),
):
    """
    Upload and ingest a document into the company's vector database.

    Duplicates (see _check_duplicate): the same file again is refused with 409 `duplicate_content`;
    a different file under an existing name is refused with 409 `filename_exists` unless `replace`
    is set, which makes it that document's next version.

    Access (department documents): `restricted` limits the document to `departments`. A replacement
    that isn't restricted keeps the previous version's access.
    """
    department_ids = _parse_department_ids(departments) if restricted else []
    contents = await file.read()
    loop = asyncio.get_running_loop()
    # In this request's context, so the audit log gets the client's address (app/audit.py).
    context = contextvars.copy_context()
    return await loop.run_in_executor(
        _INGEST_EXECUTOR,
        functools.partial(context.run, _ingest_upload, file.filename, contents, current_user, replace, restricted,
                          department_ids),
    )


def _parse_department_ids(value: str | None) -> list[str]:
    ids = []
    for part in (value or "").split(","):
        if part.strip():
            try:
                ids.append(str(UUID(part.strip())))
            except ValueError:
                raise HTTPException(status_code=422, detail="One of the departments no longer exists. Refresh and try again.")
    return sorted(set(ids))


def _conflict(code: str, message: str, existing: dict) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": code, "message": message, "existing": existing})


def _check_duplicate(company_id: str, content_sha256: str, filename: str, replace: bool) -> dict | None:
    """Refuses an upload that would duplicate a live document of the company; returns the document a
    confirmed replacement supersedes, or None for a new document. Runs before the expensive parsing."""
    existing = find_duplicate(company_id, content_sha256, filename)
    if existing is None:
        return None
    if existing["kind"] == "content":
        where = "an archived document" if existing["status"] == "archived" else "a document"
        hint = " Restore it instead of uploading it again." if existing["status"] == "archived" else ""
        raise _conflict(
            "duplicate_content",
            f"This file is already uploaded as {where}, “{existing['filename']}”.{hint}",
            existing,
        )
    if not replace:
        raise _conflict(
            "filename_exists",
            f"A document named “{existing['filename']}” already exists (version {existing['version']}). "
            "Replace it to make this file its new version.",
            existing,
        )
    return existing


def _retire_replaced(document_id: str, company_id: str, namespace: str) -> None:
    """After a replacement is recorded: removes the old version's chunks and cached answers. Its row is
    already marked deleted, so if Pinecone fails here, `scripts/pinecone_audit.py --fix-vectors` finds
    and removes the chunks later."""
    try:
        delete_chunks(document_id, namespace)
    except Exception:
        logger.exception("Could not remove the chunks of replaced document %s in namespace %s", document_id, namespace)
    try:
        invalidate_document(company_id, document_id)
    except Exception:
        logger.exception("Could not clear cached answers of replaced document %s", document_id)


def _ingest_upload(filename, contents: bytes, current_user, replace: bool = False,
                   restricted: bool = False, department_ids: list[str] | None = None):
    """The whole upload pipeline (blocking: database, Docling, embedding, Pinecone)."""

    try:
        # --------------------------------------------------
        # 1. Validate file
        # --------------------------------------------------

        if not filename:
            raise HTTPException(
                status_code=400,
                detail="No file was provided."
            )

        # --------------------------------------------------
        # 2. Get user/company information
        # --------------------------------------------------

        requested_info = caller_profile(current_user, get_user_by_id)

        if not requested_info or requested_info is None:
            raise HTTPException(
                status_code=404,
                detail="User information not found."
            )

        company_id = requested_info["company_id"]
        uploaded_by = requested_info["user_id"]

        # Before any parsing: restricting needs the Max plan and the company's own departments.
        if restricted:
            ensure_feature(company_id, DEPARTMENT_DOCUMENTS)
            department_ids = check_departments(company_id, department_ids or [])

        # --------------------------------------------------
        # 3. Get company namespace
        # --------------------------------------------------

        namespace_data = get_namespace_by_company_id(company_id)

        if (
            namespace_data["success"] == False
            or
            namespace_data is False
        ):
            raise HTTPException(
                status_code=404,
                detail="Company namespace not found."
            )

        company_namespace = str(
            namespace_data["namespace"]
        ).lower()

        # --------------------------------------------------
        # 4. Read file
        # --------------------------------------------------

        if not contents:
            raise HTTPException(
                status_code=400,
                detail="The uploaded file is empty."
            )

        safe_filename = Path(filename).name

        # --------------------------------------------------
        # 4b. Duplicates
        # --------------------------------------------------

        content_sha256 = hashlib.sha256(contents).hexdigest()
        replacing = _check_duplicate(company_id, content_sha256, safe_filename, replace)

        # --------------------------------------------------
        # 5. Save temporarily
        # --------------------------------------------------

        with tempfile.TemporaryDirectory() as temp_dir:

            file_path = os.path.join(
                temp_dir,
                safe_filename
            )

            with open(file_path, "wb") as f:
                f.write(contents)

            # --------------------------------------------------
            # 6. Extract
            # --------------------------------------------------

            # Scanned pages go through OCR, which can get numbers wrong: the admin is told.
            scanned_pages = scanned_page_count(file_path)

            try:
                extract = extract_to_objects(file_path)

            except Exception as e:
                print(f"Document extraction error: {e}")

                raise HTTPException(
                    status_code=400,
                    detail="Unable to extract content from the uploaded document."
                )

            if not extract:
                raise HTTPException(
                    status_code=400,
                    detail=_UNREADABLE_SCAN if scanned_pages else "The document contains no readable content."
                )

            # --------------------------------------------------
            # 7. Parse / chunk
            # --------------------------------------------------

            try:
                parse_docs = Parse_Doc_for_Rag(
                    objects=extract,
                    file_path=file_path,
                    company_id=company_id
                )

            except Exception as e:
                print(f"Document parsing error: {e}")

                raise HTTPException(
                    status_code=500,
                    detail="Failed to process the document."
                )

            if not parse_docs:
                raise HTTPException(
                    status_code=500,
                    detail="Document processing returned no result."
                )

            # --------------------------------------------------
            # 8. Embeddings
            # --------------------------------------------------

            try:
                vectors = parse_docs["vectors"]

                if not vectors:
                    raise HTTPException(
                        status_code=400,
                        detail=_UNREADABLE_SCAN if scanned_pages else "No chunks were generated from the document."
                    )

                embedd_docs = embedd_chunks(vectors)

            except HTTPException:
                raise

            except Exception as e:
                print(f"Embedding error: {e}")

                raise HTTPException(
                    status_code=503,
                    detail="Embedding service is currently unavailable."
                )
            # embedd_chunks() returns a placeholder {} first; only the rest are real chunks.
            chunk_vectors = embedd_docs[1:]
            chunk_count = len(chunk_vectors)
            doc_id = parse_docs["document_id"]

            #check if the Admin Or hr has free space to load their documents into Namespace
            # A replacement frees its old version's chunks, so only the difference counts.
            added_chunks = chunk_count - (replacing["total_chunks"] if replacing else 0)
            if can_add_to_namespace(company_id=company_id,vectors_numbers=added_chunks) is False:
                raise storage_limit_error()


            # --------------------------------------------------
            # 9. Pinecone insertion
            # --------------------------------------------------

            try:
                result = insert_chunks(
                    chunk_vectors,
                    namespace_name=company_namespace
                )

            except Exception as e:
                print(f"Pinecone insertion error: {e}")
                # Some batches may have landed; remove them so no half-stored document is retrieved.
                _discard_vectors(doc_id, company_namespace)

                raise HTTPException(
                    status_code=503,
                    detail="Unable to store document vectors."
                )

            # --------------------------------------------------
            # 10. Create document record
            # --------------------------------------------------

            try:
                doc = documents(
                    document_id=doc_id,
                    company_id=company_id,
                    uploaded_by=uploaded_by,
                    filename=safe_filename,
                    version=replacing["version"] + 1 if replacing else 1,
                    status="ready",
                    pinecone_namespace=company_namespace,
                    total_chunks=chunk_count,
                    content_sha256=content_sha256,
                    restricted=restricted,
                    department_ids=department_ids or [],
                )

                if replacing:
                    insertion_request = replace_document(replacing["document_id"], doc)
                    if insertion_request is None:
                        # Deleted while this upload ran; leave nothing behind and let the admin retry.
                        _discard_vectors(doc_id, company_namespace)
                        raise HTTPException(
                            status_code=409,
                            detail="The document being replaced was removed during the upload. Please upload the file again.",
                        )
                else:
                    insertion_request = create_documents(
                        data=doc
                    )
                record_created = bool(insertion_request) and insertion_request.get("success") is True

            except HTTPException:
                raise

            except UniqueViolation:
                # Another upload of the same file or name was recorded first (see migration 007).
                _discard_vectors(doc_id, company_namespace)
                raise HTTPException(
                    status_code=409,
                    detail="The same document was uploaded at the same time. Refresh to see it.",
                )

            except Exception as e:
                print(f"Document database error: {e}")
                record_created = False

            if not record_created:
                # Without a record the chunks would still answer questions, yet no admin could see,
                # archive or delete them. Remove them, so a failed upload leaves nothing behind.
                if _discard_vectors(doc_id, company_namespace):
                    raise HTTPException(
                        status_code=500,
                        detail="The document record could not be created, so the upload was rolled back. Please try again."
                    )
                raise HTTPException(
                    status_code=500,
                    detail="Document vectors were stored, but the document record could not be created."
                )

        if replacing:
            _retire_replaced(replacing["document_id"], company_id, company_namespace)
        audit.record(requested_info, "document.uploaded", target_type="document", target_id=doc_id,
                     target_label=safe_filename,
                     details={"version": doc.version, "replaced": bool(replacing), "chunks": chunk_count,
                              "scanned_pages": scanned_pages or None,
                              "restricted": restricted or None,
                              "departments": audit.department_names(company_id, department_ids) if restricted else None})

        # --------------------------------------------------
        # Success
        # --------------------------------------------------

        return {
            "status": True,
            "message": "Document uploaded successfully.",
            "document_id": doc_id,
            "filename": safe_filename,
            "total_chunks": chunk_count,
            "version": doc.version,
            "replaced_document_id": replacing["document_id"] if replacing else None,
            # Pages read from pictures (OCR): above 0, the admin is asked to check them.
            "scanned_pages": scanned_pages,
        }

    except HTTPException:
        raise

    except Exception as e:
        print(f"Unexpected upload error: {e}")

        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while uploading the document."
        )





def _record_document(actor: dict, action: str, document_id: str) -> None:
    try:
        filename = get_filename(actor["company_id"], document_id)
    except Exception:
        logger.warning("Could not read the file name of document %s for the audit log", document_id)
        filename = None
    audit.record(actor, action, target_type="document", target_id=document_id, target_label=filename)


@admin_router.get("/documents")
def list_documents(current_user=Depends(require_hr_admin)):
    """The company's ready and archived documents, newest first (deleted ones are left out)."""
    requested_info = caller_profile(current_user, get_user_by_id)
    if not requested_info:
        raise HTTPException(status_code=404, detail="User information not found.")
    return {"documents": list_company_documents(requested_info["company_id"])}


@admin_router.get("/documents/{document_id}/content")
def read_document(document_id: UUID, current_user=Depends(require_hr_admin)):
    """The text the assistant reads from a document, section by section. Admins and HR can read every
    document of their company, including archived ones and those limited to some departments."""
    requested_info = caller_profile(current_user, get_user_by_id)
    if not requested_info:
        raise HTTPException(status_code=404, detail="User information not found.")
    document = get_live_document(requested_info["company_id"], str(document_id))
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    try:
        chunks = fetch_document_chunks(document["document_id"], str(document.pop("namespace")).lower())
    except Exception:
        logger.exception("Could not read the text of document %s", document_id)
        raise HTTPException(status_code=503, detail="The document's text can't be read right now. Please try again.")
    return {**document, "sections": sections_from_chunks(chunks)}


#works good
@admin_router.post("/archive/{document_id}")
def archive_documents(
    document_id: str,
    current_user=Depends(require_admin)
):
    try:
        # Get user/company information
        requested_info = caller_profile(current_user, get_user_by_id)

        if not requested_info or requested_info is None:
            raise HTTPException(
                status_code=404,
                detail="User information not found."
            )

        company_id = requested_info["company_id"]

        # Get company's Pinecone namespace
        get_namespace = get_namespace_by_company_id(company_id)

        if (
                get_namespace["success"] == False
                or
                get_namespace is False
        ):
            raise HTTPException(
                status_code=404,
                detail="Company namespace not found."
            )

        company_namespace = str(
            get_namespace["namespace"]
        ).lower()

        # Check document status
        try:
            check_status = status_documents(
                document_id,
                company_namespace
            )
        except HTTPException:
            raise
        except Exception as e:
            print(f"Document status check error: {e}")
            raise HTTPException(
                status_code=503,
                detail="Unable to check document status."
            )

        if check_status == "archived":
            return {
                "status": True,
                "message": "Document already archived."
            }

        # Archive document in Pinecone
        try:
            request = archive_chunks(
                document_id,
                company_namespace
            )
        except Exception as e:
            print(f"Pinecone archive error: {e}")
            raise HTTPException(
                status_code=503,
                detail="Unable to archive document."
            )

        if not request or request.get("status") != "success":
            raise HTTPException(
                status_code=503,
                detail="Unable to archive document."
            )

        # Archive document in database
        try:
            archive_documents_from_database(
                document_id,
                company_id
            )
        except Exception as e:
            print(f"Database archive error: {e}")
            raise HTTPException(
                status_code=500,
                detail=(
                    "Document was archived in the vector database, "
                    "but the database record could not be updated."
                )
            )

        invalidate_document(company_id, document_id)
        _record_document(requested_info, "document.archived", document_id)

        return {
            "status": True,
            "message": "Document archived successfully.",
            "document_id": document_id
        }

    except HTTPException:
        raise

    except Exception as e:
        print(f"Unexpected archive error: {e}")
        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while archiving the document."
        )
@admin_router.post("/unarchive/{document_id}")
def unarchive_documents(
    document_id: str,
    current_user=Depends(require_admin)
):
    try:
        # -----------------------------------
        # 1. Validate document ID
        # -----------------------------------

        if not document_id:
            raise HTTPException(
                status_code=400,
                detail="Document ID is required."
            )

        # -----------------------------------
        # 2. Get user/company information
        # -----------------------------------

        requested_info = caller_profile(current_user, get_user_by_id)

        if requested_info is None or not requested_info:
            raise HTTPException(
                status_code=404,
                detail="User information not found."
            )

        company_id = requested_info["company_id"]

        # -----------------------------------
        # 3. Get company namespace
        # -----------------------------------

        get_namespace = get_namespace_by_company_id(company_id)

        if (
            get_namespace == False
            or
            get_namespace["success"] == False
        ):
            raise HTTPException(
                status_code=404,
                detail="Company namespace not found."
            )

        company_namespace = str(
            get_namespace["namespace"]
        ).lower()

        # -----------------------------------
        # 4. Check document status
        # -----------------------------------

        try:
            check_status = status_documents(
                document_id,
                company_namespace
            )

        except HTTPException:
            raise

        except Exception as e:
            print(f"Document status error: {e}")

            raise HTTPException(
                status_code=503,
                detail="Unable to check document status."
            )

        # -----------------------------------
        # 5. Check if already unarchived
        # -----------------------------------

        if check_status == "ready":
            raise HTTPException(
                status_code=400,
                detail="The document is already unarchived."
            )

        # -----------------------------------
        # 6. Unarchive in Pinecone
        # -----------------------------------

        try:
            request = unarchive_documents_op(
                document_id,
                company_namespace
            )

        except HTTPException:
            raise

        except Exception as e:
            print(f"Pinecone unarchive error: {e}")

            raise HTTPException(
                status_code=503,
                detail="Unable to unarchive document."
            )

        if not request.get("status"):
            raise HTTPException(
                status_code=503,
                detail="Unable to unarchive document."
            )

        # -----------------------------------
        # 7. Update database
        # -----------------------------------

        try:
            database_request = unrchive_documents_from_database(
                document_id,
                company_id
            )

        except Exception as e:
            print(f"Database unarchive error: {e}")

            # IMPORTANT:
            # Pinecone was already updated.
            # Database update failed.

            raise HTTPException(
                status_code=500,
                detail="Document was updated in the vector database, but the database status could not be updated."
            )

        # -----------------------------------
        # 8. Success
        # -----------------------------------
        _record_document(requested_info, "document.restored", document_id)

        return {
            "status": True,
            "message": "Document unarchived successfully.",
            "document_id": document_id
        }

    except HTTPException:
        raise

    except Exception as e:
        print(f"Unexpected unarchive error: {e}")

        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while unarchiving the document."
        )


@admin_router.post("/delete/{document_id}")
def delete_documents(
    document_id: str,
    current_user=Depends(require_admin)
):
    try:
        requested_info = caller_profile(current_user, get_user_by_id)

        if not requested_info or requested_info is None:
            raise HTTPException(
                status_code=404,
                detail="User information not found."
            )

        company_id = requested_info["company_id"]

        get_namespace = get_namespace_by_company_id(company_id)

        if (
            get_namespace is False
            or
            get_namespace["success"] ==False
        ):
            raise HTTPException(
                status_code=404,
                detail="Company namespace not found."
            )

        company_namespace = str(
            get_namespace["namespace"]
        ).lower()

        request = delete_chunks(
            document_id,
            company_namespace
        )

        if not request or request.get("status") != "success":
            raise HTTPException(
                status_code=503,
                detail="Unable to delete document."
            )

        delete_docs = delete_documents_from_database(
            document_id,
            company_id
        )
        if delete_docs is False:
            raise HTTPException(status_code=404,detail="Document is Not Found")
        invalidate_document(company_id, document_id)
        _record_document(requested_info, "document.deleted", document_id)

        return {
            "status": True,
            "message": "Document deleted successfully.",
            "document_id": document_id
        }

    except HTTPException:
        raise

    except Exception as e:
        print(f"Delete document error: {e}")

        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred."
        )