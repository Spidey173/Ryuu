import hashlib
import logging
import re
import threading
import time
from abc import ABC, abstractmethod
from typing import Any, List, Optional, cast

import httpx
import numpy as np

from app.core.config import settings
from app.core.observability import metrics

logger = logging.getLogger(__name__)


class EmbeddingProviderError(RuntimeError):
    """Raised when the configured embedding provider fails to produce embeddings."""


class EmbeddingDimensionMismatchError(ValueError):
    """Raised when an embedding vector dimension does not match the configured schema."""


class EmbeddingProvider(ABC):
    provider_name: str
    model_name: str
    dimensions: int
    is_semantic: bool = True

    @abstractmethod
    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        """Return L2-normalized embedding vectors for a batch of texts."""

    def embed_text(self, text: str) -> List[float]:
        results = self.embed_texts([text])
        return results[0]


def _normalize_and_validate(vec: List[float], expected_dim: int, model_name: str) -> List[float]:
    if len(vec) != expected_dim:
        raise EmbeddingDimensionMismatchError(
            f"Embedding model '{model_name}' produced dimension {len(vec)}, expected {expected_dim}."
        )
    arr = np.asarray(vec, dtype=np.float32)
    if not np.all(np.isfinite(arr)):
        raise EmbeddingProviderError(f"Embedding model '{model_name}' returned non-finite values.")
    norm = float(np.linalg.norm(arr))
    if norm > 0.0:
        arr = arr / norm
    return cast(List[float], arr.tolist())


class FastEmbedProvider(EmbeddingProvider):
    """Local ONNX semantic embedding provider using FastEmbed (e.g., BAAI/bge-small-en-v1.5)."""

    provider_name = "fastembed"
    is_semantic = True

    def __init__(self, model_name: str, dimensions: int) -> None:
        self.model_name = model_name
        self.dimensions = dimensions
        self._lock = threading.Lock()
        self._model: Any = None

    def _get_model(self) -> Any:
        if self._model is None:
            with self._lock:
                if self._model is None:
                    try:
                        from fastembed import TextEmbedding
                    except ImportError as exc:
                        raise EmbeddingProviderError(
                            "FastEmbed is not installed. Install 'fastembed' or configure "
                            "EMBEDDING_PROVIDER=openai_compatible."
                        ) from exc
                    try:
                        self._model = TextEmbedding(model_name=self.model_name)
                    except Exception as exc:
                        raise EmbeddingProviderError(
                            f"Failed to initialize FastEmbed model '{self.model_name}': {exc}"
                        ) from exc
        return self._model

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        start = time.perf_counter()
        try:
            model = self._get_model()
            raw_vectors = list(model.embed(texts))
            validated = [_normalize_and_validate(list(v), self.dimensions, self.model_name) for v in raw_vectors]
            metrics.observe_ms("embedding.generate", (time.perf_counter() - start) * 1000)
            metrics.inc("embedding.requests")
            return validated
        except (EmbeddingProviderError, EmbeddingDimensionMismatchError):
            metrics.inc("embedding.errors")
            raise
        except Exception as exc:
            metrics.inc("embedding.errors")
            raise EmbeddingProviderError(f"FastEmbed inference failed: {exc}") from exc


class OpenAICompatibleEmbeddingProvider(EmbeddingProvider):
    """HTTP semantic embedding provider for OpenAI-compatible /v1/embeddings endpoints."""

    provider_name = "openai_compatible"
    is_semantic = True

    def __init__(
        self,
        model_name: str,
        dimensions: int,
        api_url: str,
        api_key: str,
        timeout: float = 15.0,
    ) -> None:
        if not api_url:
            raise EmbeddingProviderError("EMBEDDING_API_URL is required for openai_compatible provider.")
        self.model_name = model_name
        self.dimensions = dimensions
        self.api_url = api_url
        self.api_key = api_key
        self.timeout = timeout

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        start = time.perf_counter()
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {"model": self.model_name, "input": texts}
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(self.api_url, headers=headers, json=payload)
                resp.raise_for_status()
                body = resp.json()
            data = sorted(body["data"], key=lambda item: item.get("index", 0))
            vectors = [_normalize_and_validate(item["embedding"], self.dimensions, self.model_name) for item in data]
            metrics.observe_ms("embedding.generate", (time.perf_counter() - start) * 1000)
            metrics.inc("embedding.requests")
            return vectors
        except (EmbeddingProviderError, EmbeddingDimensionMismatchError):
            metrics.inc("embedding.errors")
            raise
        except Exception as exc:
            metrics.inc("embedding.errors")
            raise EmbeddingProviderError(f"HTTP embedding provider request failed: {exc}") from exc


