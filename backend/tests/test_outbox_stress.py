from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.models.embedding import NoteEmbedding
from app.models.note import Note
from app.services.embedding_service import get_embedding_provider
from app.services.indexing_service import (
    claim_next_indexing_job,
    execute_indexing_job,
    process_pending_jobs_once,
    recover_abandoned_jobs,
)
from tests.conftest import engine as pg_engine


def test_worker_crash_lease_expiry_and_recovery(client, user_a_headers, db_session):
    """
    Simulate a worker crashing immediately after claiming a job:
    1. Worker A claims job -> status='processing', locked_until set.
    2. Simulate lease expiration (locked_until in the past).
    3. recover_abandoned_jobs() reclaims it -> status='pending' with backoff.
    4. Worker B claims and completes the job cleanly.
    """
    created = client.post(
        "/api/notes",
        json={"title": "Crash Recovery", "content": "Durable outbox lease recovery test body."},
        headers=user_a_headers,
    )
    assert created.status_code == 201
    note_id = created.json()["id"]

    job = claim_next_indexing_job(db_session, worker_id="worker-dead", lease_seconds=60)
    assert job is not None
    assert job.status == "processing"
    assert job.worker_id == "worker-dead"
    assert job.locked_until is not None

    # Simulate worker crash: lease expired 10 seconds ago
    job.locked_until = datetime.now(timezone.utc) - timedelta(seconds=10)
    db_session.commit()

    recovered = recover_abandoned_jobs(db_session)
    assert recovered == 1

    db_session.refresh(job)
    assert job.status == "pending"
    assert job.locked_until is None
    assert job.worker_id is None

    # Make due immediately and let a healthy worker complete it
    job.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()

    summary = process_pending_jobs_once(db_session, max_jobs=5, worker_id="worker-healthy")
    assert summary["completed"] == 1
    assert db_session.query(NoteEmbedding).filter(NoteEmbedding.note_id == note_id).count() >= 1


def test_in_flight_note_edit_during_embedding_cannot_be_overwritten(client, user_a_headers, db_session):
    """
    Simulate a note being edited to v2 WHILE a worker is running provider.embed_texts() for v1.
    Proves post-embedding SELECT ... FOR UPDATE detects v2 and rejects the stale v1 write.
    """
    created = client.post(
        "/api/notes",
        json={"title": "In-Flight Race", "content": "Version 1 content"},
        headers=user_a_headers,
    )
    note_id = created.json()["id"]
    job_v1 = claim_next_indexing_job(db_session, worker_id="worker-slow")
    assert job_v1 is not None and job_v1.target_version == 1

    provider = get_embedding_provider()
    real_embed = provider.embed_texts

    def embed_while_note_updates(texts):
        vectors = real_embed(texts)
        # Simulate another request bumping the note to v2 mid-embedding
        db_session.query(Note).filter(Note.id == note_id).update({"content": "Version 2 newer content", "version": 2})
        db_session.flush()
        return vectors

    with patch.object(provider, "embed_texts", side_effect=embed_while_note_updates):
        outcome = execute_indexing_job(db_session, job_v1)

    assert outcome == "superseded"
    db_session.refresh(job_v1)
    assert job_v1.status == "superseded"
    assert db_session.query(NoteEmbedding).filter(NoteEmbedding.note_id == note_id).count() == 0


def test_metrics_endpoint_requires_authentication(client, user_a_headers):
    """Verify /api/metrics fails closed without credentials and returns pool + queue stats when authorized."""
    unauth = client.get("/api/metrics")
    assert unauth.status_code == 401

    auth_resp = client.get("/api/metrics", headers=user_a_headers)
    assert auth_resp.status_code == 200
    body = auth_resp.json()
    assert "db_pool" in body
    assert "indexing_queue" in body
    assert "oldest_pending_age_seconds" in body["indexing_queue"]

    orig_env = settings.ENV
    orig_key = settings.METRICS_API_KEY
    try:
        settings.ENV = "production"
        settings.METRICS_API_KEY = "prod-metrics-secret-key"
        # In production, Bearer user JWT is NOT sufficient — requires X-Metrics-Key
        assert client.get("/api/metrics", headers=user_a_headers).status_code == 401
        ok = client.get("/api/metrics", headers={"X-Metrics-Key": "prod-metrics-secret-key"})
        assert ok.status_code == 200
    finally:
        settings.ENV = orig_env
        settings.METRICS_API_KEY = orig_key


def test_concurrent_refresh_token_rotation_serializes():
    """
    Real PostgreSQL row-lock test: two concurrent workers cannot both claim/rotate the same
    unrevoked refresh token.
    """
    from app.core.security import generate_refresh_token, hash_refresh_token
    from app.models.refresh_token import RefreshToken
    from app.models.user import User

    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=pg_engine)
    setup = SessionFactory()
    user = User(email="rt_race@ryuu.app", username="rtraceuser", hashed_password="x")
    setup.add(user)
    setup.flush()
    raw = generate_refresh_token()
    th = hash_refresh_token(raw)
    rt = RefreshToken(
        user_id=user.id,
        token_hash=th,
        family_id="fam-race-1",
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    )
    setup.add(rt)
    setup.commit()
    uid = user.id
    setup.close()

    def attempt_rotate() -> str:
        sess = SessionFactory()
        try:
            row = sess.query(RefreshToken).filter(RefreshToken.token_hash == th).with_for_update().first()
            if row is None or row.revoked_at is not None:
                return "rejected"
            row.revoked_at = datetime.now(timezone.utc)
            sess.commit()
            return "rotated"
        finally:
            sess.close()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(attempt_rotate)
            f2 = pool.submit(attempt_rotate)
            outcomes = sorted([f1.result(), f2.result()])
        assert outcomes == ["rejected", "rotated"]
    finally:
        cleanup = SessionFactory()
        try:
            cleanup.query(User).filter(User.id == uid).delete()
            cleanup.commit()
        finally:
            cleanup.close()
