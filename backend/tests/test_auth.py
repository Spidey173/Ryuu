from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import jwt

from app.core.config import settings
from app.core.rate_limit import rate_limiter
from app.core.security import get_password_hash, verify_password


def _assert_auth_cookies(resp) -> tuple[str, str]:
    """Assert HttpOnly + SameSite=Strict refresh cookie and CSRF cookie are set."""
    set_cookies = resp.headers.get_list("set-cookie")
    refresh_header = next((c for c in set_cookies if f"{settings.REFRESH_COOKIE_NAME}=" in c), "")
    csrf_header = next((c for c in set_cookies if f"{settings.CSRF_COOKIE_NAME}=" in c), "")
    assert refresh_header, "Expected HttpOnly refresh token cookie"
    assert "httponly" in refresh_header.lower()
    assert "samesite=strict" in refresh_header.lower()
    assert csrf_header, "Expected CSRF double-submit cookie"
    assert "samesite=strict" in csrf_header.lower()

    rt = resp.cookies.get(settings.REFRESH_COOKIE_NAME)
    csrf = resp.cookies.get(settings.CSRF_COOKIE_NAME)
    assert rt and csrf
    return rt, csrf


def test_signup_success(client):
    payload = {
        "email": "BrandNew@ryuu.app",
        "username": "newuser",
        "password": "Password123!",
        "full_name": "New User",
    }
    resp = client.post("/api/auth/signup", json=payload)
    assert resp.status_code == 201
    data = resp.json()
    assert "access_token" in data
    assert data.get("refresh_token") is None
    assert data["token_type"] == "bearer"
    assert data["user"]["email"] == "brandnew@ryuu.app"
    assert data["user"]["username"] == "newuser"
    _assert_auth_cookies(resp)


def test_signup_duplicate_email_case_insensitive(client):
    payload = {
        "email": "dupe@ryuu.app",
        "username": "user1",
        "password": "Password123!",
    }
    resp1 = client.post("/api/auth/signup", json=payload)
    assert resp1.status_code == 201

    payload2 = {
        "email": "DUPE@ryuu.app",
        "username": "user2",
        "password": "Password123!",
    }
    resp2 = client.post("/api/auth/signup", json=payload2)
    assert resp2.status_code == 400
    assert "Email already registered" in resp2.json()["detail"]


def test_signup_duplicate_username(client):
    payload1 = {
        "email": "unique1@ryuu.app",
        "username": "sharedname",
        "password": "Password123!",
    }
    resp1 = client.post("/api/auth/signup", json=payload1)
    assert resp1.status_code == 201

    payload2 = {
        "email": "unique2@ryuu.app",
        "username": "sharedname",
        "password": "Password123!",
    }
    resp2 = client.post("/api/auth/signup", json=payload2)
    assert resp2.status_code == 400
    assert "Username already taken" in resp2.json()["detail"]


def test_signup_short_password(client):
    payload = {
        "email": "short@ryuu.app",
        "username": "shortuser",
        "password": "123",
    }
    resp = client.post("/api/auth/signup", json=payload)
    assert resp.status_code == 422


