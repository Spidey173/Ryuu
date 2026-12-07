import hmac
import random
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import get_current_user
from app.core.rate_limit import client_identifier, rate_limiter
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    get_password_hash,
    hash_refresh_token,
    verify_password,
)
from app.db.database import get_db
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.schemas.user import RefreshTokenRequest, TokenResponse, UserCreate, UserLogin, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])

AVATAR_COLORS = [
    "#6366f1",
    "#8b5cf6",
    "#ec4899",
    "#f59e0b",
    "#10b981",
    "#3b82f6",
    "#ef4444",
    "#14b8a6",
]


def _set_auth_cookies(response: Response, raw_refresh_token: str) -> str:
    """
    Set HttpOnly, SameSite=Strict refresh token cookie and a double-submit CSRF cookie.
    Refresh tokens are scoped to Path=/api/auth so they are never sent on non-auth routes.
    """
    csrf_token = secrets.token_urlsafe(32)
    max_age = settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60
    secure = settings.cookie_secure

    response.set_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        value=raw_refresh_token,
        max_age=max_age,
        httponly=True,
        secure=secure,
        samesite="strict",
        path="/api/auth",
    )
    response.set_cookie(
        key=settings.CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=max_age,
        httponly=False,
        secure=secure,
        samesite="strict",
        path="/",
    )
    return csrf_token


def _clear_auth_cookies(response: Response) -> None:
    secure = settings.cookie_secure
    response.delete_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        path="/api/auth",
        httponly=True,
        secure=secure,
        samesite="strict",
    )
    response.delete_cookie(
        key=settings.CSRF_COOKIE_NAME,
        path="/",
        httponly=False,
        secure=secure,
        samesite="strict",
    )


def _verify_csrf(request: Request) -> None:
    """Validate double-submit CSRF cookie against X-CSRF-Token header."""
    csrf_cookie = request.cookies.get(settings.CSRF_COOKIE_NAME)
    csrf_header = request.headers.get(settings.CSRF_HEADER_NAME)
    if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF validation failed",
        )


def _issue_token_pair(db: Session, response: Response, user: User, family_id: str | None = None) -> TokenResponse:
    access_token = create_access_token({"sub": user.id})
    raw_refresh = generate_refresh_token()
    now = datetime.now(timezone.utc)
    rt = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(raw_refresh),
        family_id=family_id or str(uuid.uuid4()),
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    )
    db.add(rt)
    db.commit()

    _set_auth_cookies(response, raw_refresh)
    return TokenResponse(
        access_token=access_token,
        refresh_token=None,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserOut.model_validate(user),
    )


@router.post("/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: UserCreate, request: Request, response: Response, db: Session = Depends(get_db)) -> TokenResponse:
    rate_limiter.check(
        client_identifier(request, "auth:signup"),
        settings.AUTH_RATE_LIMIT_PER_MINUTE,
        category="auth",
    )
    normalized_email = str(payload.email).strip().lower()

    if db.query(User).filter(User.email == normalized_email).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered")
    if db.query(User).filter(User.username == payload.username).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username already taken")

    user = User(
        email=normalized_email,
        username=payload.username,
        full_name=payload.full_name,
        hashed_password=get_password_hash(payload.password),
        avatar_color=random.choice(AVATAR_COLORS),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    return _issue_token_pair(db, response, user)


@router.post("/login", response_model=TokenResponse)
def login(payload: UserLogin, request: Request, response: Response, db: Session = Depends(get_db)) -> TokenResponse:
    rate_limiter.check(
        client_identifier(request, "auth:login"),
        settings.AUTH_RATE_LIMIT_PER_MINUTE,
        category="auth",
    )
    normalized_email = str(payload.email).strip().lower()

    user = db.query(User).filter(User.email == normalized_email).first()
    if not user or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is deactivated")

    return _issue_token_pair(db, response, user)


@router.post("/refresh", response_model=TokenResponse)
def refresh_tokens(
    request: Request,
    response: Response,
    payload: Optional[RefreshTokenRequest] = None,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """
    Rotate an HttpOnly refresh token cookie and detect token replay/reuse across the token family.
    Enforces double-submit CSRF protection via X-CSRF-Token header matching ryuu_csrf_token cookie.
    """
    rate_limiter.check(
        client_identifier(request, "auth:refresh"),
        settings.AUTH_RATE_LIMIT_PER_MINUTE,
        category="auth",
    )
    _verify_csrf(request)

    raw_refresh = request.cookies.get(settings.REFRESH_COOKIE_NAME) or (payload.refresh_token if payload else None)
    if not raw_refresh:
        _clear_auth_cookies(response)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing refresh token")

    now = datetime.now(timezone.utc)
    token_hash = hash_refresh_token(raw_refresh)

    stored = db.query(RefreshToken).filter(RefreshToken.token_hash == token_hash).with_for_update().first()
    if not stored:
        _clear_auth_cookies(response)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")

    # Reuse detection: if an already-revoked token is presented again, revoke the entire family
    if stored.revoked_at is not None:
        (
            db.query(RefreshToken)
            .filter(RefreshToken.family_id == stored.family_id, RefreshToken.revoked_at.is_(None))
            .update({"revoked_at": now}, synchronize_session=False)
        )
        db.commit()
        _clear_auth_cookies(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token reuse detected; session family revoked",
        )

    expires_at = stored.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        stored.revoked_at = now
        db.commit()
        _clear_auth_cookies(response)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token expired")

    user = db.query(User).filter(User.id == stored.user_id, User.is_active == True).first()
    if not user:
        _clear_auth_cookies(response)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")

    # Rotate: issue replacement token in same family and revoke old token
    raw_next = generate_refresh_token()
    next_rt = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(raw_next),
        family_id=stored.family_id,
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    )
    db.add(next_rt)
    db.flush()

    stored.revoked_at = now
    stored.replaced_by_id = next_rt.id
    db.commit()

    _set_auth_cookies(response, raw_next)
    access_token = create_access_token({"sub": user.id})
    return TokenResponse(
        access_token=access_token,
        refresh_token=None,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserOut.model_validate(user),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    payload: Optional[RefreshTokenRequest] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    """Revoke the caller's refresh token family and clear auth cookies."""
    raw_refresh = request.cookies.get(settings.REFRESH_COOKIE_NAME) or (payload.refresh_token if payload else None)
    if request.cookies.get(settings.REFRESH_COOKIE_NAME):
        _verify_csrf(request)

    now = datetime.now(timezone.utc)
    if raw_refresh:
        token_hash = hash_refresh_token(raw_refresh)
        stored = (
            db.query(RefreshToken)
            .filter(RefreshToken.token_hash == token_hash, RefreshToken.user_id == current_user.id)
            .first()
        )
        if stored:
            (
                db.query(RefreshToken)
                .filter(RefreshToken.family_id == stored.family_id, RefreshToken.revoked_at.is_(None))
                .update({"revoked_at": now}, synchronize_session=False)
            )
            db.commit()

    _clear_auth_cookies(response)


@router.get("/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)) -> User:
    return current_user