class DeterministicTestEmbeddingProvider(EmbeddingProvider):
    """
    Process-independent cryptographic BLAKE2b bag-of-ngrams projection strictly for
    offline unit tests when EMBEDDING_PROVIDER=test_deterministic is explicitly set.

    Unlike Python's built-in hash(), BLAKE2b is 100% deterministic across processes and restarts.
    Marked is_semantic=False and blocked in ENV=production.
    """

    provider_name = "test_deterministic"
    is_semantic = False

    def __init__(self, model_name: str, dimensions: int) -> None:
        self.model_name = model_name
        self.dimensions = dimensions

    @staticmethod
    def _stable_index_and_sign(token: str, dim: int) -> tuple[int, float]:
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "big")
        idx = val % dim
        sign = 1.0 if ((val >> 1) & 1) == 0 else -1.0
        return idx, sign

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        from app.services.chunking import STOPWORDS

        out: List[List[float]] = []
        for text in texts:
            words = [w for w in re.findall(r"\w+", (text or "").lower()) if len(w) >= 2 and w not in STOPWORDS]
            vec = np.zeros(self.dimensions, dtype=np.float32)
            for word in words:
                idx, sign = self._stable_index_and_sign(f"w:{word}", self.dimensions)
                vec[idx] += sign * 2.5
                padded = f"_{word}_"
                for j in range(max(1, len(padded) - 2)):
                    tri = padded[j : j + 3]
                    t_idx, t_sign = self._stable_index_and_sign(f"t:{tri}", self.dimensions)
                    vec[t_idx] += t_sign * 0.25
            out.append(_normalize_and_validate(vec.tolist(), self.dimensions, self.model_name))
        return out


_provider_lock = threading.Lock()
_cached_provider: Optional[EmbeddingProvider] = None
_cached_key: Optional[tuple[str, str, int, str, str]] = None


def get_embedding_provider() -> EmbeddingProvider:
    """Return the configured embedding provider singleton, recreating if settings change."""
    global _cached_provider, _cached_key
    key = (
        settings.EMBEDDING_PROVIDER,
        settings.EMBEDDING_MODEL,
        settings.EMBEDDING_DIMENSIONS,
        settings.EMBEDDING_API_URL,
        settings.EMBEDDING_API_KEY,
    )
    if _cached_provider is not None and _cached_key == key:
        return _cached_provider

    with _provider_lock:
        if _cached_provider is not None and _cached_key == key:
            return _cached_provider

        provider_name = settings.EMBEDDING_PROVIDER.lower()
        if provider_name == "fastembed":
            provider: EmbeddingProvider = FastEmbedProvider(
                model_name=settings.EMBEDDING_MODEL,
                dimensions=settings.EMBEDDING_DIMENSIONS,
            )
        elif provider_name == "openai_compatible":
            provider = OpenAICompatibleEmbeddingProvider(
                model_name=settings.EMBEDDING_MODEL,
                dimensions=settings.EMBEDDING_DIMENSIONS,
                api_url=settings.EMBEDDING_API_URL,
                api_key=settings.EMBEDDING_API_KEY,
                timeout=settings.EMBEDDING_TIMEOUT_SECONDS,
            )
        elif provider_name == "test_deterministic":
            if settings.ENV.lower() == "production":
                raise EmbeddingProviderError("test_deterministic embedding provider cannot be used in production.")
            provider = DeterministicTestEmbeddingProvider(
                model_name=settings.EMBEDDING_MODEL,
                dimensions=settings.EMBEDDING_DIMENSIONS,
            )
        else:
            raise EmbeddingProviderError(f"Unsupported EMBEDDING_PROVIDER: {settings.EMBEDDING_PROVIDER}")

        _cached_provider = provider
        _cached_key = key
        return provider


def reset_embedding_provider() -> None:
    global _cached_provider, _cached_key
    with _provider_lock:
        _cached_provider = None
        _cached_key = None
