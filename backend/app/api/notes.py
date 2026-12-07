import logging
import secrets
from datetime import datetime, timezone
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import desc, or_, update
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.core.deps import get_current_user
from app.core.rate_limit import rate_limiter
from app.db.database import get_db
from app.models.indexing_job import IndexingJob
from app.models.note import Note
from app.models.tag import Tag
from app.models.user import User
from app.schemas.ai import IndexingJobOut
from app.schemas.note import NoteCreate, NoteListOut, NoteOut, NoteUpdate
from app.services.embedding_service import EmbeddingProviderError
from app.services.indexing_service import enqueue_indexing_job
from app.services.rag_service import hybrid_search

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/notes", tags=["notes"])


def _get_note_or_404(note_id: str, user_id: str, db: Session) -> Note:
    note = (
        db.query(Note)
        .options(joinedload(Note.tags), joinedload(Note.ai_generation))
        .filter(Note.id == note_id, Note.user_id == user_id)
        .first()
    )
    if not note:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found")
    return note


@router.get("", response_model=List[NoteListOut])
def list_notes(
    request: Request,
    response: Response,
    search: Optional[str] = Query(None),
    tag_id: Optional[str] = Query(None),
    archived: bool = Query(False),
    sort: str = Query("updated_at"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[Note]:
    rate_limiter.check_ip_and_user(
        request,
        scope="notes:list",
        ip_limit=settings.READ_RATE_LIMIT_PER_MINUTE,
        user_id=current_user.id,
        user_limit=settings.READ_RATE_LIMIT_PER_MINUTE,
        category="read",
    )
    query = (
        db.query(Note)
        .options(joinedload(Note.tags), joinedload(Note.ai_generation))
        .filter(Note.user_id == current_user.id, Note.is_archived == archived)
    )
    if search:
        matching_ids: List[str] = []
        try:
            hybrid_matches = hybrid_search(query=search, user_id=current_user.id, db=db, top_k=40)
            matching_ids = [m["note_id"] for m in hybrid_matches]
        except EmbeddingProviderError:
            logger.warning("Embedding provider unavailable during note search; falling back to SQL ILIKE")
        term = f"%{search}%"
        if matching_ids:
            query = query.filter(or_(Note.id.in_(matching_ids), Note.title.ilike(term), Note.content.ilike(term)))
        else:
            query = query.filter(or_(Note.title.ilike(term), Note.content.ilike(term)))
    if tag_id:
        query = query.filter(Note.tags.any(Tag.id == tag_id))

    total = query.count()
    response.headers["X-Total-Count"] = str(total)

    if sort == "created_at":
        query = query.order_by(desc(Note.is_pinned), desc(Note.created_at))
    elif sort == "title":
        query = query.order_by(desc(Note.is_pinned), Note.title.asc())
    else:
        query = query.order_by(desc(Note.is_pinned), desc(Note.updated_at))

    return query.offset(offset).limit(limit).all()


@router.post("", response_model=NoteOut, status_code=status.HTTP_201_CREATED)
def create_note(
    payload: NoteCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Note:
    note = Note(
        title=payload.title,
        content=payload.content,
        version=1,
        is_pinned=payload.is_pinned,
        user_id=current_user.id,
    )
    if payload.tag_ids:
        tags = db.query(Tag).filter(Tag.id.in_(payload.tag_ids), Tag.user_id == current_user.id).all()
        note.tags = tags
    db.add(note)
    db.flush()

    # Transactional outbox: enqueue durable indexing job atomically with note creation
    enqueue_indexing_job(db, note_id=note.id, user_id=current_user.id, target_version=note.version)
    db.commit()

    return _get_note_or_404(note.id, current_user.id, db)


@router.get("/{note_id}", response_model=NoteOut)
def get_note(
    note_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Note:
    return _get_note_or_404(note_id, current_user.id, db)


@router.get("/{note_id}/indexing-status", response_model=Optional[IndexingJobOut])
def get_note_indexing_status(
    note_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Optional[IndexingJob]:
    """Return the latest durable indexing job status for a user-owned note."""
    _get_note_or_404(note_id, current_user.id, db)
    job = (
        db.query(IndexingJob)
        .filter(IndexingJob.note_id == note_id, IndexingJob.user_id == current_user.id)
        .order_by(desc(IndexingJob.created_at))
        .first()
    )
    return job


@router.patch("/{note_id}", response_model=NoteOut)
def update_note(
    note_id: str,
    payload: NoteUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Note:
    """
    Update a note using truly atomic database-level Optimistic Concurrency Control (OCC).

    Executes:
        UPDATE notes SET ..., version = version + 1, updated_at = now()
        WHERE id = :note_id AND user_id = :user_id [AND version = :expected_version]

    If rowcount == 0 when version was supplied, returns HTTP 409 Conflict with the authoritative
    server note (or 404 if the note does not exist / belongs to another user).
    """
    existing = _get_note_or_404(note_id, current_user.id, db)
    now = datetime.now(timezone.utc)

    update_values: dict[str, Any] = {
        "version": Note.version + 1,
        "updated_at": now,
    }
    needs_reindex = False

    if payload.title is not None:
        update_values["title"] = payload.title
        needs_reindex = True
    if payload.content is not None:
        update_values["content"] = payload.content
        needs_reindex = True
    if payload.is_pinned is not None:
        update_values["is_pinned"] = payload.is_pinned
    if payload.is_archived is not None:
        update_values["is_archived"] = payload.is_archived
        needs_reindex = True
    if payload.is_public is not None:
        update_values["is_public"] = payload.is_public
        if payload.is_public and not existing.share_token:
            update_values["share_token"] = secrets.token_urlsafe(16)

    stmt = update(Note).where(Note.id == note_id, Note.user_id == current_user.id)
    if payload.version is not None:
        stmt = stmt.where(Note.version == payload.version)
    stmt = stmt.values(**update_values).returning(Note.version)

    result = db.execute(stmt)
    new_version = result.scalar_one_or_none()

    if new_version is None:
        db.rollback()
        server_note = _get_note_or_404(note_id, current_user.id, db)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": "CONFLICT",
                "message": (
                    f"Conflict detected: note version mismatch "
                    f"(server v{server_note.version} vs client v{payload.version})"
                ),
                "server_note": NoteOut.model_validate(server_note).model_dump(mode="json"),
                "client_version": payload.version,
            },
        )

    # Refresh ORM instance and update tags in the same transaction
    db.expire(existing)
    if payload.tag_ids is not None:
        note_obj = _get_note_or_404(note_id, current_user.id, db)
        tags = db.query(Tag).filter(Tag.id.in_(payload.tag_ids), Tag.user_id == current_user.id).all()
        note_obj.tags = tags

    if needs_reindex:
        enqueue_indexing_job(db, note_id=note_id, user_id=current_user.id, target_version=int(new_version))

    db.commit()
    return _get_note_or_404(note_id, current_user.id, db)


@router.delete("/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_note(
    note_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    note = _get_note_or_404(note_id, current_user.id, db)
    db.delete(note)
    db.commit()


@router.post("/{note_id}/share", response_model=NoteOut)
def toggle_share(
    note_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Note:
    note = _get_note_or_404(note_id, current_user.id, db)
    note.is_public = not note.is_public
    if note.is_public and not note.share_token:
        note.share_token = secrets.token_urlsafe(16)
    db.commit()
    return _get_note_or_404(note_id, current_user.id, db)


@router.get("/public/{share_token}", response_model=NoteOut)
def get_public_note(share_token: str, db: Session = Depends(get_db)) -> Note:
    note = (
        db.query(Note)
        .options(joinedload(Note.tags), joinedload(Note.ai_generation))
        .filter(Note.share_token == share_token, Note.is_public == True)
        .first()
    )
    if not note:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found or not public")
    return note
