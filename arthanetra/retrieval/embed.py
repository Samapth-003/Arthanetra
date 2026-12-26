"""Optional semantic search: all-MiniLM-L6-v2 vectors with FAISS on the CPU.

Vectors live in SQLite beside their passages, so deleting a report deletes its
vectors too. A FAISS index is built in memory from only the passages a
question is allowed to see, which makes cross-company leaks impossible.
"""

from __future__ import annotations

import importlib.util
import os
import threading

from ..config import Settings
from ..errors import NotAvailable


def semantic_installed() -> bool:
    return all(importlib.util.find_spec(m) for m in ("sentence_transformers", "faiss"))


class Embedder:
    _lock = threading.Lock()

    def __init__(self, settings: Settings):
        self.settings = settings
        self.name = settings.embedding_model
        self._model = None

    def _load(self):
        with self._lock:
            if self._model is None:
                if not semantic_installed():
                    raise NotAvailable(
                        "Semantic search is not installed. Run: pip install -r requirements-ml.txt")
                os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
                from sentence_transformers import SentenceTransformer

                try:
                    self._model = SentenceTransformer(
                        self.name, device="cpu", cache_folder=str(self.settings.model_dir),
                        local_files_only=self.settings.models_offline)
                except OSError as error:
                    raise NotAvailable(f"The embedding model could not be loaded: {error}") from error
        return self._model

    def encode(self, texts: list[str]):
        """Unit vectors. A text above the token limit is averaged over windows,
        so its end is not silently ignored."""
        import numpy

        model = self._load()
        limit = model.max_seq_length - 2
        tokenizer = model.tokenizer
        pieces, owner = [], []
        for i, text in enumerate(texts):
            tokens = tokenizer.encode(text, add_special_tokens=False, truncation=False, verbose=False)
            windows = [text] if len(tokens) <= limit else [
                tokenizer.decode(tokens[s:s + limit]) for s in range(0, len(tokens), limit)]
            pieces += windows
            owner += [i] * len(windows)
        vectors = model.encode(pieces, batch_size=64, normalize_embeddings=True,
                               show_progress_bar=False)
        result = numpy.zeros((len(texts), vectors.shape[1]), dtype="float32")
        numpy.add.at(result, owner, vectors)
        return result / numpy.linalg.norm(result, axis=1, keepdims=True).clip(1e-9)


def nearest(vectors, query, limit: int) -> list[tuple[int, float]]:
    """(row, cosine similarity) for the closest rows."""
    import faiss

    index = faiss.IndexFlatIP(vectors.shape[1])
    index.add(vectors)
    scores, rows = index.search(query.reshape(1, -1), min(limit, len(vectors)))
    return [(int(r), float(s)) for r, s in zip(rows[0], scores[0], strict=True) if r >= 0]
