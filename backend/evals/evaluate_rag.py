"""
Reproducible RAG Retrieval & Verification Evaluation Harness for Ryuu.

Supports two retrieval backends:
1. Offline in-memory evaluation (default): Python BM25 + cosine similarity + RRF + shared hybrid gate.
2. Production-faithful PostgreSQL evaluation (--postgres): Exercises actual pgvector HNSW,
   native PostgreSQL tsvector/GIN full-text search, RRF, reranker, and `hybrid_search`.

Retrieval metrics are strictly separated from answer-generation metrics:
- Retrieval metrics: Recall@1, Recall@3, Recall@5, MRR, Precision@K (note-level),
  Chunk Precision@K (fraction of top-K chunks from expected notes), Negative Rejection Rate.
- Claim-verifier metrics (when `claim_verification_cases` exist): Precision, Recall, F1.
- Generation metrics: Explicitly marked `None` / unavailable unless `--eval-generation`
  is explicitly enabled and synthesizes real answers against retrieved chunks.

Usage:
    cd backend
    EMBEDDING_PROVIDER=fastembed PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_golden_set.json --k 3 --golden-gate
    EMBEDDING_PROVIDER=fastembed PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_realistic_corpus.json --postgres --k 3
"""

import argparse
import asyncio
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings  # noqa: E402
from app.services.chunking import (  # noqa: E402
    bm25_score,
    chunk_markdown_with_metadata,
    cosine_similarity,
    reciprocal_rank_fusion,
    tokenize_text,
)
from app.services.embedding_service import get_embedding_provider  # noqa: E402
from app.services.rag_service import passes_hybrid_retrieval_gate  # noqa: E402
from app.services.reranker import CrossEncoderReranker  # noqa: E402


def evaluate_golden_gate(
    metrics_dict: Dict[str, Any],
    *,
    min_recall: Optional[float] = None,
    min_mrr: Optional[float] = None,
    min_chunk_precision: Optional[float] = None,
    min_verifier_f1: Optional[float] = None,
    min_negative_rejection: Optional[float] = None,
) -> Tuple[bool, List[str]]:
    """
    Single source of truth for golden-gate pass/fail checks shared by CLI, CI, and API.
    """
    req_recall = settings.EVAL_MIN_RECALL_AT_3 if min_recall is None else min_recall
    req_mrr = settings.EVAL_MIN_MRR if min_mrr is None else min_mrr
    req_chunk_prec = settings.EVAL_MIN_CHUNK_PRECISION_AT_3 if min_chunk_precision is None else min_chunk_precision
    req_verifier_f1 = settings.EVAL_MIN_VERIFIER_F1 if min_verifier_f1 is None else min_verifier_f1
    req_neg_rej = settings.EVAL_MIN_NEGATIVE_REJECTION if min_negative_rejection is None else min_negative_rejection

    failures: List[str] = []
    if metrics_dict.get("recall_at_3", 0.0) < req_recall:
        failures.append(f"recall_at_3={metrics_dict.get('recall_at_3')} < {req_recall}")
    if metrics_dict.get("mrr", 0.0) < req_mrr:
        failures.append(f"mrr={metrics_dict.get('mrr')} < {req_mrr}")

    chunk_prec = metrics_dict.get("chunk_precision_at_3")
    if chunk_prec is not None and chunk_prec < req_chunk_prec:
        failures.append(f"chunk_precision_at_3={chunk_prec} < {req_chunk_prec}")

    if "verifier_f1" in metrics_dict and metrics_dict["verifier_f1"] is not None:
        if metrics_dict["verifier_f1"] < req_verifier_f1:
            failures.append(f"verifier_f1={metrics_dict['verifier_f1']} < {req_verifier_f1}")

    neg_rej = metrics_dict.get("negative_rejection_rate")
    if neg_rej is not None and neg_rej < req_neg_rej:
        failures.append(f"negative_rejection_rate={neg_rej} < {req_neg_rej}")

    return len(failures) == 0, failures