def test_login_success_and_refresh_rotation_and_reuse_detection(client):
    signup_data = {
        "email": "login@ryuu.app",
        "username": "loginuser",
        "password": "SecurePassword123!",
    }
    client.post("/api/auth/signup", json=signup_data)

    login_resp = client.post(
        "/api/auth/login",
        json={"email": "LOGIN@ryuu.app", "password": "SecurePassword123!"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json().get("refresh_token") is None
    rt1, csrf1 = _assert_auth_cookies(login_resp)

    # Missing or mismatched CSRF header must be rejected with 403
    no_csrf = client.post("/api/auth/refresh")
    assert no_csrf.status_code == 403
    bad_csrf = client.post("/api/auth/refresh", headers={settings.CSRF_HEADER_NAME: "wrong-csrf"})
    assert bad_csrf.status_code == 403

    # Valid cookie + CSRF rotates refresh token
    ref_resp = client.post("/api/auth/refresh", headers={settings.CSRF_HEADER_NAME: csrf1})
    assert ref_resp.status_code == 200
    rt2, csrf2 = _assert_auth_cookies(ref_resp)
    assert rt2 != rt1

    # Replay revoked rt1 -> reuse detection revokes entire family (including rt2!)
    client.cookies.set(settings.REFRESH_COOKIE_NAME, rt1)
    client.cookies.set(settings.CSRF_COOKIE_NAME, csrf2)
    replay_resp = client.post("/api/auth/refresh", headers={settings.CSRF_HEADER_NAME: csrf2})
    assert replay_resp.status_code == 401
    assert "reuse detected" in replay_resp.json()["detail"].lower()

    # Subsequent use of rt2 must also be rejected
    client.cookies.set(settings.REFRESH_COOKIE_NAME, rt2)
    client.cookies.set(settings.CSRF_COOKIE_NAME, csrf2)
    rt2_resp = client.post("/api/auth/refresh", headers={settings.CSRF_HEADER_NAME: csrf2})
    assert rt2_resp.status_code == 401


def test_logout_revokes_refresh_token(client):
    resp = client.post(
        "/api/auth/signup",
        json={"email": "logout@ryuu.app", "username": "logoutuser", "password": "Password123!"},
    )
    assert resp.status_code == 201
    access = resp.json()["access_token"]
    rt1, csrf1 = _assert_auth_cookies(resp)

    out_resp = client.post(
        "/api/auth/logout",
        headers={"Authorization": f"Bearer {access}", settings.CSRF_HEADER_NAME: csrf1},
    )
    assert out_resp.status_code == 204

    # Re-presenting the logged-out refresh token must fail
    client.cookies.set(settings.REFRESH_COOKIE_NAME, rt1)
    client.cookies.set(settings.CSRF_COOKIE_NAME, csrf1)
    ref_resp = client.post("/api/auth/refresh", headers={settings.CSRF_HEADER_NAME: csrf1})
    assert ref_resp.status_code == 401


def test_concurrent_refresh_rotation_only_one_succeeds():
    """Real PostgreSQL concurrency test: each request gets its own DB session."""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app.db.database import get_db
    from app.main import app
    from app.models.user import User
    from tests.conftest import engine as pg_engine

    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=pg_engine)

    def override_get_db():
        db = SessionFactory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as local_client:
            resp = local_client.post(
                "/api/auth/signup",
                json={"email": "race@ryuu.app", "username": "raceuser", "password": "Password123!"},
            )
            assert resp.status_code == 201
            rt1, csrf1 = _assert_auth_cookies(resp)

            def _do_refresh():
                return local_client.post(
                    "/api/auth/refresh",
                    cookies={settings.REFRESH_COOKIE_NAME: rt1, settings.CSRF_COOKIE_NAME: csrf1},
                    headers={settings.CSRF_HEADER_NAME: csrf1},
                ).status_code

            with ThreadPoolExecutor(max_workers=4) as pool:
                statuses = list(pool.map(lambda _: _do_refresh(), range(4)))

            assert statuses.count(200) == 1
            assert all(code in (200, 401) for code in statuses)
    finally:
        app.dependency_overrides.clear()
        cleanup = SessionFactory()
        try:
            cleanup.query(User).filter(User.email == "race@ryuu.app").delete()
            cleanup.commit()
        finally:
            cleanup.close()


def test_login_wrong_password(client):
    signup_data = {
        "email": "wrongpass@ryuu.app",
        "username": "wronguser",
        "password": "CorrectPassword123!",
    }
    client.post("/api/auth/signup", json=signup_data)

    resp = client.post(
        "/api/auth/login",
        json={"email": "wrongpass@ryuu.app", "password": "WrongPassword123!"},
    )
    assert resp.status_code == 401
    assert "Invalid email or password" in resp.json()["detail"]


def test_login_nonexistent_user(client):
    resp = client.post(
        "/api/auth/login",
        json={"email": "ghost@ryuu.app", "password": "GhostPassword123!"},
    )
    assert resp.status_code == 401


def test_get_current_user_me(client, user_a_headers):
    resp = client.get("/api/auth/me", headers=user_a_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["email"] == "user_a@ryuu.app"
    assert data["username"] == "usera"


def test_jwt_expired_token(client):
    payload = {
        "sub": "some_user_id",
        "exp": datetime.now(timezone.utc) - timedelta(minutes=10),
        "type": "access",
    }
    expired_token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    headers = {"Authorization": f"Bearer {expired_token}"}

    resp = client.get("/api/auth/me", headers=headers)
    assert resp.status_code == 401


def test_jwt_invalid_signature(client):
    payload = {
        "sub": "some_user_id",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        "type": "access",
    }
    fake_token = jwt.encode(payload, "wrong-secret-key", algorithm=settings.ALGORITHM)
    headers = {"Authorization": f"Bearer {fake_token}"}

    resp = client.get("/api/auth/me", headers=headers)
    assert resp.status_code == 401


def test_auth_rate_limiting(client):
    settings.RATE_LIMIT_ENABLED = True
    rate_limiter.reset()
    original_limit = settings.AUTH_RATE_LIMIT_PER_MINUTE
    settings.AUTH_RATE_LIMIT_PER_MINUTE = 2
    try:
        r1 = client.post("/api/auth/login", json={"email": "x@ryuu.app", "password": "Password123!"})
        r2 = client.post("/api/auth/login", json={"email": "x@ryuu.app", "password": "Password123!"})
        r3 = client.post("/api/auth/login", json={"email": "x@ryuu.app", "password": "Password123!"})
        assert r1.status_code == 401
        assert r2.status_code == 401
        assert r3.status_code == 429
    finally:
        settings.AUTH_RATE_LIMIT_PER_MINUTE = original_limit
        settings.RATE_LIMIT_ENABLED = False


def test_bcrypt_verification():
    raw_pass = "MySecretPass_456"
    hashed = get_password_hash(raw_pass)
    assert hashed != raw_pass
    assert verify_password(raw_pass, hashed) is True
    assert verify_password("wrong_password", hashed) is False
