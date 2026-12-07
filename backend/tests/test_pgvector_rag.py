import json
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text

from app.models.ai_generation import AIGeneration
from app.models.note import Note
from app.models.user import User
from app.services.ai_service import generate_ai_insights
from app.services.rag_service import hybrid_search


def test_alembic_migration_and_pgvector_extension(db_session):
    """Verify pgvector extension, latest alembic_version, HNSW index, and new tables exist."""
    ext = db_session.execute(text("SELECT extname FROM pg_extension WHERE extname = 'vector'")).scalar()
    assert ext == "vector"

    version = db_session.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert version == "0008_eval_runs_honest_metrics"

    for idx_name in ("ix_note_embeddings_embedding_hnsw", "ix_note_embeddings_search_vector_gin"):
        idx = db_session.execute(
            text("SELECT indexname FROM pg_indexes WHERE tablename = 'note_embeddings' AND indexname = :idx"),
            {"idx": idx_name},
        ).scalar()
        assert idx == idx_name

    for table_name in ("indexing_jobs", "refresh_tokens"):
        exists = db_session.execute(text("SELECT to_regclass(:tbl)"), {"tbl": f"public.{table_name}"}).scalar()
        assert exists == table_name


def test_embedding_insert_and_similarity_ordering(
    client, user_a_headers, user_b_headers, db_session, run_indexing_worker
):
    """Verify durable indexing worker populates pgvector, ranks relevant notes first, and isolates users."""
    r1 = client.post(
        "/api/notes",
        json={
            "title": "PostgreSQL Vector Search",
            "content": "pgvector HNSW indexes accelerate cosine similarity search in PostgreSQL.",
        },
        headers=user_a_headers,
    )
    assert r1.status_code == 201
    note_pg_id = r1.json()["id"]

    r2 = client.post(
        "/api/notes",
        json={
            "title": "Sourdough Bread Recipe",
            "content": "Mix flour, water, salt, and starter. Bulk ferment for four hours before baking.",
        },
        headers=user_a_headers,
    )
    assert r2.status_code == 201

    r3 = client.post(
        "/api/notes",
        json={
            "title": "User B PostgreSQL Notes",
            "content": "pgvector HNSW cosine similarity in PostgreSQL.",
        },
        headers=user_b_headers,
    )
    assert r3.status_code == 201

    # Drain durable indexing outbox jobs
    summary = run_indexing_worker()
    assert summary["completed"] == 3

    user_a = db_session.query(User).filter(User.username == "usera").first()
    results = hybrid_search("pgvector HNSW cosine similarity", user_a.id, db_session, top_k=5)

    assert len(results) >= 1
    assert results[0]["note_id"] == note_pg_id
    assert all(res["note_id"] != r3.json()["id"] for res in results)


@pytest.mark.asyncio
async def test_ai_generation_upsert_on_conflict(client, user_a_headers, db_session):
    """Verify AIGeneration uses ON CONFLICT (note_id) DO UPDATE without duplicating rows."""
    resp = client.post(
        "/api/notes",
        json={
            "title": "Quarterly Planning",
            "content": "Define Q3 objectives, migrate database to Postgres, and ship CI pipeline.",
        },
        headers=user_a_headers,
    )
    assert resp.status_code == 201
    note_id = resp.json()["id"]
    note = db_session.query(Note).filter(Note.id == note_id).first()

    mock_payload_1 = {
        "data": {
            "summary": "Initial summary",
            "action_items": ["Task 1"],
            "suggested_title": "Q3 Plan v1",
        },
        "model": "llama-3.3-70b-versatile",
        "prompt_tokens": 120,
        "completion_tokens": 45,
        "total_tokens": 165,
        "latency_ms": 210,
    }
    with patch("app.services.ai_service._call_groq_api", new=AsyncMock(return_value=mock_payload_1)):
        res1 = await generate_ai_insights(note, db_session, force_regenerate=True, mode="insights")
    assert res1["summary"] == "Initial summary"
    assert res1["token_count"] == 165

    mock_payload_2 = {
        "data": {
            "summary": "Updated summary",
            "action_items": ["Task 1", "Task 2"],
            "suggested_title": "Q3 Plan v2",
        },
        "model": "llama-3.3-70b-versatile",
        "prompt_tokens": 130,
        "completion_tokens": 55,
        "total_tokens": 185,
        "latency_ms": 190,
    }
    with patch("app.services.ai_service._call_groq_api", new=AsyncMock(return_value=mock_payload_2)):
        res2 = await generate_ai_insights(note, db_session, force_regenerate=True, mode="insights")
    assert res2["summary"] == "Updated summary"

    rows = db_session.query(AIGeneration).filter(AIGeneration.note_id == note_id).all()
    assert len(rows) == 1
    assert rows[0].summary == "Updated summary"
    assert rows[0].token_count == 185
    assert rows[0].prompt_version == "insights"
    assert json.loads(rows[0].action_items) == ["Task 1", "Task 2"]


