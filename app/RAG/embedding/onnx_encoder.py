"""
onnx_encoder
============

BAAI/bge-m3 compressed to 8-bit integers, run with ONNX Runtime. Same model, same 1024-dimension
space: its question vectors search the vectors the full model stored in Pinecone.

Measured 2026-12-29 on a laptop short of memory (153 English and Arabic questions): about 40 ms per
question and 0.9 GB of memory, versus 0.3 s to more than 5 s and 2.2 GB for the full model.
"""
import numpy as np

REPO = "Xenova/bge-m3"
# Pinned: other weights would give other scores, and _MIN_SCORE (vector_database/query.py) is
# calibrated for these.
REVISION = "4de13258303883538bd53b696b452bf8099f0858"
MODEL_FILE = "onnx/model_quantized.onnx"
TOKENIZER_FILE = "tokenizer.json"
MAX_TOKENS = 8192  # bge-m3's own limit
_THREADS = 4


def download() -> tuple[str, str]:
    """Local paths of the model and its tokenizer, downloading them if they aren't cached yet."""
    from huggingface_hub import hf_hub_download

    return tuple(hf_hub_download(REPO, name, revision=REVISION) for name in (MODEL_FILE, TOKENIZER_FILE))


class OnnxEncoder:
    """The part of SentenceTransformer the app uses: ``encode(text)`` and ``encode([texts])``.

    Safe to call from several threads at once.
    """

    def __init__(self, session, tokenizer):
        self._session = session
        self._tokenizer = tokenizer

    @classmethod
    def load(cls) -> "OnnxEncoder":
        import onnxruntime
        from tokenizers import Tokenizer

        model_path, tokenizer_path = download()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = _THREADS
        session = onnxruntime.InferenceSession(model_path, options, providers=["CPUExecutionProvider"])
        tokenizer = Tokenizer.from_file(tokenizer_path)
        tokenizer.no_padding()
        tokenizer.enable_truncation(MAX_TOKENS)
        return cls(session, tokenizer)

    def _encode_one(self, text: str) -> np.ndarray:
        ids = np.array([self._tokenizer.encode(text).ids], dtype=np.int64)
        hidden = self._session.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0]
        vector = hidden[0, 0]  # bge-m3 uses the first token's output, normalized to length 1
        return (vector / np.linalg.norm(vector)).astype(np.float32)

    def encode(self, texts, **_ignored) -> np.ndarray:
        """One vector for a string, or one row per text for a list.

        Texts run one at a time on purpose: this kind of compression scales its numbers to the whole
        batch, so in a batch a text's vector would depend on the texts next to it.
        SentenceTransformer's options (batch_size, show_progress_bar) are accepted and unused.
        """
        if isinstance(texts, str):
            return self._encode_one(texts)
        return np.stack([self._encode_one(text) for text in texts]) if len(texts) else np.empty((0, 0), np.float32)
