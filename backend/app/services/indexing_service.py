import asyncio
import logging
import os
import socket
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.observability import extract_trace_link, get_tracer, inject_traceparent, metrics
from app.db.database import SessionLocal
from app.models.embedding import NoteEmbedding
from app.models.indexing_job import IndexingJob
from app.models.note import Note
from app.services.embedding_service import EmbeddingDimensionMismatchError, EmbeddingProviderError
from app.services.rag_service import LeaseLostError, StaleNoteVersionError, index_note_chunks

logger = logging.getLogger(__name__)


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def enqueue_indexing_job(
    db: Session,
    note_id: str,
    user_id: str,
    target_version: int,
    embedding_model: Optional[str] = None,
) -> IndexingJob:
    """
    Transactional-outbox enqueue: called inside the same transaction as the note write.
    Supersedes any older pending jobs for this note so stale versions do not run.
    """
    model = embedding_model or settings.EMBEDDING_MODEL
    now = datetime.now(timezone.utc)

    (
        db.query(IndexingJob)
        .filter(
            IndexingJob.note_id == note_id,
            IndexingJob.status == "pending",
            IndexingJob.target_version < target_version,
        )
        .update({"status": "superseded", "updated_at": now}, synchronize_session=False)
    )

    job = IndexingJob(
        note_id=note_id,
        user_id=user_id,
        target_version=target_version,
        embedding_model=model,
        status="pending",
        attempts=0,
        max_attempts=settings.INDEXING_MAX_ATTEMPTS,
        next_run_at=now,
        lease_generation=0,
        traceparent=inject_traceparent(),
    )
    db.add(job)
    metrics.inc("indexing.jobs_enqueued")
    return job


def recover_abandoned_jobs(db: Session, now: Optional[datetime] = None) -> int:
    """
    Reclaim jobs stuck in 'processing' whose worker lease (locked_until) has expired.
    Clears lease_token and increments lease_generation so any late-finishing worker holding
    the previous lease_token is fenced out and cannot commit stale work.
    """
    current = now or datetime.now(timezone.utc)
    stale_jobs = (
        db.query(IndexingJob)
        .filter(
            IndexingJob.status == "processing",
            IndexingJob.locked_until.isnot(None),
            IndexingJob.locked_until < current,
        )
        .with_for_update(skip_locked=True)
        .all()
    )
    if not stale_jobs:
        return 0

    recovered = 0
    for job in stale_jobs:
        job.locked_until = None
        job.worker_id = None
        job.lease_token = None
        job.updated_at = current
        if job.attempts >= job.max_attempts:
            job.status = "failed"
            job.completed_at = current
            job.last_error = "Worker lease expired after max attempts"
            metrics.inc("indexing.jobs_failed")
        else:
            backoff_s = settings.INDEXING_BASE_BACKOFF_SECONDS * (2 ** max(0, job.attempts - 1))
            job.status = "pending"
            job.next_run_at = current + timedelta(seconds=backoff_s)
            job.last_error = "Worker lease expired; recovered for retry"
            metrics.inc("indexing.jobs_recovered")
        recovered += 1

    db.commit()
    logger.warning(
        "Recovered abandoned indexing jobs",
        extra={"structured": {"recovered_count": recovered}},
    )
    return recovered


def claim_next_indexing_job(
    db: Session,
    worker_id: Optional[str] = None,
    lease_seconds: Optional[int] = None,
) -> Optional[IndexingJob]:
    """
    Reclaim expired leases, then claim one due pending job using PostgreSQL
    FOR UPDATE SKIP LOCKED and assign a unique fencing lease_token + monotonic lease_generation.
    """
    now = datetime.now(timezone.utc)
    recover_abandoned_jobs(db, now=now)

    lease_ttl = lease_seconds if lease_seconds is not None else settings.INDEXING_LEASE_SECONDS
    job = (
        db.query(IndexingJob)
        .filter(
            IndexingJob.status == "pending",
            IndexingJob.next_run_at <= now,
        )
        .order_by(IndexingJob.next_run_at.asc(), IndexingJob.created_at.asc())
        .with_for_update(skip_locked=True)
        .first()
    )
    if not job:
        return None

    job.status = "processing"
    job.attempts = (job.attempts or 0) + 1
    job.started_at = now
    job.locked_until = now + timedelta(seconds=lease_ttl)
    job.worker_id = worker_id or default_worker_id()
    job.lease_token = str(uuid.uuid4())
    job.lease_generation = (job.lease_generation or 0) + 1
    job.updated_at = now
    db.commit()
    db.refresh(job)
    return job