def test_api_error_paths(client, user_a_headers):
    """Verify error handling for bad inputs, missing resources, and unauthenticated requests."""
    assert client.get("/api/notes").status_code == 403
    assert client.get("/api/notes", headers={"Authorization": "Bearer invalid"}).status_code == 401

    assert client.get("/api/notes/nonexistent-id", headers=user_a_headers).status_code == 404
    assert client.delete("/api/notes/nonexistent-id", headers=user_a_headers).status_code == 404

    resp = client.post("/api/ai/ask-vault", json={"query": "   "}, headers=user_a_headers)
    assert resp.status_code == 422

    created = client.post(
        "/api/notes",
        json={"title": "Initial", "content": "Alpha beta gamma."},
        headers=user_a_headers,
    )
    assert created.status_code == 201
    nid = created.json()["id"]

    updated = client.patch(
        f"/api/notes/{nid}",
        json={"content": "Delta epsilon zeta.", "version": 1},
        headers=user_a_headers,
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2


def test_ai_evals_endpoints(client, user_a_headers, user_b_headers, monkeypatch):
    """Verify /api/ai/evals/run persists honest EvalRun, isolates users, and enforces production authorization."""
    from app.core.config import settings

    list_before = client.get("/api/ai/evals", headers=user_a_headers)
    assert list_before.status_code == 200

    run_resp = client.post("/api/ai/evals/run", headers=user_a_headers)
    assert run_resp.status_code == 201
    data = run_resp.json()
    assert data["dataset_name"] == "rag_golden_set.json"
    assert data["mode"] == "hybrid_rrf"
    assert data["eval_type"] == "retrieval_only"
    assert data["retrieval_backend"] == "offline"
    assert data["generation_faithfulness"] is None
    assert data["answer_relevance"] is None
    assert data["chunk_precision_at_3"] is not None
    assert "recall_at_3" in data

    # User A sees their own eval run; User B must NOT see User A's eval run
    list_a = client.get("/api/ai/evals", headers=user_a_headers)
    assert list_a.status_code == 200
    assert any(r["id"] == data["id"] for r in list_a.json())

    list_b = client.get("/api/ai/evals", headers=user_b_headers)
    assert list_b.status_code == 200
    assert all(r["id"] != data["id"] for r in list_b.json())

    # Production mode blocks unauthorized users from executing evals
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "EVAL_ADMIN_EMAILS", [])
    forbidden = client.post("/api/ai/evals/run", headers=user_a_headers)
    assert forbidden.status_code == 403


@pytest.mark.asyncio
async def test_llm_judge_claim_verifier_flags_and_fallbacks():
    from app.core.config import settings
    from app.services.citation_verifier import LLMJudgeClaimVerifier

    verifier = LLMJudgeClaimVerifier()
    sources = [
        {
            "chunk_id": "c1",
            "note_id": "n1",
            "title": "Architecture",
            "chunk_text": "Ryuu uses PostgreSQL with pgvector HNSW indexes for semantic retrieval.",
        }
    ]
    answer = "Ryuu uses PostgreSQL with pgvector HNSW indexes [Chunk: c1]. It runs on 128 GPUs."

    mock_resp = {
        "data": {
            "verdicts": [
                {
                    "claim": "Ryuu uses PostgreSQL with pgvector HNSW indexes",
                    "supported": True,
                    "supporting_span": "PostgreSQL with pgvector HNSW indexes",
                },
                {"claim": "It runs on 128 GPUs", "supported": False, "supporting_span": "NONE"},
            ],
            "unsupported": ["It runs on 128 GPUs"],
        }
    }
    orig_key = settings.GROQ_API_KEY
    settings.GROQ_API_KEY = "test-key"
    try:
        with patch("app.services.ai_service._call_groq_api", new=AsyncMock(return_value=mock_resp)):
            res = await verifier.verify_async(answer, sources)
        assert res["verifier"] == "llm_judge"
        assert res["has_unsupported_claims"] is True
        assert res["faithfulness_score"] == 0.5

        with patch("app.services.ai_service._call_groq_api", new=AsyncMock(side_effect=RuntimeError("down"))):
            fallback = await verifier.verify_async(answer, sources)
        assert fallback["has_unsupported_claims"] is True
    finally:
        settings.GROQ_API_KEY = orig_key
