"""
Copy every chunk from one Pinecone index into another, re-embedded with a different model.

Vector IDs, namespaces and metadata (document_id, chunk_index, status, text, ...) are kept, so the
documents table and conversation_documents keep pointing at the same chunks. The source index is
only read. Safe to re-run: upserting the same IDs again overwrites them.

    python -m scripts.migrate_embeddings --dry-run      # show what would be copied
    python -m scripts.migrate_embeddings                # create the target index if needed and copy

Defaults: hr (bge-base-en-v1.5, 768) -> hr-m3 (BAAI/bge-m3, 1024), AWS us-east-1, cosine.
Rollback: set PINECONE_INDEX=hr and EMBEDDING_MODEL=BAAI/bge-base-en-v1.5; the source is untouched.
"""
import argparse
import os
import sys
import time

from dotenv import load_dotenv
from pinecone import Pinecone, ServerlessSpec

load_dotenv()

BATCH = 64
SKIP_NAMESPACES = {"__default__"}  # vectors written without a namespace; not reachable by any company


def list_ids(index, namespace):
    ids, token = [], None
    while True:
        kwargs = {"namespace": namespace}
        if token:
            kwargs["pagination_token"] = token
        resp = index.list_paginated(**kwargs)
        ids += [v.id for v in resp.vectors]
        token = resp.pagination.next if resp.pagination else None
        if not token:
            return ids


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", default="hr")
    parser.add_argument("--target", default="hr-m3")
    parser.add_argument("--model", default="BAAI/bge-m3")
    parser.add_argument("--dimension", type=int, default=1024)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
    source = pc.Index(args.source)
    stats = source.describe_index_stats()
    namespaces = {name: ns.vector_count for name, ns in stats.namespaces.items() if name not in SKIP_NAMESPACES}
    print(f"source {args.source}: {namespaces} (skipping {sorted(SKIP_NAMESPACES & set(stats.namespaces))})")
    if args.dry_run:
        return

    if not pc.has_index(args.target):
        src = pc.describe_index(args.source)
        print(f"creating {args.target}: {args.dimension} dims, cosine, {src.spec.serverless.cloud} {src.spec.serverless.region}")
        pc.create_index(name=args.target, dimension=args.dimension, metric="cosine",
                        spec=ServerlessSpec(cloud=src.spec.serverless.cloud, region=src.spec.serverless.region))
    target = pc.Index(args.target)
    existing = {name for name in target.describe_index_stats().namespaces}

    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer(args.model)

    for namespace, expected in namespaces.items():
        ids = list_ids(source, namespace)
        if not ids:
            if namespace not in existing:
                target.create_namespace(name=namespace)  # empty company namespaces keep existing
            print(f"  {namespace}: empty, namespace created")
            continue
        copied = 0
        for k in range(0, len(ids), BATCH):
            fetched = source.fetch(ids=ids[k:k + BATCH], namespace=namespace).vectors
            records = [(vid, v.metadata) for vid, v in fetched.items()]
            vectors = model.encode([m["text"] for _, m in records], batch_size=16, normalize_embeddings=True)
            target.upsert(vectors=[{"id": vid, "values": vec.tolist(), "metadata": m}
                                   for (vid, m), vec in zip(records, vectors)], namespace=namespace)
            copied += len(records)
        print(f"  {namespace}: {copied}/{len(ids)} copied")

    # Serverless indexes are eventually consistent: wait for the counts to catch up, then compare.
    for _ in range(30):
        got = {name: ns.vector_count for name, ns in target.describe_index_stats().namespaces.items()}
        if all(got.get(n, 0) >= len(list_ids(source, n)) for n in namespaces):
            break
        time.sleep(2)
    mismatched = {n: (len(list_ids(source, n)), got.get(n, 0)) for n in namespaces if got.get(n, 0) != len(list_ids(source, n))}
    print("target counts:", got)
    if mismatched:
        print("MISMATCH (source, target):", mismatched)
        sys.exit(1)
    print("all namespaces match")


if __name__ == "__main__":
    main()
