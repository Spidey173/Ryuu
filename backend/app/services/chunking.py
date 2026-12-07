import re
from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np

STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "do",
        "does",
        "for",
        "from",
        "how",
        "if",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
        "you",
        "your",
    }
)


@dataclass
class MarkdownChunk:
    text: str
    heading_path: Optional[str] = None


def tokenize_text(text: str, drop_stopwords: bool = False) -> List[str]:
    tokens = [t for t in re.findall(r"\w+", (text or "").lower()) if len(t) >= 2]
    if drop_stopwords:
        return [t for t in tokens if t not in STOPWORDS]
    return tokens


def _split_long_block(block: str, chunk_size: int, overlap: int) -> List[str]:
    """Split an oversized single paragraph on sentence or word boundaries."""
    if len(block) <= chunk_size:
        return [block]

    parts: List[str] = []
    start = 0
    step = max(1, chunk_size - overlap)
    while start < len(block):
        end = min(len(block), start + chunk_size)
        if end < len(block):
            ws = block.rfind(" ", start + step // 2, end)
            if ws > start:
                end = ws
        segment = block[start:end].strip()
        if segment:
            parts.append(segment)
        if end >= len(block):
            break
        start = max(start + 1, end - overlap)
    return parts


def chunk_markdown_with_metadata(
    text: str,
    chunk_size: int = 500,
    overlap: int = 80,
) -> List[MarkdownChunk]:
    """
    Heading-aware Markdown chunker that preserves section hierarchy metadata
    and safely splits oversized paragraphs.
    """
    if not text or not text.strip():
        return []

    heading_stack: List[tuple[int, str]] = []
    blocks: List[tuple[Optional[str], str]] = []
    current_lines: List[str] = []

    def _current_heading() -> Optional[str]:
        if not heading_stack:
            return None
        return " > ".join(h for _, h in heading_stack)

    def _flush_lines() -> None:
        nonlocal current_lines
        joined = "\n".join(current_lines).strip()
        if joined:
            blocks.append((_current_heading(), joined))
        current_lines = []

    for raw_line in text.splitlines():
        heading_match = re.match(r"^(#{1,6})\s+(.+?)\s*$", raw_line)
        if heading_match:
            _flush_lines()
            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
            current_lines.append(raw_line)
        elif not raw_line.strip():
            _flush_lines()
        else:
            current_lines.append(raw_line)
    _flush_lines()

    chunks: List[MarkdownChunk] = []
    buf_text = ""
    buf_heading: Optional[str] = None

    for heading, block in blocks:
        sub_blocks = _split_long_block(block, chunk_size=chunk_size, overlap=overlap)
        for sub in sub_blocks:
            if not buf_text:
                buf_text = sub
                buf_heading = heading
            elif heading == buf_heading and len(buf_text) + len(sub) + 2 <= chunk_size:
                buf_text = f"{buf_text}\n\n{sub}"
            else:
                chunks.append(MarkdownChunk(text=buf_text, heading_path=buf_heading))
                overlap_prefix = (
                    buf_text[-overlap:].strip()
                    if (overlap > 0 and heading == buf_heading and len(buf_text) > overlap)
                    else ""
                )
                buf_text = f"{overlap_prefix}\n\n{sub}".strip() if overlap_prefix else sub
                buf_heading = heading

    if buf_text:
        chunks.append(MarkdownChunk(text=buf_text, heading_path=buf_heading))

    return chunks


def chunk_markdown(text: str, chunk_size: int = 500, overlap: int = 80) -> List[str]:
    """Backward-compatible wrapper returning chunk strings."""
    return [c.text for c in chunk_markdown_with_metadata(text, chunk_size=chunk_size, overlap=overlap)]


def bm25_score(
    query_tokens: List[str],
    doc_tokens: List[str],
    avg_doc_len: float,
    k1: float = 1.5,
    b: float = 0.75,
) -> float:
    """Calculate BM25 term-saturation relevance score for a single document (ignoring stopwords)."""
    if not doc_tokens or not query_tokens:
        return 0.0

    doc_len = len(doc_tokens)
    score = 0.0
    for q in set(query_tokens):
        if q in STOPWORDS:
            continue
        freq = doc_tokens.count(q)
        if freq == 0:
            continue
        num = freq * (k1 + 1)
        den = freq + k1 * (1 - b + b * (doc_len / (avg_doc_len or 1.0)))
        score += num / den
    return score


def cosine_similarity(v1: List[float], v2: List[float]) -> float:
    """Compute cosine similarity between two vectors."""
    a = np.asarray(v1, dtype=np.float32)
    b = np.asarray(v2, dtype=np.float32)
    norm_a = float(np.linalg.norm(a))
    norm_b = float(np.linalg.norm(b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return float(np.dot(a, b) / (norm_a * norm_b))


def reciprocal_rank_fusion(
    vector_ranked_ids: List[str],
    fts_ranked_ids: List[str],
    k: int = 60,
) -> Dict[str, float]:
    """Compute Reciprocal Rank Fusion (RRF) scores from two 1-indexed ranked ID lists."""
    scores: Dict[str, float] = {}
    for rank, item_id in enumerate(vector_ranked_ids, start=1):
        scores[item_id] = scores.get(item_id, 0.0) + 1.0 / (k + rank)
    for rank, item_id in enumerate(fts_ranked_ids, start=1):
        scores[item_id] = scores.get(item_id, 0.0) + 1.0 / (k + rank)
    return scores
