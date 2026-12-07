import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from app.core.config import settings
from app.core.observability import StructuredJsonFormatter
from app.models.embedding import NoteEmbedding
from app.models.indexing_job import IndexingJob
from app.services.ai_service import stream_groq_inference
from app.services.embedding_service import (
    EmbeddingDimensionMismatchError,
    EmbeddingProviderError,
    _normalize_and_validate,
    get_embedding_provider,
    reset_embedding_provider,
)
from app.services.indexing_service import execute_indexing_job, process_pending_jobs_once
from app.services.rag_service import chunk_markdown_with_metadata


def test_embedding_deterministic_across_process_restarts():
    """
    Spawn two separate Python subprocesses with different PYTHONHASHSEED values and verify
    the generated embeddings are bit-for-bit identical (proving Python's randomized hash()
    is never used).
    """
    backend_dir = Path(__file__).resolve().parent.parent
    code = (
        "import json, os; "
        "os.environ['EMBEDDING_PROVIDER']='test_deterministic'; "
        "from app.services.rag_service import generate_embedding; "
        "print(json.dumps(generate_embedding('PostgreSQL pgvector HNSW atomic OCC')))"
    )
    env1 = {**os.environ, "PYTHONHASHSEED": "111", "PYTHONPATH": str(backend_dir)}
    env2 = {**os.environ, "PYTHONHASHSEED": "999999", "PYTHONPATH": str(backend_dir)}

    out1 = subprocess.check_output([sys.executable, "-c", code], env=env1, text=True).strip()
    out2 = subprocess.check_output([sys.executable, "-c", code], env=env2, text=True).strip()
    v1 = json.loads(out1)
    v2 = json.loads(out2)

    assert len(v1) == 384
    assert v1 == v2


def test_embedding_dimension_mismatch_detected():
    with pytest.raises(EmbeddingDimensionMismatchError):
        _normalize_and_validate([0.1] * 128, expected_dim=384, model_name="wrong-dim-model")


def test_production_blocks_test_deterministic_provider():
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


def test_heading_aware_chunking_splits_long_paragraphs():
    md = (
        "# System Architecture\n\n"
        "## Storage\n\n"
        + ("PostgreSQL pgvector handles cosine distance efficiently. " * 20)
        + "\n\n## Concurrency\n\nAtomic conditional UPDATE statements prevent lost updates."
    )
    chunks = chunk_markdown_with_metadata(md, chunk_size=250, overlap=40)
    assert len(chunks) >= 3
    headings = [c.heading_path for c in chunks if c.heading_path]
    assert any("Storage" in h for h in headings)
    assert any("Concurrency" in h for h in headings)


def test_durable_outbox_indexing_retry_and_no_corruption_on_provider_failure(
    client, user_a_headers, db_session, run_indexing_worker
):
    """
    Prove that when the embedding provider fails during re-indexing:
    1. Existing NoteEmbedding rows are NOT deleted or corrupted.
    2. The failed job schedules a retry with backoff (status='pending', attempts=1).
    3. After max_attempts, the job transitions to status='failed'.
    """
    created = client.post(
        "/api/notes",
        json={"title": "Resilient Note", "content": "Initial verified content for vector index."},
        headers=user_a_headers,
    )
    assert created.status_code == 201
    note_id = created.json()["id"]

    # First index succeeds
    assert run_indexing_worker()["completed"] == 1
    initial_rows = db_session.query(NoteEmbedding).filter(NoteEmbedding.note_id == note_id).all()
    assert len(initial_rows) == 1
    initial_chunk_text = initial_rows[0].chunk_text

    # Update note -> enqueues v2 job
    upd = client.patch(
        f"/api/notes/{note_id}",
        json={"content": "Updated content while provider is down.", "version": 1},
        headers=user_a_headers,
    )
    assert upd.status_code == 200

    # Simulate provider outage
    provider = get_embedding_provider()
    with patch.object(provider, "embed_texts", side_effect=EmbeddingProviderError("Provider 503")):
        res = process_pending_jobs_once(db_session, max_jobs=5)
        assert res["retry_scheduled"] == 1

    # Old embeddings MUST still be intact!
    surviving_rows = db_session.query(NoteEmbedding).filter(NoteEmbedding.note_id == note_id).all()
    assert len(surviving_rows) == 1
    assert surviving_rows[0].chunk_text == initial_chunk_text

    # Exhaust remaining attempts -> transitions to 'failed'
    job = db_session.query(IndexingJob).filter(IndexingJob.note_id == note_id, IndexingJob.target_version == 2).first()
    assert job is not None
    job.attempts = job.max_attempts
    job.status = "processing"
    db_session.commit()

    with patch.object(provider, "embed_texts", side_effect=EmbeddingProviderError("Still down")):
        outcome = execute_indexing_job(db_session, job)
    assert outcome == "failed"
    db_session.refresh(job)
    assert job.status == "failed"
    assert "Still down" in (job.last_error or "")