def _evaluate_claim_verifier(
    raw: Dict[str, Any],
    corpus_chunks: List[Dict[str, Any]],
) -> Dict[str, Any]:
    cv_cases = raw.get("claim_verification_cases") or []
    if not cv_cases:
        return {}

    from app.services.citation_verifier import LexicalNLIClaimVerifier

    verifier = LexicalNLIClaimVerifier()
    tp = fp = fn = tn = 0
    for case in cv_cases:
        note_chunks = [c for c in corpus_chunks if c["note_id"] == case["source_note_id"]]
        res = verifier.verify(case["claim"], note_chunks)
        predicted_unsupported = bool(res["has_unsupported_claims"])
        actual_unsupported = not bool(case["expected_supported"])
        if predicted_unsupported and actual_unsupported:
            tp += 1
        elif predicted_unsupported and not actual_unsupported:
            fp += 1
        elif not predicted_unsupported and actual_unsupported:
            fn += 1
        else:
            tn += 1

    v_prec = round(tp / max(1, tp + fp), 4)
    v_rec = round(tp / max(1, tp + fn), 4)
    v_f1 = round((2 * v_prec * v_rec) / max(1e-9, v_prec + v_rec), 4) if (v_prec + v_rec) > 0 else 0.0
    return {
        "verifier_cases": len(cv_cases),
        "verifier_precision": v_prec,
        "verifier_recall": v_rec,
        "verifier_f1": v_f1,
    }


def _evaluate_end_to_end_generation(
    positive_queries_with_sources: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]],
) -> Dict[str, Any]:
    """
    Genuinely evaluate generated answers against their retrieved supporting chunks.
    Only invoked when --eval-generation is explicitly requested and GROQ_API_KEY is set.
    """
    if not settings.GROQ_API_KEY:
        return {
            "faithfulness": None,
            "answer_relevance": None,
            "evaluated_queries": 0,
            "status": "unavailable (GROQ_API_KEY not configured)",
        }

    from app.services.rag_service import synthesize_vault_answer

    async def _run_all() -> List[float]:
        scores: List[float] = []
        for q, sources in positive_queries_with_sources:
            if not sources:
                continue
            res = await synthesize_vault_answer(query=q["query"], sources=sources)
            ver = res.get("verification") or {}
            if "faithfulness_score" in ver and ver["faithfulness_score"] is not None:
                scores.append(float(ver["faithfulness_score"]))
        return scores

    faithfulness_scores = asyncio.run(_run_all())
    if not faithfulness_scores:
        return {
            "faithfulness": None,
            "answer_relevance": None,
            "evaluated_queries": 0,
            "status": "unavailable (no positive queries produced retrieved sources)",
        }

    return {
        "faithfulness": round(sum(faithfulness_scores) / len(faithfulness_scores), 4),
        "answer_relevance": None,  # Not measured without a dedicated relevance judge
        "evaluated_queries": len(faithfulness_scores),
        "status": "evaluated (answer_relevance unavailable without dedicated relevance judge)",
    }


