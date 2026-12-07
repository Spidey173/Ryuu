import json
import logging
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException

os.environ.setdefault("ENV", "test")
os.environ.setdefault("EMBEDDING_PROVIDER", "test_deterministic")

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings  # noqa: E402
from app.core.observability import MetricsRegistry, StructuredJsonFormatter  # noqa: E402
from app.core.rate_limit import RedisSlidingWindowRateLimiter  # noqa: E402
from app.core.security import (  # noqa: E402
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    get_password_hash,
    hash_refresh_token,
    verify_password,
)
from app.services.chunking import bm25_score, chunk_markdown_with_metadata, cosine_similarity  # noqa: E402
from app.services.embedding_service import (  # noqa: E402
    EmbeddingDimensionMismatchError,
    EmbeddingProviderError,
    _normalize_and_validate,
    get_embedding_provider,
    reset_embedding_provider,
)
from evals.evaluate_rag import run_evaluation  # noqa: E402


def test_cross_process_embedding_determinism():
    """Verify embeddings are identical across separate processes with different PYTHONHASHSEED."""
    code = (
        "import json, os; "
        "os.environ['EMBEDDING_PROVIDER']='test_deterministic'; "
        "from app.services.embedding_service import get_embedding_provider; "
        "print(json.dumps(get_embedding_provider().embed_text('PostgreSQL pgvector HNSW atomic OCC')))"
    )
    env1 = {**os.environ, "PYTHONHASHSEED": "42", "PYTHONPATH": str(BACKEND_DIR)}
    env2 = {**os.environ, "PYTHONHASHSEED": "987654", "PYTHONPATH": str(BACKEND_DIR)}

    v1 = json.loads(subprocess.check_output([sys.executable, "-c", code], env=env1, text=True).strip())
    v2 = json.loads(subprocess.check_output([sys.executable, "-c", code], env=env2, text=True).strip())
    assert len(v1) == 384
    assert v1 == v2


def test_dimension_mismatch_raises():
    with pytest.raises(EmbeddingDimensionMismatchError):
        _normalize_and_validate([0.2] * 128, expected_dim=384, model_name="bad-dim")


def test_production_blocks_test_deterministic():
    orig_env = settings.ENV
    orig_provider = settings.EMBEDDING_PROVIDER
    try:
        settings.ENV = "production"
        settings.EMBEDDING_PROVIDER = "test_deterministic"
        reset_embedding_provider()
        with pytest.raises(EmbeddingProviderError):
            get_embedding_provider()
    finally:
        settings.ENV = orig_env
        settings.EMBEDDING_PROVIDER = orig_provider
        reset_embedding_provider()


def test_heading_aware_chunking_and_long_paragraph_split():
    md = (
        "# Architecture\n\n## Storage\n\n"
        + ("PostgreSQL pgvector HNSW index accelerates vector search. " * 20)
        + "\n\n## Concurrency\n\nAtomic conditional UPDATE prevents lost updates."
    )
    chunks = chunk_markdown_with_metadata(md, chunk_size=250, overlap=40)
    assert len(chunks) >= 3
    headings = [c.heading_path for c in chunks if c.heading_path]
    assert any("Storage" in h for h in headings)
    assert any("Concurrency" in h for h in headings)


def test_pyjwt_and_bcrypt_and_refresh_hashing():
    token = create_access_token({"sub": "user-123"}, expires_delta=timedelta(minutes=5))
    payload = decode_access_token(token)
    assert payload is not None
    assert payload["sub"] == "user-123"
    assert payload["type"] == "access"

    expired = create_access_token({"sub": "user-123"}, expires_delta=timedelta(seconds=-5))
    assert decode_access_token(expired) is None

    raw_rt = generate_refresh_token()
    assert len(raw_rt) >= 40
    assert hash_refresh_token(raw_rt) == hash_refresh_token(raw_rt)
    assert hash_refresh_token(raw_rt) != raw_rt

    hashed = get_password_hash("StrongPass!123")
    assert verify_password("StrongPass!123", hashed) is True
    assert verify_password("WrongPass", hashed) is False


