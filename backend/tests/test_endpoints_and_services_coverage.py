from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.core.config import settings
from app.services import ai_service
from app.services.reranker import CrossEncoderReranker, NoOpReranker, get_reranker, reset_reranker


def test_health_and_readiness_endpoints(client, monkeypatch):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    ready = client.get("/api/ready")
    assert ready.status_code == 200
    body = ready.json()
    assert body["status"] == "ready"
    assert body["pgvector"] == "enabled"


def test_metrics_and_prometheus_endpoints(client, user_a_headers, monkeypatch):
    monkeypatch.setattr(settings, "METRICS_API_KEY", "test-metrics-secret-key")

    # Unauthenticated -> 401
    assert client.get("/api/metrics").status_code == 401
    assert client.get("/api/metrics/prometheus").status_code == 401

    # Valid X-Metrics-Key -> 200
    m_resp = client.get("/api/metrics", headers={"X-Metrics-Key": "test-metrics-secret-key"})
    assert m_resp.status_code == 200
    assert "indexing_queue" in m_resp.json()
    assert "db_pool" in m_resp.json()

    p_resp = client.get("/api/metrics/prometheus", headers={"X-Metrics-Key": "test-metrics-secret-key"})
    assert p_resp.status_code == 200

    # Valid Bearer token in non-production -> 200
    assert client.get("/api/metrics", headers=user_a_headers).status_code == 200
    assert client.get("/api/metrics/prometheus", headers=user_a_headers).status_code == 200


def test_reranker_paths_and_singleton(monkeypatch):
    reset_reranker()
    monkeypatch.setattr(settings, "RERANKER_ENABLED", False)
    assert isinstance(get_reranker(), NoOpReranker)

    monkeypatch.setattr(settings, "RERANKER_ENABLED", True)
    r1 = get_reranker()
    r2 = get_reranker()
    assert isinstance(r1, CrossEncoderReranker)
    assert r1 is r2

    # Empty / non-positive top_k
    assert r1.rerank("query", [], 3) == []
    assert r1.rerank("query", [{"chunk_text": "hello"}], 0) == []

    # Mocked cross-encoder path
    fake_encoder = MagicMock()
    fake_encoder.rerank.return_value = [0.2, 0.9]
    r1._load_attempted = True
    r1._encoder = fake_encoder
    ranked = r1.rerank(
        "postgres",
        [
            {"chunk_text": "first chunk", "score": 0.8},
            {"chunk_text": "second chunk", "score": 0.4},
        ],
        top_k=2,
    )
    assert ranked[0]["chunk_text"] == "second chunk"
    assert ranked[0]["rerank_score"] == 0.9

    # Deterministic fallback path
    r1._encoder = None
    fallback = r1.rerank(
        "postgres",
        [
            {"title": "Unrelated", "chunk_text": "bananas", "score": 0.5},
            {"title": "Postgres", "chunk_text": "postgres indexing", "score": 0.5},
        ],
        top_k=2,
    )
    assert fallback[0]["title"] == "Postgres"
    reset_reranker()


def test_parse_json_content_variants():
    assert ai_service._parse_json_content('{"summary": "ok"}') == {"summary": "ok"}
    fenced = 'Here is the JSON:\n```json\n{"summary": "fenced"}\n```'
    assert ai_service._parse_json_content(fenced) == {"summary": "fenced"}
    with pytest.raises(RuntimeError, match="malformed JSON"):
        ai_service._parse_json_content("not json at all")


@pytest.mark.asyncio
async def test_call_groq_api_success_fallback_and_errors(monkeypatch):
    monkeypatch.setattr(settings, "GROQ_API_KEY", "")
    with pytest.raises(ValueError, match="not configured"):
        await ai_service._call_groq_api([{"role": "user", "content": "hi"}], "model-a")

    monkeypatch.setattr(settings, "GROQ_API_KEY", "gsk-test-key")
    monkeypatch.setattr(ai_service, "_groq_model_candidates", lambda m: ["model-a", "model-b"])

    # First model returns 429, second returns 200
    resp_429 = MagicMock(status_code=429)
    resp_200 = MagicMock(
        status_code=200,
        json=lambda: {
            "choices": [{"message": {"content": '{"summary": "ok", "action_items": [], "suggested_title": "T"}'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
    )
    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.post = AsyncMock(side_effect=[resp_429, resp_200])

    with patch("app.services.ai_service.httpx.AsyncClient", return_value=mock_client):
        res = await ai_service._call_groq_api([{"role": "user", "content": "hi"}], "model-a")

    assert res["model"] == "model-b"
    assert res["total_tokens"] == 15
    assert res["data"]["summary"] == "ok"

    # All models time out -> RuntimeError
    mock_client_timeout = AsyncMock()
    mock_client_timeout.__aenter__.return_value = mock_client_timeout
    mock_client_timeout.post = AsyncMock(side_effect=httpx.TimeoutException("timeout"))

    with patch("app.services.ai_service.httpx.AsyncClient", return_value=mock_client_timeout):
        with pytest.raises(RuntimeError, match="failed across all configured models"):
            await ai_service._call_groq_api([{"role": "user", "content": "hi"}], "model-a")


@pytest.mark.asyncio
async def test_generate_ai_insights_detached_cache_miss_and_hit(db_session, user_a_headers, client, monkeypatch):
    # Create a real note so foreign key constraint on ai_generations.note_id is satisfied
    note_resp = client.post(
        "/api/notes",
        json={"title": "Detached Note", "content": "Sufficient content for detached AI insights generation test."},
        headers=user_a_headers,
    )
    assert note_resp.status_code == 201
    note_id = note_resp.json()["id"]

    # Point SessionLocal in detached helper to the test db_session engine/session
    from app.db import database as db_mod
    from sqlalchemy.orm import sessionmaker

    TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=db_session.get_bind())
    monkeypatch.setattr(db_mod, "SessionLocal", TestSessionLocal)

    mock_groq = AsyncMock(
        return_value={
            "data": {"summary": "Detached summary", "action_items": "Single item", "suggested_title": "Better Title"},
            "model": "qwen-test",
            "prompt_tokens": 12,
            "completion_tokens": 8,
            "total_tokens": 20,
            "latency_ms": 42,
        }
    )

    try:
        with patch("app.services.ai_service._call_groq_api", mock_groq):
            first = await ai_service.generate_ai_insights_detached(
                note_id=note_id,
                note_title="Detached Note",
                note_content="Sufficient content for detached AI insights generation test.",
                mode="insights",
            )
            assert first["cached"] is False
            assert first["summary"] == "Detached summary"
            assert first["action_items"] == ["Single item"]

            second = await ai_service.generate_ai_insights_detached(
                note_id=note_id,
                note_title="Detached Note",
                note_content="Sufficient content for detached AI insights generation test.",
                mode="insights",
            )
            assert second["cached"] is True
            assert second["summary"] == "Detached summary"
            assert mock_groq.await_count == 1
    finally:
        # Clean up committed row from TestSessionLocal
        from app.models.ai_generation import AIGeneration

        cleanup = TestSessionLocal()
        try:
            cleanup.query(AIGeneration).filter(AIGeneration.note_id == note_id).delete()
            cleanup.commit()
        finally:
            cleanup.close()
