import logging
import threading
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.services.chunking import tokenize_text

logger = logging.getLogger(__name__)


class Reranker(ABC):
    """Pluggable second-stage reranker interface for retrieved RAG chunks."""

    name: str

    @abstractmethod
    def rerank(self, query: str, candidates: List[Dict[str, Any]], top_k: int) -> List[Dict[str, Any]]:
        """Score and return up to `top_k` candidates ordered by descending relevance."""


class NoOpReranker(Reranker):
    name = "noop"

    def rerank(self, query: str, candidates: List[Dict[str, Any]], top_k: int) -> List[Dict[str, Any]]:
        return candidates[:top_k]


class CrossEncoderReranker(Reranker):
    """
    Cross-encoder reranker backed by FastEmbed TextCrossEncoder when available,
    falling back to deterministic query-term coverage + RRF blend in offline/test
    environments where the ONNX cross-encoder weights are not downloaded.
    """

    def __init__(self, model_name: Optional[str] = None) -> None:
        self.model_name = model_name or settings.RERANKER_MODEL
        self.name = f"cross_encoder:{self.model_name}"
        self._lock = threading.Lock()
        self._encoder: Any = None
        self._load_attempted = False

    def _get_encoder(self) -> Any:
        if self._load_attempted:
            return self._encoder
        with self._lock:
            if not self._load_attempted:
                self._load_attempted = True
                if settings.ENV.lower() == "test" or settings.EMBEDDING_PROVIDER == "test_deterministic":
                    self._encoder = None
                    return None
                try:
                    from fastembed.rerank.cross_encoder import TextCrossEncoder

                    self._encoder = TextCrossEncoder(model_name=self.model_name)
                except Exception as exc:
                    logger.warning(
                        "FastEmbed TextCrossEncoder unavailable; using lexical-coverage rerank fallback",
                        extra={"structured": {"model": self.model_name, "error": str(exc)}},
                    )
                    self._encoder = None
            return self._encoder

    def rerank(self, query: str, candidates: List[Dict[str, Any]], top_k: int) -> List[Dict[str, Any]]:
        if not candidates or top_k <= 0:
            return []

        encoder = self._get_encoder()
        if encoder is not None:
            docs = [str(c.get("chunk_text", "")) for c in candidates]
            scores = list(encoder.rerank(query, docs))
            ranked = []
            for cand, ce_score in zip(candidates, scores):
                item = dict(cand)
                item["rerank_score"] = round(float(ce_score), 4)
                ranked.append(item)
            ranked.sort(key=lambda x: x["rerank_score"], reverse=True)
            return ranked[:top_k]

        # Deterministic fallback when cross-encoder weights are unavailable
        q_tokens = set(tokenize_text(query, drop_stopwords=True))
        ranked = []
        for cand in candidates:
            text = f"{cand.get('title', '')} {cand.get('heading_path', '')} {cand.get('chunk_text', '')}"
            c_tokens = set(tokenize_text(text, drop_stopwords=True))
            overlap = len(q_tokens & c_tokens) / max(1, len(q_tokens)) if q_tokens else 0.0
            base_score = float(cand.get("score", 0.0))
            blended = 0.65 * base_score + 0.35 * overlap
            item = dict(cand)
            item["rerank_score"] = round(blended, 4)
            ranked.append(item)
        ranked.sort(key=lambda x: x["rerank_score"], reverse=True)
        return ranked[:top_k]


_reranker_lock = threading.Lock()
_reranker_instance: Optional[Reranker] = None


def get_reranker() -> Reranker:
    global _reranker_instance
    if not settings.RERANKER_ENABLED:
        return NoOpReranker()
    with _reranker_lock:
        if _reranker_instance is None:
            _reranker_instance = CrossEncoderReranker(model_name=settings.RERANKER_MODEL)
        return _reranker_instance


def reset_reranker() -> None:
    global _reranker_instance
    with _reranker_lock:
        _reranker_instance = None
