"""Embeddings turn text into vectors, so passages with similar meaning end up close together."""

import hashlib
import math
import os
import re
import threading
from typing import Protocol


class Embedder(Protocol):
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class FastEmbedder:
    """BAAI/bge-small-en-v1.5 running locally on the CPU (ONNX). No API key, no cost per call.

    The model (~130 MB) downloads on first use and is then cached.
    """

    def __init__(self, model_name: str, cache_dir: str | None = None):
        self.model_name = model_name
        self.cache_dir = cache_dir
        self.dim = 384
        self._model = None
        self._lock = threading.Lock()

    def _get(self):
        with self._lock:
            if self._model is None:
                os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                from fastembed import TextEmbedding  # imported lazily: slow to import

                self._model = TextEmbedding(self.model_name, cache_dir=self.cache_dir)
            return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._get().passage_embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._get().query_embed(text))).tolist()


class HashEmbedder:
    """Word-hashing "embedding": matches shared words, not meaning. For tests and offline checks."""

    dim = 512
    _stop = set("a an the is are was were be to of and or in on at for with do does i you we it my our your".split())

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            if word in self._stop:
                continue
            word = word[:-1] if len(word) > 3 and word.endswith("s") else word
            h = int(hashlib.md5(word.encode()).hexdigest(), 16)
            vec[h % self.dim] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


def make_embedder(kind: str, model_name: str, cache_dir: str | None = None) -> Embedder:
    if kind == "fastembed":
        return FastEmbedder(model_name, cache_dir)
    if kind == "hash":
        return HashEmbedder()
    raise ValueError(f"Unknown EMBEDDER {kind!r}: use 'fastembed' or 'hash'")
