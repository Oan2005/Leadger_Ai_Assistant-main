"""Compare the Pinecone index the app uses with the database, and optionally fix the differences.

Read-only unless a --fix-* flag is given:

    python scripts/pinecone_audit.py                       # report only
    python scripts/pinecone_audit.py --fix-namespaces      # delete EMPTY namespaces that match no company
    python scripts/pinecone_audit.py --fix-vectors         # delete vectors whose document isn't in the database
    python scripts/pinecone_audit.py --fix-counts          # set documents.total_chunks to the stored vector count

Checks (on PINECONE_INDEX, default hr-m3, the index the app reads):
  - namespaces that match no company (empty ones are safe to delete; non-empty ones are only reported)
  - vectors in __default__: no company can reach them, every upload writes to a company namespace
  - vectors whose document_id has no live row in `documents` (deleted, or never recorded)
  - live documents whose vector count differs from documents.total_chunks

Vector ids are "<document_id>-<chunk_index>" (app/RAG/chunking/Parse_Documents.py).
"""
import argparse
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from app.database.db_connection import connect_to_database  # noqa: E402
from app.RAG.vector_database.pinecone_client import INDEX_NAME, index  # noqa: E402

DEFAULT_NAMESPACE = "__default__"


def vector_ids(namespace: str) -> list[str]:
    ids, token = [], None
    while True:
        page = index.list_paginated(namespace=namespace, limit=100, pagination_token=token)
        ids += [v.id for v in page.vectors]
        token = page.pagination.next if page.pagination else None
        if not token:
            return ids


def document_of(vector_id: str) -> str:
    return vector_id.rsplit("-", 1)[0]


def load_database():
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT LOWER(namespace) FROM companies WHERE namespace IS NOT NULL")
        namespaces = {row[0] for row in cur.fetchall()}
        cur.execute("""
            SELECT d.document_id::text, LOWER(c.namespace), d.filename, d.total_chunks
            FROM documents d JOIN companies c ON c.company_id = d.company_id
            WHERE d.deleted_at IS NULL
        """)
        documents = {row[0]: row[1:] for row in cur.fetchall()}
    return namespaces, documents


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare Pinecone with the database.")
    parser.add_argument("--fix-namespaces", action="store_true")
    parser.add_argument("--fix-vectors", action="store_true")
    parser.add_argument("--fix-counts", action="store_true")
    args = parser.parse_args()

    company_namespaces, documents = load_database()
    stats = index.describe_index_stats()
    print(f"index {INDEX_NAME}: {stats.total_vector_count} vectors in {len(stats.namespaces)} namespaces")
    problems = 0

    # 1. Namespaces without a company
    for namespace, info in sorted(stats.namespaces.items()):
        if namespace == DEFAULT_NAMESPACE or namespace in company_namespaces:
            continue
        problems += 1
        if info.vector_count == 0 and args.fix_namespaces:
            index.delete_namespace(name=namespace)
            print(f"  deleted empty namespace {namespace!r} (no company)")
        else:
            note = "empty, safe to delete" if info.vector_count == 0 else "NOT empty, review by hand"
            print(f"  namespace {namespace!r} matches no company: {info.vector_count} vectors ({note})")

    # 2. Unreachable default namespace
    default_count = stats.namespaces.get(DEFAULT_NAMESPACE).vector_count if DEFAULT_NAMESPACE in stats.namespaces else 0
    if default_count:
        problems += 1
        print(f"  {DEFAULT_NAMESPACE}: {default_count} vectors no company can reach (delete by hand once reviewed)")

    # 3 + 4. Per company namespace: orphan vectors and count mismatches
    stored = collections.Counter()
    for namespace in sorted(company_namespaces & set(stats.namespaces)):
        orphans = collections.defaultdict(list)
        for vector_id in vector_ids(namespace):
            document_id = document_of(vector_id)
            if document_id in documents and documents[document_id][0] == namespace:
                stored[document_id] += 1
            else:
                orphans[document_id].append(vector_id)
        for document_id, ids in orphans.items():
            problems += 1
            if args.fix_vectors:
                for start in range(0, len(ids), 1000):
                    index.delete(ids=ids[start:start + 1000], namespace=namespace)
                print(f"  deleted {len(ids)} vectors of unknown document {document_id} in {namespace!r}")
            else:
                print(f"  {len(ids)} vectors in {namespace!r} belong to document {document_id}, "
                      f"which has no live database row")

    mismatched = []
    for document_id, (namespace, filename, total_chunks) in sorted(documents.items(), key=lambda d: d[1][:2]):
        count = stored.get(document_id, 0)
        if count != total_chunks:
            problems += 1
            mismatched.append((document_id, count))
            print(f"  {namespace}/{filename} ({document_id[:8]}): database says {total_chunks} chunks, "
                  f"Pinecone has {count}")
    if mismatched and args.fix_counts:
        with connect_to_database() as conn, conn.cursor() as cur:
            for document_id, count in mismatched:
                cur.execute("UPDATE documents SET total_chunks = %s, updated_at = NOW() WHERE document_id = %s",
                            (count, document_id))
            conn.commit()
        print(f"  corrected total_chunks for {len(mismatched)} document(s)")

    print("no problems found" if problems == 0 else f"{problems} problem(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