def test_stale_indexing_job_cannot_overwrite_newer_note_version(
    client, user_a_headers, db_session, run_indexing_worker
):
    """Prove an older indexing job (v1) is marked superseded when the note is already at v2."""
    created = client.post(
        "/api/notes",
        json={"title": "Versioned", "content": "Version 1 body"},
        headers=user_a_headers,
    )
    note_id = created.json()["id"]

    # Update immediately to v2 before worker drains v1
    updated = client.patch(
        f"/api/notes/{note_id}",
        json={"content": "Version 2 authoritative body", "version": 1},
        headers=user_a_headers,
    )
    assert updated.status_code == 200

    v1_job = (
        db_session.query(IndexingJob).filter(IndexingJob.note_id == note_id, IndexingJob.target_version == 1).first()
    )
    assert v1_job is not None
    assert v1_job.status == "superseded"

    # Drain v2 job
    summary = run_indexing_worker()
    assert summary["completed"] == 1

    # Even if a stale v1 job were executed directly, stale-version guard prevents overwrite
    v1_job.status = "processing"
    db_session.commit()
    assert execute_indexing_job(db_session, v1_job) == "superseded"

    rows = db_session.query(NoteEmbedding).filter(NoteEmbedding.note_id == note_id).all()
    assert len(rows) == 1
    assert rows[0].note_version == 2
    assert "Version 2 authoritative body" in rows[0].chunk_text


def test_model_mismatch_filtering_and_vault_status(client, user_a_headers, db_session, run_indexing_worker):
    """Verify retrieval never mixes chunks from a different embedding_model and reports stale chunks."""
    created = client.post(
        "/api/notes",
        json={"title": "Model Test", "content": "Distributed consensus and Raft leader election."},
        headers=user_a_headers,
    )
    note_id = created.json()["id"]
    assert run_indexing_worker()["completed"] == 1

    # Simulate legacy chunks from an older embedding model
    db_session.query(NoteEmbedding).filter(NoteEmbedding.note_id == note_id).update(
        {"embedding_model": "legacy-model-v0"}
    )
    db_session.commit()

    status_resp = client.get("/api/ai/vault-status", headers=user_a_headers)
    assert status_resp.status_code == 200
    body = status_resp.json()
    assert body["indexed_chunks"] == 0
    assert body["stale_model_chunks"] == 1

    # Trigger reindex endpoint -> enqueues fresh job for active model
    reindex_resp = client.post("/api/ai/reindex", headers=user_a_headers)
    assert reindex_resp.status_code == 202
    assert reindex_resp.json()["enqueued_notes"] == 1


def test_cross_user_isolation_on_indexing_and_ai_endpoints(client, user_a_headers, user_b_headers):
    created = client.post(
        "/api/notes",
        json={"title": "User A Secret", "content": "Confidential roadmap details exceeding twenty characters."},
        headers=user_a_headers,
    )
    note_id = created.json()["id"]

    # User B cannot view User A's note indexing status or generate/stream AI on User A's note
    assert client.get(f"/api/notes/{note_id}/indexing-status", headers=user_b_headers).status_code == 404
    assert client.post("/api/ai/generate", json={"note_id": note_id}, headers=user_b_headers).status_code == 404
    assert client.post("/api/ai/stream", json={"note_id": note_id}, headers=user_b_headers).status_code == 404

    # User B's indexing jobs list must not contain User A's note_id
    jobs_b = client.get("/api/ai/indexing-jobs", headers=user_b_headers)
    assert jobs_b.status_code == 200
    assert all(j["note_id"] != note_id for j in jobs_b.json())


def test_notes_pagination_headers(client, user_a_headers):
    for i in range(5):
        client.post("/api/notes", json={"title": f"Note {i}", "content": f"Body {i}"}, headers=user_a_headers)

    resp = client.get("/api/notes?limit=2&offset=1", headers=user_a_headers)
    assert resp.status_code == 200
    assert resp.headers.get("X-Total-Count") == "5"
    assert len(resp.json()) == 2


@pytest.mark.asyncio
async def test_sse_stream_cancels_on_client_disconnect():
    """Verify stream_groq_inference stops immediately when is_disconnected returns True."""

    async def already_disconnected() -> bool:
        return True

    orig_key = settings.GROQ_API_KEY
    settings.GROQ_API_KEY = "test-key"
    try:
        chunks = []
        async for chunk in stream_groq_inference(
            [{"role": "user", "content": "hi"}],
            "llama-3.1-8b-instant",
            is_disconnected=already_disconnected,
        ):
            chunks.append(chunk)
        assert chunks == []
    finally:
        settings.GROQ_API_KEY = orig_key


def test_structured_logging_redacts_sensitive_fields():
    formatter = StructuredJsonFormatter()
    record = logging.LogRecord(
        name="ryuu.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Auth event",
        args=(),
        exc_info=None,
    )
    record.structured = {
        "user_id": "u-1",
        "password": "super-secret-password",
        "access_token": "jwt-token-value",
        "api_key": "gsk_secret",
        "content": "private note text",
    }
    rendered = json.loads(formatter.format(record))
    assert rendered["user_id"] == "u-1"
    assert rendered["password"] == "[REDACTED]"
    assert rendered["access_token"] == "[REDACTED]"
    assert rendered["api_key"] == "[REDACTED]"
    assert rendered["content"] == "[REDACTED]"


def test_rag_evaluation_benchmark():
    from evals.evaluate_rag import run_evaluation

    dataset_path = Path(__file__).resolve().parent.parent / "evals" / "rag_eval_dataset.json"
    report = run_evaluation(dataset_path, k=3)
    assert report["metrics"]["recall_at_3"] >= 0.85
    assert report["metrics"]["mrr"] >= 0.75
    assert report["metrics"]["negative_rejection_rate"] == 1.0