def renew_indexing_lease(
    db: Session,
    job_id: str,
    lease_token: str,
    lease_seconds: Optional[int] = None,
) -> bool:
    """
    Extend locked_until for a long-running job ONLY if the caller still owns the active
    lease_token. Returns False if the lease was lost/reclaimed by another worker.
    """
    now = datetime.now(timezone.utc)
    lease_ttl = lease_seconds if lease_seconds is not None else settings.INDEXING_LEASE_SECONDS
    stmt = (
        update(IndexingJob)
        .where(
            IndexingJob.id == job_id,
            IndexingJob.status == "processing",
            IndexingJob.lease_token == lease_token,
        )
        .values(
            locked_until=now + timedelta(seconds=lease_ttl),
            updated_at=now,
        )
    )
    res = db.execute(stmt)
    db.commit()
    return (res.rowcount or 0) == 1


def _verify_fenced_job_locked(db: Session, job_id: str, expected_lease_token: Optional[str]) -> IndexingJob:
    """Lock the IndexingJob row and verify the caller still owns the active fencing token."""
    live_job = db.query(IndexingJob).filter(IndexingJob.id == job_id).with_for_update().first()
    if live_job is None:
        raise LeaseLostError(f"Indexing job {job_id} no longer exists")
    if live_job.status != "processing":
        raise LeaseLostError(f"Indexing job {job_id} is no longer processing (status={live_job.status})")
    if expected_lease_token is not None and live_job.lease_token != expected_lease_token:
        raise LeaseLostError(
            f"Lease fenced out for job {job_id}: expected token {expected_lease_token}, "
            f"current owner holds generation {live_job.lease_generation}"
        )
    return live_job


def execute_indexing_job(
    db: Session,
    job: IndexingJob,
    expected_lease_token: Optional[str] = None,
) -> str:
    """Execute a claimed indexing job with strict lease fencing and OTel trace linking."""
    tracer = get_tracer("ryuu.outbox")
    link = extract_trace_link(getattr(job, "traceparent", None))
    links = [link] if link is not None else []
    with tracer.start_as_current_span(
        "ryuu.outbox.execute_job",
        links=links,
        attributes={
            "ryuu.note_id": job.note_id,
            "ryuu.job_id": job.id,
            "ryuu.target_version": job.target_version,
        },
    ):
        return _execute_indexing_job_impl(db, job, expected_lease_token)


def _execute_indexing_job_impl(
    db: Session,
    job: IndexingJob,
    expected_lease_token: Optional[str] = None,
) -> str:
    token = expected_lease_token if expected_lease_token is not None else job.lease_token
    now = datetime.now(timezone.utc)
    note = db.query(Note).filter(Note.id == job.note_id).first()

    if note is None:
        try:
            live_job = _verify_fenced_job_locked(db, job.id, token)
            live_job.status = "superseded"
            live_job.locked_until = None
            live_job.lease_token = None
            live_job.completed_at = now
            live_job.last_error = "Note deleted before indexing completed"
            db.commit()
            metrics.inc("indexing.jobs_superseded")
            return "superseded"
        except LeaseLostError:
            db.rollback()
            metrics.inc("indexing.lease_fenced")
            return "lease_lost"

    if note.version > job.target_version:
        try:
            live_job = _verify_fenced_job_locked(db, job.id, token)
            live_job.status = "superseded"
            live_job.locked_until = None
            live_job.lease_token = None
            live_job.completed_at = now
            live_job.last_error = f"Superseded by note version {note.version}"
            db.commit()
            metrics.inc("indexing.jobs_superseded")
            return "superseded"
        except LeaseLostError:
            db.rollback()
            metrics.inc("indexing.lease_fenced")
            return "lease_lost"

    if note.is_archived:
        try:
            live_job = _verify_fenced_job_locked(db, job.id, token)
            db.query(NoteEmbedding).filter(NoteEmbedding.note_id == note.id).delete()
            live_job.status = "completed"
            live_job.locked_until = None
            live_job.lease_token = None
            live_job.completed_at = now
            db.commit()
            metrics.inc("indexing.jobs_completed")
            return "completed"
        except LeaseLostError:
            db.rollback()
            metrics.inc("indexing.lease_fenced")
            return "lease_lost"

    try:
        # Atomic single-transaction write: index_note_chunks verifies lease_token + Note version
        # under FOR UPDATE, replaces vectors without committing, then we mark completed & commit once!
        index_note_chunks(
            note,
            db,
            expected_version=job.target_version,
            job_id=job.id,
            expected_lease_token=token,
            commit=False,
        )
        live_job = _verify_fenced_job_locked(db, job.id, token)
        live_job.status = "completed"
        live_job.locked_until = None
        live_job.lease_token = None
        live_job.completed_at = datetime.now(timezone.utc)
        live_job.last_error = None
        db.commit()
        metrics.inc("indexing.jobs_completed")
        return "completed"
    except LeaseLostError:
        db.rollback()
        metrics.inc("indexing.lease_fenced")
        logger.warning(
            "Fenced out expired worker before commit",
            extra={"structured": {"job_id": job.id, "note_id": job.note_id}},
        )
        return "lease_lost"
    except StaleNoteVersionError as exc:
        db.rollback()
        try:
            live_job = _verify_fenced_job_locked(db, job.id, token)
            live_job.status = "superseded"
            live_job.locked_until = None
            live_job.lease_token = None
            live_job.completed_at = datetime.now(timezone.utc)
            live_job.last_error = str(exc)[:500]
            db.commit()
        except LeaseLostError:
            db.rollback()
            metrics.inc("indexing.lease_fenced")
            return "lease_lost"
        metrics.inc("indexing.jobs_superseded")
        return "superseded"
    except (EmbeddingProviderError, EmbeddingDimensionMismatchError, Exception) as exc:
        db.rollback()
        try:
            fresh_job = _verify_fenced_job_locked(db, job.id, token)
        except LeaseLostError:
            db.rollback()
            metrics.inc("indexing.lease_fenced")
            return "lease_lost"

        error_msg = str(exc)[:500]
        fresh_job.last_error = error_msg
        fresh_job.locked_until = None
        fresh_job.lease_token = None
        if fresh_job.attempts >= fresh_job.max_attempts:
            fresh_job.status = "failed"
            fresh_job.completed_at = datetime.now(timezone.utc)
            metrics.inc("indexing.jobs_failed")
            logger.error(
                "Indexing job permanently failed",
                extra={
                    "structured": {"job_id": fresh_job.id, "note_id": fresh_job.note_id, "attempts": fresh_job.attempts}
                },
            )
            db.commit()
            return "failed"

        backoff_seconds = settings.INDEXING_BASE_BACKOFF_SECONDS * (2 ** max(0, fresh_job.attempts - 1))
        fresh_job.status = "pending"
        fresh_job.next_run_at = datetime.now(timezone.utc) + timedelta(seconds=backoff_seconds)
        metrics.inc("indexing.jobs_retried")
        logger.warning(
            "Indexing job failed; scheduled retry",
            extra={"structured": {"job_id": fresh_job.id, "note_id": fresh_job.note_id, "backoff_s": backoff_seconds}},
        )
        db.commit()
        return "retry_scheduled"