def test_structured_log_redaction_and_metrics():
    formatter = StructuredJsonFormatter()
    record = logging.LogRecord(
        name="ryuu.unit",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Audit test",
        args=(),
        exc_info=None,
    )
    record.structured = {
        "user_id": "u-1",
        "password": "secret",
        "refresh_token": "rt-secret",
        "content": "private note body",
    }
    parsed = json.loads(formatter.format(record))
    assert parsed["user_id"] == "u-1"
    assert parsed["password"] == "[REDACTED]"
    assert parsed["refresh_token"] == "[REDACTED]"
    assert parsed["content"] == "[REDACTED]"

    reg = MetricsRegistry()
    reg.inc("http.requests_total", 3)
    reg.observe_ms("rag.retrieval", 12.5)
    snap = reg.snapshot()
    assert snap["counters"]["http.requests_total"] == 3
    assert snap["latencies"]["rag.retrieval"]["count"] == 1


def test_redis_sliding_window_rate_limiter_and_concurrency():
    import redis

    orig = settings.RATE_LIMIT_ENABLED
    settings.RATE_LIMIT_ENABLED = True
    limiter = RedisSlidingWindowRateLimiter(key_prefix="ryuu:test_rl:")
    try:
        limiter._get_client().ping()
    except redis.exceptions.RedisError:
        limiter.reset_client()
        settings.RATE_LIMIT_ENABLED = orig
        pytest.skip("Redis not reachable on REDIS_URL; start Redis (`docker compose up -d redis`) to run this test")
    limiter.reset()
    try:
        limiter.check("client-1", limit=2, window_seconds=60, category="read")
        limiter.check("client-1", limit=2, window_seconds=60, category="read")
        with pytest.raises(HTTPException) as exc_info:
            limiter.check("client-1", limit=2, window_seconds=60, category="read")
        assert exc_info.value.status_code == 429

        # Concurrency test: 10 threads race for 5 slots -> exactly 5 succeed, 5 get 429
        def _hit(_idx: int) -> int:
            try:
                limiter.check("concurrent-client", limit=5, window_seconds=60, category="auth")
                return 200
            except HTTPException as exc:
                return exc.status_code

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(_hit, range(10)))

        assert results.count(200) == 5
        assert results.count(429) == 5
    finally:
        limiter.reset()
        limiter.reset_client()
        settings.RATE_LIMIT_ENABLED = orig


def test_redis_rate_limiter_fallback_when_down():
    orig = settings.RATE_LIMIT_ENABLED
    settings.RATE_LIMIT_ENABLED = True
    down_limiter = RedisSlidingWindowRateLimiter(redis_url="redis://127.0.0.1:1/0", key_prefix="ryuu:down:")
    try:
        # Read category fails OPEN when Redis is unreachable
        down_limiter.check("read-client", limit=1, window_seconds=60, category="read")

        # Auth category fails CLOSED (503) when Redis is unreachable
        with pytest.raises(HTTPException) as exc_info:
            down_limiter.check("auth-client", limit=1, window_seconds=60, category="auth")
        assert exc_info.value.status_code == 503
    finally:
        down_limiter.reset_client()
        settings.RATE_LIMIT_ENABLED = orig