def _score_query_results(
    queries: List[Dict[str, Any]],
    retrieve_fn: Any,
    k: int,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Tuple[Dict[str, Any], List[Dict[str, Any]]]], List[float]]:
    recalls_1: List[float] = []
    recalls_3: List[float] = []
    recalls_5: List[float] = []
    precisions_k: List[float] = []
    chunk_precisions_k: List[float] = []
    reciprocal_ranks: List[float] = []
    retrieval_latencies: List[float] = []
    negative_total = 0
    negative_rejected = 0
    per_query_results: List[Dict[str, Any]] = []
    positive_queries_with_sources: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = []

    for q in queries:
        q_start = time.perf_counter()
        scored = retrieve_fn(q)
        q_ms = round((time.perf_counter() - q_start) * 1000, 2)
        retrieval_latencies.append(q_ms)

        ranked_chunks = scored[:k]
        ranked_notes: List[str] = []
        for item in scored:
            if item["note_id"] not in ranked_notes:
                ranked_notes.append(item["note_id"])
            if len(ranked_notes) >= max(5, k):
                break

        expected = set(q["expected_note_ids"])
        if not expected:
            negative_total += 1
            rejected = len(ranked_notes[:k]) == 0
            if rejected:
                negative_rejected += 1
            per_query_results.append(
                {
                    "id": q["id"],
                    "category": q.get("category", "negative"),
                    "expected": [],
                    "retrieved": ranked_notes[:k],
                    "negative_rejected": rejected,
                    "latency_ms": q_ms,
                }
            )
            continue

        positive_queries_with_sources.append((q, ranked_chunks))

        r1 = len([n for n in ranked_notes[:1] if n in expected]) / len(expected)
        r3 = len([n for n in ranked_notes[:3] if n in expected]) / len(expected)
        r5 = len([n for n in ranked_notes[:5] if n in expected]) / len(expected)
        hits_k = [n for n in ranked_notes[:k] if n in expected]
        pk = len(hits_k) / max(1, len(ranked_notes[:k])) if ranked_notes[:k] else 0.0
        chunk_hits = [c for c in ranked_chunks if c["note_id"] in expected]
        chunk_prec = len(chunk_hits) / max(1, len(ranked_chunks)) if ranked_chunks else 0.0

        rr = 0.0
        for rank, nid in enumerate(ranked_notes[:5], start=1):
            if nid in expected:
                rr = 1.0 / rank
                break

        recalls_1.append(r1)
        recalls_3.append(r3)
        recalls_5.append(r5)
        precisions_k.append(pk)
        chunk_precisions_k.append(chunk_prec)
        reciprocal_ranks.append(rr)
        per_query_results.append(
            {
                "id": q["id"],
                "category": q.get("category", "positive"),
                "expected": list(expected),
                "retrieved": ranked_notes[:k],
                "recall_at_1": round(r1, 4),
                "recall_at_3": round(r3, 4),
                f"chunk_precision_at_{k}": round(chunk_prec, 4),
                "reciprocal_rank": round(rr, 4),
                "latency_ms": q_ms,
            }
        )

    chunk_prec_avg = round(sum(chunk_precisions_k) / max(1, len(chunk_precisions_k)), 4)
    metrics_dict: Dict[str, Any] = {
        "recall_at_1": round(sum(recalls_1) / max(1, len(recalls_1)), 4),
        "recall_at_3": round(sum(recalls_3) / max(1, len(recalls_3)), 4),
        "recall_at_5": round(sum(recalls_5) / max(1, len(recalls_5)), 4),
        f"precision_at_{k}": round(sum(precisions_k) / max(1, len(precisions_k)), 4),
        f"chunk_precision_at_{k}": chunk_prec_avg,
        "mrr": round(sum(reciprocal_ranks) / max(1, len(reciprocal_ranks)), 4),
        "negative_rejection_rate": round(negative_rejected / max(1, negative_total), 4) if negative_total else None,
    }
    if k != 3:
        metrics_dict["chunk_precision_at_3"] = chunk_prec_avg
    return metrics_dict, per_query_results, positive_queries_with_sources, retrieval_latencies


