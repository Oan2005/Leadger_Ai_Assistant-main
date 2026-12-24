from pydantic import BaseModel,EmailStr
import logging
from app.RAG.vector_database.pinecone_client import index
from app.RAG.vector_database.pinecone_errors import http_status
from app.database.db_connection import connect_to_database
from app.plans import get_plan

logger = logging.getLogger(__name__)



class Company(BaseModel):
    company_name: str
    namespace: str

def create_app(
    company_data: Company,
    full_name: str,
    email: EmailStr,
    phone: str,
    user_supabase_id: str
):
    # Both inserts share one transaction: the pooled connection commits on
    # success and rolls back if either insert fails.
    try:
        with connect_to_database() as con:
            with con.cursor() as cur:

                # 1. Create company
                cur.execute(
                    """
                    INSERT INTO companies (
                        company_name,
                        namespace
                    )
                    VALUES (%s, %s)
                    RETURNING company_id;
                    """,
                    (
                        company_data.company_name,
                        company_data.namespace,
                    ),
                )

                company_id = cur.fetchone()[0]

                # 2. Create first admin
                cur.execute(
                    """
                    INSERT INTO users (
                        user_id,
                        company_id,
                        full_name,
                        email,
                        role,
                        phone
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING *;
                    """,
                    (
                        user_supabase_id,
                        company_id,
                        full_name,
                        email,
                        "admin",
                        phone,
                    ),
                )

                user_details = cur.fetchone()

                if user_details is None:
                    raise RuntimeError(
                        "User INSERT returned no row."
                    )

        return {
            "company_id": company_id,
            "user_details": user_details,
        }

    except Exception:
        logger.exception("create_app failed.")
        raise


def get_company_owner_id(company_id: str) -> str | None:
    """The person who registered the company: create_app inserts them in the same transaction as the
    company, so they are its earliest user. They can't be removed or lose the admin role (see
    users_route), which keeps this stable."""
    with connect_to_database(autocommit=True) as con:
        with con.cursor() as cur:
            cur.execute(
                """
                SELECT user_id FROM users
                WHERE company_id = %s AND role = 'admin'
                ORDER BY created_at ASC NULLS LAST, user_id
                LIMIT 1;
                """,
                (company_id,),
            )
            row = cur.fetchone()
            return str(row[0]) if row else None


def is_company_owner(user_id: str, company_id: str) -> bool:
    return get_company_owner_id(company_id) == str(user_id)


def create_company(company_name: str, namespace: str):
    try:
        with connect_to_database() as con:
            with con.cursor() as cur:
                cur.execute("""
                    INSERT INTO companies (company_name, namespace)
                    VALUES (%s, %s)
                    RETURNING company_id, company_name, namespace;
                """, (company_name, namespace))

                company = cur.fetchone()
                con.commit()

                if company is None:
                    return False

                return {
                    "success": True,
                    "message": f"Company '{company[1]}' created successfully.",
                    "company": {
                        "company_id": str(company[0]),
                        "company_name": company[1],
                        "namespace": company[2]
                    }
                }

    except Exception as e:
        print(e)
        return {
            "success": False,
            "message": "Error creating company",
            "status": str(e)
        }
def check_company_existence(company_id: str):
    with connect_to_database() as con:
        with con.cursor() as cur:
            cur.execute(
                """
                SELECT 1
                FROM companies
                WHERE company_id = %s
                LIMIT 1;
                """,
                (company_id,)
            )

            return cur.fetchone() is not None
# Run in this order, in one transaction. conversations, documents and users reference companies with
# NO ACTION (not CASCADE), and conversation_analysis / conversation_documents reference those with NO
# ACTION too, so a bare DELETE FROM companies fails as soon as a company has asked a question or
# uploaded a file. hr_requests, invitations and llm_response_cache cascade from companies and users.
_DELETE_COMPANY_ROWS = (
    """DELETE FROM conversation_analysis WHERE conversation_id IN
           (SELECT conversation_id FROM conversations WHERE company_id = %(company_id)s)""",
    """DELETE FROM conversation_documents
       WHERE conversation_id IN (SELECT conversation_id FROM conversations WHERE company_id = %(company_id)s)
          OR document_id IN (SELECT document_id FROM documents WHERE company_id = %(company_id)s)""",
    "DELETE FROM conversations WHERE company_id = %(company_id)s",
    "DELETE FROM documents WHERE company_id = %(company_id)s",
)