def process_pending_jobs_once(
    db: Session,
    max_jobs: int = 20,
    worker_id: Optional[str] = None,
) -> Dict[str, int]:
    """Drain up to max_jobs due pending indexing jobs synchronously (for workers & tests)."""
    summary = {
        "processed": 0,
        "completed": 0,
        "superseded": 0,
        "retry_scheduled": 0,
        "failed": 0,
        "lease_lost": 0,
    }
    for _ in range(max_jobs):
        job = claim_next_indexing_job(db, worker_id=worker_id)
        if job is None:
            break
        outcome = execute_indexing_job(db, job, expected_lease_token=job.lease_token)
        summary["processed"] += 1
        summary[outcome] = summary.get(outcome, 0) + 1
    return summary


def get_queue_depth(db: Session) -> Dict[str, Any]:
    rows = db.query(IndexingJob.status, func.count(IndexingJob.id)).group_by(IndexingJob.status).all()
    counts = {status_name: int(count) for status_name, count in rows}
    oldest_pending = db.query(func.min(IndexingJob.created_at)).filter(IndexingJob.status == "pending").scalar()
    oldest_age_seconds: Optional[float] = None
    if oldest_pending is not None:
        if oldest_pending.tzinfo is None:
            oldest_pending = oldest_pending.replace(tzinfo=timezone.utc)
        oldest_age_seconds = round(max(0.0, (datetime.now(timezone.utc) - oldest_pending).total_seconds()), 2)

    return {
        "pending": counts.get("pending", 0),
        "processing": counts.get("processing", 0),
        "completed": counts.get("completed", 0),
        "failed": counts.get("failed", 0),
        "superseded": counts.get("superseded", 0),
        "oldest_pending_age_seconds": oldest_age_seconds,
    }


def enqueue_reindex_for_user(db: Session, user_id: str) -> int:
    notes = db.query(Note).filter(Note.user_id == user_id, Note.is_archived == False).all()
    for note in notes:
        enqueue_indexing_job(db, note_id=note.id, user_id=user_id, target_version=note.version)
    db.commit()
    return len(notes)


async def run_indexing_worker_loop(stop_event: asyncio.Event) -> None:
    wid = default_worker_id()
    logger.info("Background indexing worker started", extra={"structured": {"worker_id": wid}})
    while not stop_event.is_set():
        try:

            def _tick() -> int:
                db = SessionLocal()
                try:
                    result = process_pending_jobs_once(db, max_jobs=10, worker_id=wid)
                    return result["processed"]
                finally:
                    db.close()

            processed = await asyncio.to_thread(_tick)
            sleep_for = 0.2 if processed > 0 else settings.INDEXING_POLL_INTERVAL_SECONDS
        except Exception:
            logger.exception("Indexing worker tick failed")
            sleep_for = settings.INDEXING_POLL_INTERVAL_SECONDS

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=sleep_for)
        except asyncio.TimeoutError:
            continue
    logger.info("Background indexing worker stopped cleanly", extra={"structured": {"worker_id": wid}})