def run_evaluation(
    dataset_path: Path,
    k: int = 3,
    alpha: float = 0.65,
    min_similarity: Optional[float] = None,
    high_similarity_bypass: Optional[float] = None,
    mode: str = "hybrid",  # hybrid | vector | bm25
    fusion: str = "rrf",  # rrf | linear
    rerank: bool = False,
    require_fts: Optional[bool] = None,
    eval_generation: bool = False,
) -> Dict[str, Any]:
    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    provider = get_embedding_provider()
    reranker = CrossEncoderReranker() if rerank else None
    if min_similarity is None:
        min_similarity = (
            settings.RAG_MIN_SEMANTIC_SIMILARITY if provider.is_semantic else settings.RAG_MIN_VECTOR_SIMILARITY
        )
    if high_similarity_bypass is None:
        high_similarity_bypass = settings.RAG_HIGH_SIMILARITY_BYPASS
    if require_fts is None:
        require_fts = settings.RAG_REQUIRE_FTS_FOR_ANSWER

    index_start = time.perf_counter()
    corpus_chunks: List[Dict[str, Any]] = []
    for note in raw["notes"]:
        full_text = f"# {note['title']}\n\n{note['content']}"
        for idx, ch in enumerate(chunk_markdown_with_metadata(full_text)):
            corpus_chunks.append(
                {
                    "chunk_id": f"{note['id']}:{idx}",
                    "note_id": note["id"],
                    "title": note["title"],
                    "chunk_index": idx,
                    "chunk_text": ch.text,
                    "text": ch.text,
                    "heading_path": ch.heading_path,
                    "tokens": re.findall(r"\w+", ch.text.lower()),
                }
            )

    vectors = provider.embed_texts([c["text"] for c in corpus_chunks])
    for chunk, vec in zip(corpus_chunks, vectors):
        chunk["vector"] = vec
    index_ms = round((time.perf_counter() - index_start) * 1000, 2)

    avg_len = sum(len(c["tokens"]) for c in corpus_chunks) / max(1, len(corpus_chunks))
    embed_latencies: List[float] = []

    def _retrieve_offline(q: Dict[str, Any]) -> List[Dict[str, Any]]:
        e_start = time.perf_counter()
        q_vec = provider.embed_text(q["query"])
        embed_latencies.append((time.perf_counter() - e_start) * 1000)

        q_tokens = tokenize_text(q["query"], drop_stopwords=True)
        raw_bm25 = [bm25_score(q_tokens, c["tokens"], avg_len) for c in corpus_chunks]
        max_bm25 = max(raw_bm25) if raw_bm25 else 0.0

        vec_pairs = []
        fts_pairs = []
        for chunk, b_raw in zip(corpus_chunks, raw_bm25):
            v_sim = max(0.0, cosine_similarity(q_vec, chunk["vector"]))
            norm_b = (b_raw / max_bm25) if max_bm25 > 0 else 0.0
            vec_pairs.append((chunk, v_sim, b_raw, norm_b))
            if b_raw >= 1.0:
                fts_pairs.append((chunk, v_sim, b_raw, norm_b))

        vec_pairs.sort(key=lambda x: x[1], reverse=True)
        fts_pairs.sort(key=lambda x: x[2], reverse=True)
        vec_ranked_ids = [c["chunk_id"] for c, _, _, _ in vec_pairs[: max(k * 4, 25)]]
        fts_ranked_ids = [c["chunk_id"] for c, _, _, _ in fts_pairs[: max(k * 4, 25)]]
        rrf_map = reciprocal_rank_fusion(vec_ranked_ids, fts_ranked_ids, k=settings.RAG_RRF_K)

        scored = []
        for chunk, v_sim, b_raw, norm_b in vec_pairs:
            if mode == "vector":
                if v_sim < min_similarity:
                    continue
                final = v_sim
            elif mode == "bm25":
                if b_raw < 1.0:
                    continue
                final = norm_b
            else:
                if v_sim < min_similarity and (b_raw < 1.0 or norm_b < 0.35):
                    continue
                if fusion == "rrf":
                    final = rrf_map.get(chunk["chunk_id"], 0.0)
                    if final <= 0.0:
                        continue
                else:
                    final = alpha * v_sim + (1.0 - alpha) * norm_b

            scored.append(
                {
                    "chunk_id": chunk["chunk_id"],
                    "note_id": chunk["note_id"],
                    "title": chunk["title"],
                    "heading_path": chunk["heading_path"],
                    "chunk_text": chunk["chunk_text"],
                    "score": round(final, 6),
                    "vector_similarity": round(v_sim, 4),
                    "lexical_score": round(norm_b, 4),
                    "has_fts_match": b_raw > 0.0,
                }
            )

        if mode == "hybrid" and not passes_hybrid_retrieval_gate(
            scored,
            min_similarity=min_similarity,
            high_similarity_bypass=high_similarity_bypass,
            require_fts=bool(require_fts),
            is_semantic=provider.is_semantic,
        ):
            scored = []

        scored.sort(key=lambda x: x["score"], reverse=True)
        if reranker is not None and scored:
            scored = reranker.rerank(q["query"], scored[: settings.RERANKER_CANDIDATES], top_k=len(scored))
        return scored

    retrieval_metrics, per_query_results, pos_sources, retrieval_latencies = _score_query_results(
        raw["queries"], _retrieve_offline, k=k
    )
    verifier_metrics = _evaluate_claim_verifier(raw, corpus_chunks)

    if eval_generation:
        generation_metrics = _evaluate_end_to_end_generation(pos_sources)
        eval_type = "end_to_end" if generation_metrics.get("faithfulness") is not None else "retrieval_only"
    else:
        generation_metrics = {
            "faithfulness": None,
            "answer_relevance": None,
            "evaluated_queries": 0,
            "status": "unavailable (retrieval-only evaluation)",
        }
        eval_type = "retrieval_only"

    return {
        "eval_type": eval_type,
        "retrieval_backend": "offline",
        "provider": provider.provider_name,
        "model": provider.model_name,
        "is_semantic": provider.is_semantic,
        "mode": mode,
        "fusion": fusion,
        "rerank": rerank,
        "k": k,
        "min_similarity": min_similarity,
        "high_similarity_bypass": high_similarity_bypass,
        "require_fts": bool(require_fts),
        "corpus_notes": len(raw["notes"]),
        "corpus_chunks": len(corpus_chunks),
        "index_latency_ms": index_ms,
        "avg_embed_latency_ms": round(sum(embed_latencies) / max(1, len(embed_latencies)), 2),
        "avg_retrieval_latency_ms": round(sum(retrieval_latencies) / max(1, len(retrieval_latencies)), 2),
        "metrics": {
            **retrieval_metrics,
            **verifier_metrics,
        },
        "generation_metrics": generation_metrics,
        "queries": per_query_results,
    }