def delete_company(company_id: str, delete_vectors: bool = True):
    """Delete the company, every row that belongs to it and, unless ``delete_vectors`` is False, its
    Pinecone namespace. Signup rollback passes False when the namespace wasn't created by that signup.

    Supabase Auth sign-ins are not touched here: the result's ``user_ids`` lists the members whose
    `users` rows were deleted, and the caller deletes their sign-ins afterwards. Deleting a sign-in
    first cascades to its `users` row, which documents.uploaded_by (NO ACTION) still references --
    Supabase then fails with "Database error deleting user"."""
    try:
        if check_company_existence(company_id) != True:
            return {"success": False, "message": "Company not found."}

        company_namespace = get_namespace_by_company_id(company_id)

        if (
            not company_namespace
            or company_namespace is False
        ):
            return {
                "success": False,
                "message": "Company namespace not found."
            }

        namespace = str(
            company_namespace["namespace"]
        ).lower()

        # Delete company's entire namespace from Pinecone
        try:
            if delete_vectors:
                # Keyword-only in the Pinecone SDK (v10): a positional name raised before any request,
                # so every company deletion failed here.
                index.delete_namespace(name=namespace)
        except Exception as e:
            if http_status(e) == 404:
                pass  # no namespace (never created, or already deleted): nothing left to remove
            else:
                print(f"Pinecone namespace deletion error: {e}")
                return {
                    "success": False,
                    "message": "Unable to delete company vector data."
                }

        # Delete company from PostgreSQL
        try:
            with connect_to_database() as con:
                with con.cursor() as cur:
                    params = {"company_id": company_id}
                    for statement in _DELETE_COMPANY_ROWS:
                        cur.execute(statement, params)
                    cur.execute("DELETE FROM users WHERE company_id = %(company_id)s RETURNING user_id", params)
                    user_ids = [str(row[0]) for row in cur.fetchall()]
                    cur.execute(
                        """
                        DELETE FROM companies
                        WHERE company_id = %(company_id)s
                        RETURNING company_id;
                        """,
                        params,
                    )

                    company = cur.fetchone()

                    if not company:
                        con.rollback()

                        return {
                            "success": False,
                            "message": "Company not found."
                        }

                    con.commit()

        except Exception:
            logger.exception("Database company deletion error for %s", company_id)

            return {
                "success": False,
                "message": (
                    "Company vector data was deleted, "
                    "but the company database record could not be deleted."
                )
            }

        return {
            "success": True,
            "message": f"Company '{company[0]}' deleted successfully.",
            "namespace": "deleted successfully",
            "user_ids": user_ids,
        }

    except Exception as e:
        print(f"Unexpected company deletion error: {e}")

        return {
            "success": False,
            "message": "An unexpected error occurred while deleting the company."
        }
def get_company_by_id(company_id: str):
    try:
        with connect_to_database() as con:
            with con.cursor() as cur:
                cur.execute("SELECT * FROM companies WHERE company_id = %s;", (company_id,))
                company = cur.fetchone()
                if company is None:
                    return None
                return {"success": True, "company_name": company[1], "company_id": company[0], "company_namespace": company[3]}
    except Exception as e:
        print(e)
        return {"success": False, "error": e}

def get_namespace_by_company_id(company_id:str):
    try:
        with connect_to_database(autocommit=True) as con:
            with con.cursor() as cur:
                cur.execute("SELECT namespace FROM companies WHERE company_id = %s;", (company_id,))
                namespace = cur.fetchone()[0]
                if namespace is None:
                    return False
            return {"success": True, "namespace": namespace}
    except Exception as e:
        print(e)
        return {"success":False,"error":str(e)}

def update_company_name(company_id,company_name):
    try:
        with connect_to_database() as con:
            with con.cursor() as cur:
                cur.execute("UPDATE companies SET company_name = %s WHERE company_id = %s RETURNING *;", (company_name,company_id,))
                company = cur.fetchone()
                con.commit()
                if company is None:
                    return False
                return {"success": True,"company_name": company[1]}
    except Exception as e:
        return str(e)

def namespace_vector_count(namespace: str) -> int:
    """Chunks stored in the namespace (0 when Pinecone has none for it yet)."""
    namespaces = index.describe_index_stats()["namespaces"]
    return namespaces[namespace]["vector_count"] if namespace in namespaces else 0


def _namespace_and_chunk_limit(cur, company_id: str):
    """(namespace, the plan's chunk limit) for the company, or None when it has no namespace."""
    cur.execute("SELECT namespace, plan FROM companies WHERE company_id = %s;", (company_id,))
    row = cur.fetchone()
    if row is None or row[0] is None:
        return None
    return row[0], get_plan(row[1]).chunks


def get_namespace_index_stats(company_id:str):
    with connect_to_database() as con:
        with con.cursor() as cur:
            found = _namespace_and_chunk_limit(cur, company_id)
            if found is None:
                return False
            namespace, limit = found
            used_usage = namespace_vector_count(namespace)
            remaining_usage = max(0, limit - used_usage)
            usage_precentage = (used_usage / limit) * 100 if limit else 0
            return {
                "knowleadge_base":{
                    "namespace_name":namespace,
                    "used_vectors":used_usage,
                    "remaining_vectors":remaining_usage,
                    "chunk_limit":limit,
                    "usage_precentage":f"{usage_precentage}%"
                }
            }

def can_add_to_namespace(company_id:str,vectors_numbers:int):
    """Whether ``vectors_numbers`` more chunks fit within the company's plan (app/plans.py)."""
    with connect_to_database() as con:
        with con.cursor() as cur:
            found = _namespace_and_chunk_limit(cur, company_id)
            if found is None:
                return "Namespace not found."
            namespace, limit = found
            used_usage = namespace_vector_count(namespace)
            if used_usage+vectors_numbers > limit:
                return False
            return True
