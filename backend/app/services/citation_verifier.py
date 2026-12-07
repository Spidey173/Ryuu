import logging
import re
from abc import ABC, abstractmethod
from typing import Any, Dict, List

from app.core.config import settings
from app.services.chunking import tokenize_text

logger = logging.getLogger(__name__)

_CHUNK_CITE_RE = re.compile(r"\[Chunk:\s*([^\]]+)\]", re.IGNORECASE)
_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")


def _split_claims(answer: str) -> List[str]:
    """Split an answer into non-trivial sentence-level claims."""
    if not answer or not answer.strip():
        return []
    raw_lines = [ln.strip() for ln in answer.splitlines() if ln.strip()]
    claims: List[str] = []
    for line in raw_lines:
        if line.startswith("#"):
            continue
        cleaned = re.sub(r"^[-*•\d.)\s]+", "", line).strip()
        if not cleaned:
            continue
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\[])", cleaned)
        for sent in sentences:
            s = sent.strip()
            if len(tokenize_text(s, drop_stopwords=True)) >= 2:
                claims.append(s)
    return claims


class ClaimVerifier(ABC):
    """Interface for verifying generated claims against their cited note chunks."""

    name: str

    @abstractmethod
    def verify(self, answer: str, sources: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Synchronously verify claims in `answer` against `sources`."""

    async def verify_async(self, answer: str, sources: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self.verify(answer, sources)


class LexicalNLIClaimVerifier(ClaimVerifier):
    """
    Deterministic claim-to-chunk verifier checking:
    1. Every factual claim carries at least one valid [Chunk: <id>] citation present in `sources`.
    2. Numeric figures in the claim appear in the cited chunk(s).
    3. Content-token overlap between the claim and cited chunk(s) meets entailment threshold.
    """

    name = "nli_heuristic"

    def __init__(self, min_overlap: float = 0.30) -> None:
        self.min_overlap = min_overlap

    def verify(self, answer: str, sources: List[Dict[str, Any]]) -> Dict[str, Any]:
        source_map: Dict[str, Dict[str, Any]] = {}
        for s in sources:
            cid = str(s.get("chunk_id") or f"{s.get('note_id')}:{s.get('chunk_index', 0)}")
            source_map[cid] = s

        claims = _split_claims(answer)
        if not claims:
            return {
                "verifier": self.name,
                "faithfulness_score": 1.0,
                "has_unsupported_claims": False,
                "unsupported_claims": [],
                "claims": [],
            }

        verified_claims: List[Dict[str, Any]] = []
        unsupported_claims: List[str] = []

        for claim in claims:
            cited_ids = [m.strip() for m in _CHUNK_CITE_RE.findall(claim) if m.strip()]
            valid_ids = [cid for cid in cited_ids if cid in source_map]

            if not cited_ids:
                verified_claims.append(
                    {
                        "text": claim,
                        "cited_chunk_ids": [],
                        "supported": False,
                        "confidence": 0.0,
                        "reason": "Missing inline [Chunk: <id>] citation",
                    }
                )
                unsupported_claims.append(claim)
                continue

            if not valid_ids:
                verified_claims.append(
                    {
                        "text": claim,
                        "cited_chunk_ids": cited_ids,
                        "supported": False,
                        "confidence": 0.0,
                        "reason": "Cited chunk ID not found in retrieved context",
                    }
                )
                unsupported_claims.append(claim)
                continue

            combined_chunk_text = " ".join(
                f"{source_map[cid].get('title', '')} {source_map[cid].get('chunk_text', '')}" for cid in valid_ids
            )
            claim_body = _CHUNK_CITE_RE.sub("", claim)
            claim_tokens = set(tokenize_text(claim_body, drop_stopwords=True))
            chunk_tokens = set(tokenize_text(combined_chunk_text, drop_stopwords=True))

            overlap = len(claim_tokens & chunk_tokens) / max(1, len(claim_tokens)) if claim_tokens else 1.0
            claim_nums = set(_NUMBER_RE.findall(claim_body))
            chunk_nums = set(_NUMBER_RE.findall(combined_chunk_text))
            missing_nums = claim_nums - chunk_nums

            if missing_nums:
                verified_claims.append(
                    {
                        "text": claim,
                        "cited_chunk_ids": valid_ids,
                        "supported": False,
                        "confidence": round(overlap * 0.5, 3),
                        "reason": f"Numeric value(s) {sorted(missing_nums)} not found in cited chunk",
                    }
                )
                unsupported_claims.append(claim)
            elif overlap < self.min_overlap:
                verified_claims.append(
                    {
                        "text": claim,
                        "cited_chunk_ids": valid_ids,
                        "supported": False,
                        "confidence": round(overlap, 3),
                        "reason": f"Low semantic/lexical support ({overlap:.0%}) against cited chunk",
                    }
                )
                unsupported_claims.append(claim)
            else:
                verified_claims.append(
                    {
                        "text": claim,
                        "cited_chunk_ids": valid_ids,
                        "supported": True,
                        "confidence": round(min(1.0, overlap + 0.25), 3),
                        "reason": "Supported by cited chunk",
                    }
                )

        supported_count = sum(1 for c in verified_claims if c["supported"])
        faithfulness = round(supported_count / len(verified_claims), 4) if verified_claims else 1.0
        return {
            "verifier": self.name,
            "faithfulness_score": faithfulness,
            "has_unsupported_claims": len(unsupported_claims) > 0,
            "unsupported_claims": unsupported_claims,
            "claims": verified_claims,
        }


class LLMJudgeClaimVerifier(LexicalNLIClaimVerifier):
    """
    Optional LLM-as-judge verifier that falls back cleanly to LexicalNLIClaimVerifier
    when LLM credentials are absent or upstream calls fail.
    """

    name = "llm_judge"

    async def verify_async(self, answer: str, sources: List[Dict[str, Any]]) -> Dict[str, Any]:
        heuristic_report = self.verify(answer, sources)
        if not settings.GROQ_API_KEY or not heuristic_report["claims"]:
            return heuristic_report

        try:
            from app.services.ai_service import _call_groq_api

            source_snippets = "\n".join(
                f"[{s.get('chunk_id', s.get('note_id'))}]: {s.get('chunk_text', '')}" for s in sources
            )
            claims_list = "\n".join(f"- {c['text']}" for c in heuristic_report["claims"])
            messages = [
                {
                    "role": "system",
                    "content": (
                        "You are a strict citation verifier. For each claim, verify every entity, number, and mechanism "
                        "against its cited chunk and quote the exact supporting span from the chunk before deciding. "
                        "Flag any claim that introduces an unsupported entity, number, or mechanism. Return ONLY JSON: "
                        '{"verdicts": [{"claim": "claim text", "supported": true/false, "supporting_span": "exact quote or NONE"}], '
                        '"unsupported": ["exact claim text not directly supported by its cited chunk"]}'
                    ),
                },
                {
                    "role": "user",
                    "content": f"Chunks:\n{source_snippets}\n\nClaims:\n{claims_list}",
                },
            ]
            res = await _call_groq_api(messages, settings.GROQ_MODEL or "qwen/qwen3.8-27b")
            data = res.get("data", res) if isinstance(res, dict) else {}
            flagged = set(data.get("unsupported", []) or [])
            for v_item in data.get("verdicts", []) or []:
                if isinstance(v_item, dict) and v_item.get("supported") is False and v_item.get("claim"):
                    flagged.add(str(v_item["claim"]))
            if flagged:

                def _norm(s: str) -> str:
                    return re.sub(r"\s+", " ", _CHUNK_CITE_RE.sub("", s)).rstrip(" .!?").strip().lower()

                norm_flagged = {_norm(f) for f in flagged if isinstance(f, str) and f.strip()}
                for c in heuristic_report["claims"]:
                    c_norm = _norm(c["text"])
                    if (c["text"] in flagged or (c_norm and c_norm in norm_flagged)) and c["supported"]:
                        c["supported"] = False
                        c["reason"] = "Flagged as unsupported by LLM judge"
                        heuristic_report["unsupported_claims"].append(c["text"])
                supported_count = sum(1 for c in heuristic_report["claims"] if c["supported"])
                heuristic_report["faithfulness_score"] = round(supported_count / len(heuristic_report["claims"]), 4)
                heuristic_report["has_unsupported_claims"] = len(heuristic_report["unsupported_claims"]) > 0
            heuristic_report["verifier"] = self.name
            return heuristic_report
        except Exception:
            logger.warning("LLM judge verification failed; returning heuristic verification")
            return heuristic_report


def get_claim_verifier() -> ClaimVerifier:
    if settings.CITATION_VERIFIER_MODE == "llm_judge":
        return LLMJudgeClaimVerifier()
    return LexicalNLIClaimVerifier()
