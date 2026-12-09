"""Embedding provider interface, startup preloader, and deterministic test embedder."""

import asyncio
import hashlib
import math
import re
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class EmbeddingProvider(ABC):
    """Abstract embedding interface for ChromaDB indexing and retrieval."""

    @abstractmethod
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of documents into dense float vectors."""

    def embed_query(self, text: str) -> list[float]:
        """Embed a single query string."""
        return self.embed_texts([text])[0]


class HashEmbedder(EmbeddingProvider):
    """Deterministic L2-normalized token/trigram embedder for offline & CI tests."""

    def __init__(self, dim: int = 384) -> None:
        """Initialize fixed-dimension deterministic embedder."""
        self._dim = dim

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Project normalized tokens and character trigrams into a unit vector."""
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self._dim
            lowered = text.lower()
            tokens = _TOKEN_RE.findall(lowered)
            features = list(tokens)
            for tok in tokens:
                if len(tok) >= 3:
                    features.extend(tok[i : i + 3] for i in range(len(tok) - 2))
            if not features:
                features = [lowered or "empty"]
            for feat in features:
                digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
                idx = int.from_bytes(digest[:4], "little") % self._dim
                sign = 1.0 if (digest[4] & 1) == 0 else -1.0
                vec[idx] += sign
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


class SentenceTransformerEmbedder(EmbeddingProvider):
    """Production SentenceTransformer embedder loaded once at startup."""

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        """Store model name; call load() at startup off the event loop."""
        self._model_name = model_name
        self._model: SentenceTransformer | None = None

    def load(self) -> None:
        """Load the SentenceTransformer model into memory."""
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self._model_name)

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Encode texts using the loaded SentenceTransformer model."""
        if self._model is None:
            self.load()
        model = self._model
        assert model is not None
        arr = model.encode(texts, normalize_embeddings=True)
        return [[float(x) for x in row] for row in arr]


_cached_embedder: EmbeddingProvider | None = None


def get_embedder(model_name: str, *, use_hash_fallback: bool = False) -> EmbeddingProvider:
    """Return process-wide embedder instance."""
    global _cached_embedder
    if use_hash_fallback:
        return HashEmbedder()
    if _cached_embedder is None:
        _cached_embedder = SentenceTransformerEmbedder(model_name=model_name)
    return _cached_embedder


async def preload_embedder_async(model_name: str) -> None:
    """Load the SentenceTransformer model once at startup off the asyncio event loop."""
    embedder = get_embedder(model_name, use_hash_fallback=False)
    if isinstance(embedder, SentenceTransformerEmbedder):
        await asyncio.to_thread(embedder.load)
