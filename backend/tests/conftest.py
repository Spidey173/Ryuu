import os
import sys

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

# Configure deterministic test environment before importing app
os.environ.setdefault("ENV", "test")
os.environ.setdefault("EMBEDDING_PROVIDER", "test_deterministic")
os.environ.setdefault("INDEXING_WORKER_ENABLED", "false")
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BACKEND_DIR)

from app.core.config import settings  # noqa: E402
from app.core.observability import metrics  # noqa: E402
from app.core.rate_limit import rate_limiter  # noqa: E402
from app.db.database import get_db, normalize_postgres_url  # noqa: E402
from app.main import app  # noqa: E402
from app.services.embedding_service import reset_embedding_provider  # noqa: E402
from app.services.indexing_service import process_pending_jobs_once  # noqa: E402

RAW_TEST_DB_URL = (
    os.environ.get("TEST_DATABASE_URL")
    or os.environ.get("DATABASE_URL")
    or "postgresql+psycopg://ryuu:ryuu@localhost:5432/ryuu"
)
TEST_DATABASE_URL = normalize_postgres_url(RAW_TEST_DB_URL)

engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)


@pytest.fixture(scope="session", autouse=True)
def apply_migrations():
    """Verify Alembic migrations apply cleanly from an empty schema once per test session."""
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))

    alembic_cfg = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
    alembic_cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "alembic"))
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL
    os.environ["DIRECT_URL"] = TEST_DATABASE_URL
    command.upgrade(alembic_cfg, "head")
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def reset_test_singletons():
    rate_limiter.reset()
    metrics.reset()
    settings.RATE_LIMIT_ENABLED = False
    settings.EMBEDDING_PROVIDER = os.environ.get("EMBEDDING_PROVIDER", "test_deterministic")
    reset_embedding_provider()
    yield


@pytest.fixture
def db_session():
    """Provide a transactional DB session rolled back after each test via SAVEPOINT."""
    connection = engine.connect()
    transaction = connection.begin()
    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=connection,
        join_transaction_mode="create_savepoint",
    )
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def run_indexing_worker(db_session):
    """Helper fixture to drain durable outbox indexing jobs inside a test."""

    def _run(max_jobs: int = 20):
        return process_pending_jobs_once(db_session, max_jobs=max_jobs)

    return _run


@pytest.fixture
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def user_a_headers(client):
    signup_data = {
        "email": "user_a@ryuu.app",
        "username": "usera",
        "password": "Password123!",
        "full_name": "User Alpha",
    }
    resp = client.post("/api/auth/signup", json=signup_data)
    assert resp.status_code == 201
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def user_b_headers(client):
    signup_data = {
        "email": "user_b@ryuu.app",
        "username": "userb",
        "password": "Password123!",
        "full_name": "User Beta",
    }
    resp = client.post("/api/auth/signup", json=signup_data)
    assert resp.status_code == 201
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
