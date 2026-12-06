import asyncio

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.security import AuthenticatedUser, decode_access_token
from app.db.database import SessionLocal, get_db
from app.models.user import User

bearer_scheme = HTTPBearer()


def _resolve_user_in_session(
    credentials: HTTPAuthorizationCredentials,
    db: Session,
) -> User:
    """Single source of truth for JWT verification and active-user authorization."""
    token = credentials.credentials
    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
        )

    user = db.query(User).filter(User.id == user_id, User.is_active == True).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )
    return user


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Standard request-scoped authentication dependency for synchronous endpoints."""
    return _resolve_user_in_session(credentials, db)


async def get_current_user_detached(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> AuthenticatedUser:
    """
    Short-lived authentication dependency for async / SSE streaming endpoints.

    FastAPI==0.111.0 keeps generator dependencies (`Depends(get_db)`) alive until after a
    `StreamingResponse` completes. This dependency avoids `Depends(get_db)` by:
    1. Reusing `_resolve_user_in_session` (identical JWT + active-user checks).
    2. Opening a short-lived `SessionLocal()` off the event loop (`asyncio.to_thread`).
    3. Returning an immutable `AuthenticatedUser` and closing the DB session immediately
       BEFORE the endpoint handler or SSE stream begins.
    """
    override = request.app.dependency_overrides.get(get_db)
    if override is not None:
        gen = override()
        db = next(gen)
        try:
            user = _resolve_user_in_session(credentials, db)
            return AuthenticatedUser(
                id=user.id,
                email=user.email,
                username=user.username,
                is_active=bool(user.is_active),
            )
        finally:
            try:
                next(gen)
            except StopIteration:
                pass

    def _authenticate() -> AuthenticatedUser:
        db = SessionLocal()
        try:
            user = _resolve_user_in_session(credentials, db)
            return AuthenticatedUser(
                id=user.id,
                email=user.email,
                username=user.username,
                is_active=bool(user.is_active),
            )
        finally:
            db.close()

    return await asyncio.to_thread(_authenticate)
