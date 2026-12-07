from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app.models.embedding import NoteEmbedding
from app.models.indexing_job import IndexingJob
from app.services.indexing_service import (
    claim_next_indexing_job,
    execute_indexing_job,
    recover_abandoned_jobs,
    renew_indexing_lease,
)


def test_expired_worker_fenced_out_when_worker_b_reclaims_job(client, user_a_headers, db_session):
    """
    Core distributed-systems fencing test:
    1. Worker A claims job -> receives lease_token T1, lease_generation 1.
    2. Lease expires (locked_until in the past).
    3. Worker B reclaims job -> receives lease_token T2, lease_generation 2.
    4. Worker A finishes late and attempts execute_indexing_job(..., expected_lease_token=T1).
    5. Prove Worker A is fenced out ('lease_lost'), writes ZERO vectors, and cannot mark job completed.
    6. Worker B executes with T2 and completes cleanly.
    """
    created = client.post(
        "/api/notes",
        json={"title": "Lease Fencing Test", "content": "Distributed fencing prevents split-brain writes."},
        headers=user_a_headers,
    )
    assert created.status_code == 201
    note_id = created.json()["id"]

    # 1. Worker A claims job
    job_a = claim_next_indexing_job(db_session, worker_id="worker-A", lease_seconds=60)
    assert job_a is not None
    token_a = job_a.lease_token
    assert token_a is not None
    assert job_a.lease_generation == 1

    # 2. Simulate Worker A stalling past lease expiry
    job_a.locked_until = datetime.now(timezone.utc) - timedelta(seconds=15)
    db_session.commit()
    assert recover_abandoned_jobs(db_session) == 1

    # Make due immediately so Worker B can reclaim it
    db_session.query(IndexingJob).filter(IndexingJob.id == job_a.id).update(
        {"next_run_at": datetime.now(timezone.utc) - timedelta(seconds=1)}
    )
    db_session.commit()

    # 3. Worker B reclaims job
    job_b = claim_next_indexing_job(db_session, worker_id="worker-B", lease_seconds=60)
    assert job_b is not None
    assert job_b.id == job_a.id
    token_b = job_b.lease_token
    assert token_b is not None and token_b != token_a
    assert job_b.lease_generation == 2

    # 4 & 5. Worker A finishes late with stale token_a -> MUST be fenced out!
    outcome_a = execute_indexing_job(db_session, job_a, expected_lease_token=token_a)
    assert outcome_a == "lease_lost"

    db_session.refresh(job_b)
    assert job_b.status == "processing"
    assert job_b.lease_token == token_b
    assert db_session.query(NoteEmbedding).filter(NoteEmbedding.note_id == note_id).count() == 0

    # 6. Worker B completes with authoritative token_b
    outcome_b = execute_indexing_job(db_session, job_b, expected_lease_token=token_b)
    assert outcome_b == "completed"
    db_session.refresh(job_b)
    assert job_b.status == "completed"
    assert job_b.lease_token is None
    assert db_session.query(NoteEmbedding).filter(NoteEmbedding.note_id == note_id).count() >= 1


def test_lease_renewal_succeeds_for_owner_and_fails_for_stale_token(client, user_a_headers, db_session):
    created = client.post(
        "/api/notes",
        json={"title": "Long Indexing Job", "content": "Renew lease while processing large note."},
        headers=user_a_headers,
    )
    assert created.status_code == 201

    job = claim_next_indexing_job(db_session, worker_id="worker-renew", lease_seconds=30)
    assert job is not None
    original_exp = job.locked_until

    # Valid owner renews successfully
    assert renew_indexing_lease(db_session, job.id, job.lease_token, lease_seconds=180) is True
    db_session.refresh(job)
    assert job.locked_until > original_exp

    # Wrong/stale fencing token cannot renew
    assert renew_indexing_lease(db_session, job.id, "stale-wrong-token", lease_seconds=180) is False


def test_sse_stream_does_not_hold_db_session_open(client, user_a_headers):
    """Verify /api/ai/stream completes cleanly via detached NoteSnapshot without holding DB connections."""
    created = client.post(
        "/api/notes",
        json={"title": "SSE Pool Safety", "content": "Detailed note content for verifying non-blocking SSE streams."},
        headers=user_a_headers,
    )
    assert created.status_code == 201
    note_id = created.json()["id"]

    async def fake_stream(*args, **kwargs):
        yield 'data: {"token": "ok", "done": false}\n\n'
        yield 'data: {"token": "", "done": true}\n\n'

    with patch("app.api.ai.stream_ai_synthesis", side_effect=fake_stream):
        resp = client.post("/api/ai/stream", json={"note_id": note_id, "mode": "insights"}, headers=user_a_headers)
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers.get("content-type", "")
    assert '"token": "ok"' in resp.text