def build_postgres_corpus_chunks(
    emb_rows: Sequence[Any],
    db_to_dataset_note_id: Dict[str, str],
) -> List[Dict[str, Any]]:
    """
    Build deterministic corpus chunk records from PostgreSQL NoteEmbedding rows using
    `<dataset_note_id>:<chunk_index>` so claim-verification citations match offline format.
    """
    corpus_chunks: List[Dict[str, Any]] = []
    for emb in emb_rows:
        dataset_note_id = db_to_dataset_note_id.get(emb.note_id, emb.note_id)
        corpus_chunks.append(
            {
                "chunk_id": f"{dataset_note_id}:{emb.chunk_index}",
                "note_id": dataset_note_id,
                "chunk_index": emb.chunk_index,
                "chunk_text": emb.chunk_text,
                "heading_path": emb.heading_path,
            }
        )
    return corpus_chunks


def run_postgres_evaluation(
    dataset_path: Path,
    database_url: Optional[str] = None,
    k: int = 3,
    min_similarity: Optional[float] = None,
    high_similarity_bypass: Optional[float] = None,
    rerank: bool = False,
    require_fts: Optional[bool] = None,
    eval_generation: bool = False,
) -> Dict[str, Any]:
    """
    Production-faithful PostgreSQL evaluation mode.

    Exercises the exact production `index_note_chunks` and `hybrid_search` implementations
    using PostgreSQL pgvector HNSW and native `tsvector` GIN full-text search inside an
    isolated temporary user namespace that is always cleaned up on exit.
    """
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm import sessionmaker

    from app.db.database import normalize_postgres_url
    from app.models.embedding import NoteEmbedding
    from app.models.note import Note
    from app.models.user import User
    from app.services.rag_service import hybrid_search, index_note_chunks
    from app.services.reranker import reset_reranker

    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    provider = get_embedding_provider()

    resolved_url = normalize_postgres_url(database_url or os.environ.get("TEST_DATABASE_URL") or settings.DATABASE_URL)
    engine = create_engine(resolved_url, pool_pre_ping=True)

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            ext = conn.execute(text("SELECT extname FROM pg_extension WHERE extname = 'vector'")).scalar()
            if ext != "vector":
                raise RuntimeError(
                    "PostgreSQL connected, but pgvector extension is not enabled. Run `alembic upgrade head` first."
                )
    except SQLAlchemyError as exc:
        engine.dispose()
        raise RuntimeError(
            f"PostgreSQL evaluation unavailable (failed to connect to {resolved_url.split('@')[-1]}): {exc}. "
            "Start PostgreSQL with `docker compose up -d db` and run `alembic upgrade head`."
        ) from exc

    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionMaker()

    eval_run_tag = uuid.uuid4().hex[:12]
    eval_user_id = f"eval-user-{eval_run_tag}"
    dataset_to_db_note_id: Dict[str, str] = {}
    db_to_dataset_note_id: Dict[str, str] = {}

    orig_reranker_enabled = settings.RERANKER_ENABLED
    orig_require_fts = settings.RAG_REQUIRE_FTS_FOR_ANSWER
    orig_high_bypass = settings.RAG_HIGH_SIMILARITY_BYPASS

    try:
        settings.RERANKER_ENABLED = rerank
        reset_reranker()
        if require_fts is not None:
            settings.RAG_REQUIRE_FTS_FOR_ANSWER = require_fts
        if high_similarity_bypass is not None:
            settings.RAG_HIGH_SIMILARITY_BYPASS = high_similarity_bypass

        eval_user = User(
            id=eval_user_id,
            email=f"eval-{eval_run_tag}@ryuu.internal",
            username=f"eval_{eval_run_tag}",
            hashed_password="not-a-login-password",
            full_name="RAG Evaluation Runner",
            is_active=True,
        )
        db.add(eval_user)
        db.commit()

        index_start = time.perf_counter()
        corpus_chunks: List[Dict[str, Any]] = []
        for note_item in raw["notes"]:
            db_note_id = f"eval-{eval_run_tag}-{note_item['id']}"
            dataset_to_db_note_id[note_item["id"]] = db_note_id
            db_to_dataset_note_id[db_note_id] = note_item["id"]
            note = Note(
                id=db_note_id,
                user_id=eval_user_id,
                title=note_item["title"],
                content=note_item["content"],
                version=1,
                is_archived=False,
            )
            db.add(note)
            db.flush()
            index_note_chunks(note, db, expected_version=1, commit=False)
        db.commit()
        index_ms = round((time.perf_counter() - index_start) * 1000, 2)

        emb_rows = (
            db.query(NoteEmbedding)
            .filter(
                NoteEmbedding.user_id == eval_user_id,
                NoteEmbedding.embedding_model == provider.model_name,
            )
            .all()
        )
        corpus_chunks = build_postgres_corpus_chunks(emb_rows, db_to_dataset_note_id)

        def _retrieve_postgres(q: Dict[str, Any]) -> List[Dict[str, Any]]:
            results = hybrid_search(
                query=q["query"],
                user_id=eval_user_id,
                db=db,
                top_k=max(5, k),
                min_similarity=min_similarity,
            )
            remapped: List[Dict[str, Any]] = []
            for item in results:
                copy_item = dict(item)
                dataset_note_id = db_to_dataset_note_id.get(item["note_id"], item["note_id"])
                copy_item["note_id"] = dataset_note_id
                if "chunk_index" in item and item["chunk_index"] is not None:
                    copy_item["chunk_id"] = f"{dataset_note_id}:{item['chunk_index']}"
                remapped.append(copy_item)
            return remapped

        retrieval_metrics, per_query_results, pos_sources, retrieval_latencies = _score_query_results(
            raw["queries"], _retrieve_postgres, k=k
        )
        verifier_metrics = _evaluate_claim_verifier(raw, corpus_chunks)

        if eval_generation:
            generation_metrics = _evaluate_end_to_end_generation(pos_sources)
            eval_type = "end_to_end" if generation_metrics.get("faithfulness") is not None else "retrieval_only"
        else:
            generation_metrics = {
                "faithfulness": None,
                "answer_relevance": None,
                "evaluated_queries": 0,
                "status": "unavailable (retrieval-only evaluation)",
            }
            eval_type = "retrieval_only"

        effective_min_sim = (
            min_similarity
            if min_similarity is not None
            else (settings.RAG_MIN_SEMANTIC_SIMILARITY if provider.is_semantic else settings.RAG_MIN_VECTOR_SIMILARITY)
        )
        return {
            "eval_type": eval_type,
            "retrieval_backend": "postgres",
            "provider": provider.provider_name,
            "model": provider.model_name,
            "is_semantic": provider.is_semantic,
            "mode": "hybrid",
            "fusion": "rrf",
            "rerank": rerank,
            "k": k,
            "min_similarity": effective_min_sim,
            "high_similarity_bypass": settings.RAG_HIGH_SIMILARITY_BYPASS,
            "require_fts": settings.RAG_REQUIRE_FTS_FOR_ANSWER,
            "corpus_notes": len(raw["notes"]),
            "corpus_chunks": len(corpus_chunks),
            "index_latency_ms": index_ms,
            "avg_embed_latency_ms": None,
            "avg_retrieval_latency_ms": round(sum(retrieval_latencies) / max(1, len(retrieval_latencies)), 2),
            "metrics": {
                **retrieval_metrics,
                **verifier_metrics,
            },
            "generation_metrics": generation_metrics,
            "queries": per_query_results,
        }
    finally:
        settings.RERANKER_ENABLED = orig_reranker_enabled
        settings.RAG_REQUIRE_FTS_FOR_ANSWER = orig_require_fts
        settings.RAG_HIGH_SIMILARITY_BYPASS = orig_high_bypass
        reset_reranker()
        try:
            db.rollback()
            db.query(NoteEmbedding).filter(NoteEmbedding.user_id == eval_user_id).delete(synchronize_session=False)
            db.query(Note).filter(Note.user_id == eval_user_id).delete(synchronize_session=False)
            db.query(User).filter(User.id == eval_user_id).delete(synchronize_session=False)
            db.commit()
        except Exception:
            db.rollback()
        finally:
            db.close()
            engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Ryuu RAG retrieval quality")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path(__file__).resolve().parent / "rag_eval_dataset.json",
    )
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--mode", choices=["hybrid", "vector", "bm25"], default="hybrid")
    parser.add_argument("--fusion", choices=["rrf", "linear"], default="rrf")
    parser.add_argument("--rerank", action="store_true", help="Enable second-stage cross-encoder reranking")
    parser.add_argument("--min-sim", type=float, default=None)
    parser.add_argument("--high-sim-bypass", type=float, default=None)
    parser.add_argument("--no-require-fts", action="store_true", help="Allow answering without an FTS/lexical match")
    parser.add_argument(
        "--postgres",
        action="store_true",
        help="Run production-faithful evaluation against PostgreSQL pgvector HNSW + native tsvector FTS",
    )
    parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="Optional PostgreSQL connection URL for --postgres mode (defaults to TEST_DATABASE_URL / DATABASE_URL)",
    )
    parser.add_argument(
        "--eval-generation",
        action="store_true",
        help="Also run genuine end-to-end answer synthesis & claim-verification faithfulness (requires GROQ_API_KEY)",
    )
    parser.add_argument("--compare", action="store_true", help="Run vector, bm25, linear, RRF, and RRF+rerank")
    parser.add_argument("--golden-gate", action="store_true", help="Fail with exit code 1 if metrics regress")
    parser.add_argument("--min-recall", type=float, default=settings.EVAL_MIN_RECALL_AT_3)
    parser.add_argument("--min-mrr", type=float, default=settings.EVAL_MIN_MRR)
    parser.add_argument("--min-chunk-precision", type=float, default=settings.EVAL_MIN_CHUNK_PRECISION_AT_3)
    parser.add_argument("--min-verifier-f1", type=float, default=settings.EVAL_MIN_VERIFIER_F1)
    parser.add_argument("--min-negative-rejection", type=float, default=settings.EVAL_MIN_NEGATIVE_REJECTION)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    require_fts = False if args.no_require_fts else None

    if args.postgres:
        try:
            report = run_postgres_evaluation(
                dataset_path=args.dataset,
                database_url=args.database_url,
                k=args.k,
                min_similarity=args.min_sim,
                high_similarity_bypass=args.high_sim_bypass,
                rerank=args.rerank,
                require_fts=require_fts,
                eval_generation=args.eval_generation,
            )
        except RuntimeError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            sys.exit(2)
        rendered = json.dumps(report, indent=2)
        if args.golden_gate:
            passed, failures = evaluate_golden_gate(
                report["metrics"],
                min_recall=args.min_recall,
                min_mrr=args.min_mrr,
                min_chunk_precision=args.min_chunk_precision,
                min_verifier_f1=args.min_verifier_f1,
                min_negative_rejection=args.min_negative_rejection,
            )
            if not passed:
                print(rendered)
                print(f"GOLDEN GATE FAILED (postgres): {', '.join(failures)}", file=sys.stderr)
                sys.exit(1)
    elif args.compare:
        comparison = {}
        configs = [
            ("vector", "vector", "linear", False),
            ("bm25", "bm25", "linear", False),
            ("hybrid_linear", "hybrid", "linear", False),
            ("hybrid_rrf", "hybrid", "rrf", False),
            ("hybrid_rrf_rerank", "hybrid", "rrf", True),
        ]
        for label, m, f, r in configs:
            rep = run_evaluation(
                args.dataset,
                k=args.k,
                alpha=settings.RAG_HYBRID_ALPHA,
                min_similarity=args.min_sim,
                high_similarity_bypass=args.high_sim_bypass,
                mode=m,
                fusion=f,
                rerank=r,
                require_fts=require_fts,
                eval_generation=args.eval_generation,
            )
            comparison[label] = {
                "retrieval_backend": rep["retrieval_backend"],
                "eval_type": rep["eval_type"],
                "provider": rep["provider"],
                "is_semantic": rep["is_semantic"],
                "min_similarity": rep["min_similarity"],
                "high_similarity_bypass": rep["high_similarity_bypass"],
                "avg_embed_latency_ms": rep["avg_embed_latency_ms"],
                "avg_retrieval_latency_ms": rep["avg_retrieval_latency_ms"],
                "metrics": rep["metrics"],
                "generation_metrics": rep["generation_metrics"],
            }
        rendered = json.dumps(comparison, indent=2)
    else:
        report = run_evaluation(
            dataset_path=args.dataset,
            k=args.k,
            alpha=settings.RAG_HYBRID_ALPHA,
            min_similarity=args.min_sim,
            high_similarity_bypass=args.high_sim_bypass,
            mode=args.mode,
            fusion=args.fusion,
            rerank=args.rerank,
            require_fts=require_fts,
            eval_generation=args.eval_generation,
        )
        rendered = json.dumps(report, indent=2)
        if args.golden_gate:
            passed, failures = evaluate_golden_gate(
                report["metrics"],
                min_recall=args.min_recall,
                min_mrr=args.min_mrr,
                min_chunk_precision=args.min_chunk_precision,
                min_verifier_f1=args.min_verifier_f1,
                min_negative_rejection=args.min_negative_rejection,
            )
            if not passed:
                print(rendered)
                print(f"GOLDEN GATE FAILED: {', '.join(failures)}", file=sys.stderr)
                sys.exit(1)

    print(rendered)
    if args.out:
        args.out.write_text(rendered + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
