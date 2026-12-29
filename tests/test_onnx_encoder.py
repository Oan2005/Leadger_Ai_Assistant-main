"""The compressed embedding model's wrapper (app/RAG/embedding/onnx_encoder.py), without the model."""
import unittest
from types import SimpleNamespace

import numpy as np

from app.RAG.embedding.onnx_encoder import OnnxEncoder


class FakeTokenizer:
    def encode(self, text):
        return SimpleNamespace(ids=[0, *(ord(c) for c in text), 2])


class FakeSession:
    """Returns hidden states whose first token depends on the text; other tokens are noise."""

    def __init__(self):
        self.shapes = []

    def run(self, outputs, feed):
        ids, mask = feed["input_ids"], feed["attention_mask"]
        assert ids.dtype == mask.dtype == np.int64 and ids.shape == mask.shape and mask.all()
        self.shapes.append(ids.shape)
        hidden = np.full((*ids.shape, 2), 99.0, dtype=np.float32)
        hidden[:, 0] = [3.0 * ids.shape[1], 4.0 * ids.shape[1]]
        return [hidden]


class OnnxEncoderTests(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession()
        self.encoder = OnnxEncoder(self.session, FakeTokenizer())

    def test_a_string_gives_one_normalized_vector_from_the_first_token(self):
        vector = self.encoder.encode("hello")
        self.assertEqual(vector.dtype, np.float32)
        np.testing.assert_allclose(vector, [0.6, 0.8], rtol=1e-6)

    def test_a_list_gives_one_row_per_text(self):
        vectors = self.encoder.encode(["a", "longer"], batch_size=32, show_progress_bar=False)
        self.assertEqual(vectors.shape, (2, 2))

    def test_texts_run_one_at_a_time_so_a_vector_never_depends_on_its_neighbours(self):
        self.encoder.encode(["a", "longer"])
        self.assertEqual(self.session.shapes, [(1, 3), (1, 8)])

    def test_an_empty_list_gives_no_rows(self):
        self.assertEqual(len(self.encoder.encode([])), 0)


if __name__ == "__main__":
    unittest.main()
