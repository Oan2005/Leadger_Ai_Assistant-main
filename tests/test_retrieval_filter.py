"""O6: archived chunks are filtered in Pinecone, so they no longer take top_k slots. No network.

    python -m unittest tests.test_retrieval_filter -v

Checked against the live index (read-only dry runs): no chunk is archived today, "$ne" also
matches chunks without a status field, and 30 representative queries over both real namespaces
returned identical top-5 results before and after the change.
"""
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from app.RAG.vector_database import query as retrieval  # noqa: E402


def match(i, status="ready", score=0.8):
    metadata = {"text": f"chunk {i}", "document_id": f"doc-{i}", "chunk_index": i}
    if status is not None:
        metadata["status"] = status
    return SimpleNamespace(score=score, metadata=metadata)


class FakeIndex:
    """Applies the {"status": {"$ne": "archived"}} filter the way Pinecone does."""

    def __init__(self, matches):
        self.matches, self.calls = matches, []

    def query(self, vector, top_k, include_metadata, namespace, filter=None):
        self.calls.append({"top_k": top_k, "namespace": namespace, "filter": filter})
        rows = self.matches
        if filter == {"status": {"$ne": "archived"}}:
            rows = [m for m in rows if m.metadata.get("status") != "archived"]
        return SimpleNamespace(matches=rows[:top_k])


class ArchivedFilterTests(unittest.TestCase):
    def query(self, index):
        with mock.patch.object(retrieval, "index", index):
            return retrieval.pinecone_query("q", top_k=5, employee_namespace="acme", query_vector=SimpleNamespace(tolist=lambda: [0.0]))

    def test_the_filter_is_sent_to_pinecone(self):
        index = FakeIndex([match(1)])
        self.query(index)
        self.assertEqual(index.calls, [{"top_k": 5, "namespace": "acme", "filter": {"status": {"$ne": "archived"}}}])

    def test_archived_chunks_no_longer_take_top_k_slots(self):
        # The 3 best matches are archived. Before: 5 fetched, 3 dropped, 2 returned. Now: 5 live ones.
        rows = [match(i, "archived", 0.95) for i in range(3)] + [match(i, score=0.8) for i in range(3, 10)]
        docs = self.query(FakeIndex(rows))
        self.assertEqual([d["chunk_index"] for d in docs], [3, 4, 5, 6, 7])

    def test_chunks_without_a_status_still_count_as_ready(self):
        docs = self.query(FakeIndex([match(1, status=None), match(2)]))
        self.assertEqual([d["chunk_index"] for d in docs], [1, 2])

    def test_an_archived_chunk_that_slips_through_is_still_dropped(self):
        class IgnoresFilter(FakeIndex):
            def query(self, vector, top_k, include_metadata, namespace, filter=None):
                return super().query(vector, top_k, include_metadata, namespace, filter=None)

        docs = self.query(IgnoresFilter([match(1, "archived"), match(2)]))
        self.assertEqual([d["chunk_index"] for d in docs], [2])

    def test_chunks_below_the_calibrated_threshold_are_dropped(self):
        t = retrieval._MIN_SCORE
        docs = self.query(FakeIndex([match(1, score=0.9), match(2, score=t), match(3, score=t - 0.001)]))
        self.assertEqual([d["chunk_index"] for d in docs], [1, 2])
        self.assertEqual(retrieval._MIN_SCORE, 0.45)  # calibrated for the compressed BAAI/bge-m3; see query.py

    def test_a_question_with_only_weak_matches_gets_no_documents(self):
        t = retrieval._MIN_SCORE
        self.assertEqual(self.query(FakeIndex([match(1, score=t - 0.01), match(2, score=t - 0.05)])), [])


if __name__ == "__main__":
    unittest.main()