def test_rag_evaluation_metrics_meet_threshold():
    from app.services.chunking import reciprocal_rank_fusion
    from app.services.reranker import CrossEncoderReranker, NoOpReranker

    settings.EMBEDDING_PROVIDER = "test_deterministic"
    reset_embedding_provider()
    dataset_path = BACKEND_DIR / "evals" / "rag_eval_dataset.json"
    report = run_evaluation(dataset_path, k=3, fusion="rrf")
    assert report["metrics"]["recall_at_3"] >= 0.85
    assert report["metrics"]["mrr"] >= 0.75
    assert report["metrics"]["chunk_precision_at_3"] >= 0.85
    assert report["metrics"]["negative_rejection_rate"] == 1.0
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert bm25_score(["pgvector"], ["pgvector", "hnsw"], 2.0) > 0.0

    rrf = reciprocal_rank_fusion(["c1", "c2"], ["c2", "c3"], k=60)
    assert rrf["c2"] > rrf["c1"]
    assert rrf["c2"] > rrf["c3"]

    cands = [
        {"chunk_id": "a", "title": "Cooking", "chunk_text": "Bake sourdough bread", "score": 0.5},
        {"chunk_id": "b", "title": "Postgres", "chunk_text": "pgvector HNSW cosine search", "score": 0.5},
    ]
    assert [c["chunk_id"] for c in NoOpReranker().rerank("pgvector HNSW", cands, top_k=1)] == ["a"]
    reranked = CrossEncoderReranker().rerank("pgvector HNSW", cands, top_k=2)
    assert reranked[0]["chunk_id"] == "b"


def test_citation_verifier_flags_unsupported_claims():
    from app.services.citation_verifier import LexicalNLIClaimVerifier

    verifier = LexicalNLIClaimVerifier()
    sources = [
        {
            "chunk_id": "chunk-occ-1",
            "note_id": "note-occ",
            "title": "OCC Design",
            "chunk_text": "Ryuu prevents lost updates using conditional SQL UPDATE with HTTP 409 Conflict.",
        }
    ]

    supported_answer = (
        "Ryuu prevents lost updates using conditional SQL UPDATE and returns HTTP 409 Conflict [Chunk: chunk-occ-1]."
    )
    res_ok = verifier.verify(supported_answer, sources)
    assert res_ok["has_unsupported_claims"] is False
    assert res_ok["faithfulness_score"] == 1.0

    mixed_answer = (
        "Ryuu prevents lost updates using conditional SQL UPDATE [Chunk: chunk-occ-1]. "
        "It also deploys 99 Kubernetes clusters automatically."
    )
    res_bad = verifier.verify(mixed_answer, sources)
    assert res_bad["has_unsupported_claims"] is True
    assert len(res_bad["unsupported_claims"]) == 1
    assert res_bad["faithfulness_score"] == 0.5


def test_otel_trace_id_in_logs_and_prometheus_metrics():
    from app.core.observability import configure_otel, get_tracer, render_prometheus_metrics

    configure_otel()
    tracer = get_tracer("ryuu.test")
    formatter = StructuredJsonFormatter()
    with tracer.start_as_current_span("test-span"):
        record = logging.LogRecord(
            name="ryuu.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Traced log",
            args=(),
            exc_info=None,
        )
        parsed = json.loads(formatter.format(record))
        assert "trace_id" in parsed and len(parsed["trace_id"]) == 32
        assert "span_id" in parsed and len(parsed["span_id"]) == 16

    payload, ctype = render_prometheus_metrics(
        queue_depth={
            "pending": 2,
            "processing": 1,
            "completed": 5,
            "failed": 0,
            "superseded": 0,
            "oldest_pending_age_seconds": 1.5,
        },
        pool_stats={"size": 5, "checkedin": 4, "checkedout": 1, "overflow": 0},
    )
    text_out = payload.decode("utf-8")
    assert "text/plain" in ctype
    assert "ryuu_outbox_queue_depth" in text_out
    assert "ryuu_db_pool_connections" in text_out


def test_outbox_trace_linking_roundtrip():
    from app.core.observability import configure_otel, extract_trace_link, get_tracer, inject_traceparent

    configure_otel()
    tracer = get_tracer("ryuu.test")
    with tracer.start_as_current_span("originating-request") as req_span:
        req_ctx = req_span.get_span_context()
        tp = inject_traceparent()
        assert tp is not None and tp.startswith("00-")

    link = extract_trace_link(tp)
    assert link is not None
    assert link.context.trace_id == req_ctx.trace_id
    assert link.context.span_id == req_ctx.span_id
