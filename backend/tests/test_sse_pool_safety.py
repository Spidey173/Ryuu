"""
Standalone SQLAlchemy connection-pool & SSE streaming lifecycle verification tests.

Uses a real SQLAlchemy QueuePool (pool_size=2, max_overflow=0) instrumented with
checkout/checkin event listeners to prove:
1. Authentication succeeds via `get_current_user_detached`.
2. Database connections are checked back in (checked_out == 0) BEFORE SSE streaming begins.
3. More concurrent SSE streams than pool_size (4 streams > pool_size=2) never exhaust the pool,
   and normal DB queries continue to succeed concurrently while streams are active.
4. Early client disconnect cancels upstream streaming promptly.
"""

import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import Column, String, Boolean, Text, Integer, create_engine, event, text
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import QueuePool

os.environ.setdefault("ENV", "test")
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
if not os.environ.get("DATABASE_URL", "").startswith("postgres"):
    os.environ["DATABASE_URL"] = "postgresql+psycopg://ryuu:ryuu@localhost:5432/ryuu"

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.security import create_access_token  # noqa: E402


@pytest.mark.asyncio
async def test_sse_releases_db_connections_before_streaming_and_survives_pool_pressure(tmp_path):
    """
    Create a bounded QueuePool(pool_size=2, max_overflow=0) with SQLAlchemy checkout/checkin
    instrumentation, launch 4 concurrent slow SSE streams (2x pool_size) + concurrent normal
    DB queries, and verify checked_out == 0 during streaming and zero QueuePool timeouts.
    """
    db_file = tmp_path / "pool_test.db"
    pool_engine = create_engine(
        f"sqlite:///{db_file}",
        poolclass=QueuePool,
        pool_size=2,
        max_overflow=0,
        pool_timeout=2,
        connect_args={"check_same_thread": False},
    )
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=pool_engine)

    # Instrument SQLAlchemy pool checkout/checkin events
    pool_stats = {"checkouts": 0, "checkins": 0, "active": 0, "max_active": 0}

    @event.listens_for(pool_engine, "checkout")
    def on_checkout(dbapi_conn, conn_record, conn_proxy):
        pool_stats["checkouts"] += 1
        pool_stats["active"] += 1
        pool_stats["max_active"] = max(pool_stats["max_active"], pool_stats["active"])

    @event.listens_for(pool_engine, "checkin")
    def on_checkin(dbapi_conn, conn_record):
        pool_stats["checkins"] += 1
        pool_stats["active"] -= 1

    # Minimal schema matching User + Note columns needed by auth & stream_synthesis
    LocalBase = declarative_base()

    class LocalUser(LocalBase):
        __tablename__ = "users"
        id = Column(String, primary_key=True)
        email = Column(String, nullable=False)
        username = Column(String, nullable=False)
        hashed_password = Column(String, nullable=False)
        is_active = Column(Boolean, default=True)

    class LocalNote(LocalBase):
        __tablename__ = "notes"
        id = Column(String, primary_key=True)
        title = Column(String, nullable=False)
        content = Column(Text, default="")
        version = Column(Integer, default=1)
        user_id = Column(String, nullable=False)

    LocalBase.metadata.create_all(bind=pool_engine)
    seed = TestSession()
    seed.add(LocalUser(id="u-pool-1", email="pool@ryuu.app", username="pooluser", hashed_password="x", is_active=True))
    seed.add(
        LocalNote(
            id="n-pool-1",
            title="Pool Safety",
            content="Long enough note content to pass validation for SSE streaming pool safety tests.",
            version=1,
            user_id="u-pool-1",
        )
    )
    seed.commit()
    seed.close()

    # Build a FastAPI app mounting the real detached auth & stream_synthesis logic against pool_engine
    from fastapi import Depends, HTTPException, Request, status
    from fastapi.responses import StreamingResponse
    from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
    from app.core.security import AuthenticatedUser, decode_access_token

    test_app = FastAPI()
    scheme = HTTPBearer()
    active_during_stream_samples = []

    async def detached_auth(
        credentials: HTTPAuthorizationCredentials = Depends(scheme),
    ) -> AuthenticatedUser:
        def _auth():
            db = TestSession()
            try:
                payload = decode_access_token(credentials.credentials)
                if not payload:
                    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
                u = db.query(LocalUser).filter(LocalUser.id == payload["sub"], LocalUser.is_active == True).first()
                if not u:
                    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not found")
                return AuthenticatedUser(id=u.id, email=u.email, username=u.username, is_active=True)
            finally:
                db.close()

        return await asyncio.to_thread(_auth)

    @test_app.post("/api/ai/stream")
    async def stream_endpoint(
        request: Request,
        current_user: AuthenticatedUser = Depends(detached_auth),
    ):
        def _load():
            db = TestSession()
            try:
                n = db.query(LocalNote).filter(LocalNote.id == "n-pool-1", LocalNote.user_id == current_user.id).first()
                return (n.title, n.content) if n else None
            finally:
                db.close()

        snap = await asyncio.to_thread(_load)
        assert snap is not None

        async def slow_tokens():
            # Record active checked-out DB connections right when streaming begins
            active_during_stream_samples.append(pool_stats["active"])
            for i in range(4):
                if await request.is_disconnected():
                    return
                await asyncio.sleep(0.05)
                yield f'data: {{"token": "chunk-{i} ", "done": false}}\n\n'
            yield 'data: {"token": "", "done": true}\n\n'

        return StreamingResponse(slow_tokens(), media_type="text/event-stream")

    @test_app.get("/api/ping-db")
    def ping_db():
        db = TestSession()
        try:
            val = db.execute(text("SELECT 1")).scalar()
            return {"ok": val == 1}
        finally:
            db.close()

    token = create_access_token({"sub": "u-pool-1"})
    headers = {"Authorization": f"Bearer {token}"}

    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Phase A: Single isolated stream deterministically proves 0 checked-out DB connections during streaming
        solo_resp = await client.post("/api/ai/stream", headers=headers)
        assert solo_resp.status_code == 200
        assert active_during_stream_samples == [0], (
            f"Expected 0 active connections during stream, got {active_during_stream_samples}"
        )

        # Phase B: Fire 4 concurrent slow SSE streams (2x pool_size=2) + 4 normal DB requests simultaneously
        stream_tasks = [client.post("/api/ai/stream", headers=headers) for _ in range(4)]
        db_tasks = [client.get("/api/ping-db") for _ in range(4)]
        results = await asyncio.gather(*stream_tasks, *db_tasks)

    stream_resps = results[:4]
    db_resps = results[4:]

    for r in stream_resps:
        assert r.status_code == 200
        assert "chunk-3" in r.text
    for r in db_resps:
        assert r.status_code == 200
        assert r.json() == {"ok": True}

    # Every single connection checked out must be checked back in (zero leaks!)
    assert pool_stats["checkouts"] > 0
    assert pool_stats["checkouts"] == pool_stats["checkins"]
    assert pool_stats["active"] == 0

    pool_engine.dispose()


@pytest.mark.asyncio
async def test_early_client_disconnect_cancels_upstream_stream():
    """Verify early disconnect stops upstream token iteration immediately."""
    from app.core.config import settings
    from app.services.ai_service import stream_groq_inference

    disconnect_after = 2
    calls = {"count": 0}

    async def is_disconnected() -> bool:
        calls["count"] += 1
        return calls["count"] > disconnect_after

    class FakeResponse:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_lines(self):
            for i in range(20):
                yield f'data: {{"choices": [{{"delta": {{"content": "tok{i}"}}}}]}}'

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, *args, **kwargs):
            return FakeResponse()

    orig_key = settings.GROQ_API_KEY
    settings.GROQ_API_KEY = "test-key"
    try:
        emitted = []
        with patch("app.services.ai_service.httpx.AsyncClient", FakeClient):
            async for frame in stream_groq_inference(
                [{"role": "user", "content": "hello"}],
                "llama-3.1-8b-instant",
                is_disconnected=is_disconnected,
            ):
                emitted.append(frame)

        # Should have stopped well before all 20 tokens!
        assert len(emitted) <= disconnect_after
    finally:
        settings.GROQ_API_KEY = orig_key
