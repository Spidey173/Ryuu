from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import update
from sqlalchemy.orm import sessionmaker

from app.models.note import Note
from app.models.user import User
from tests.conftest import engine as pg_engine


def test_initial_version_is_one(client, user_a_headers):
    resp = client.post("/api/notes", json={"title": "Version Test", "content": "Initial"}, headers=user_a_headers)
    assert resp.status_code == 201
    assert resp.json()["version"] == 1


def test_valid_version_update_increments_version(client, user_a_headers):
    create_resp = client.post("/api/notes", json={"title": "V1", "content": "Text 1"}, headers=user_a_headers)
    note_id = create_resp.json()["id"]
    current_ver = create_resp.json()["version"]
    assert current_ver == 1

    patch_resp = client.patch(
        f"/api/notes/{note_id}",
        json={"title": "V2", "version": current_ver},
        headers=user_a_headers,
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["version"] == 2
    assert patch_resp.json()["title"] == "V2"


def test_stale_version_returns_409_conflict(client, user_a_headers):
    create_resp = client.post("/api/notes", json={"title": "Original", "content": "Base"}, headers=user_a_headers)
    note_id = create_resp.json()["id"]

    tab1_resp = client.patch(
        f"/api/notes/{note_id}",
        json={"content": "Tab 1 Edits", "version": 1},
        headers=user_a_headers,
    )
    assert tab1_resp.status_code == 200
    assert tab1_resp.json()["version"] == 2

    tab2_resp = client.patch(
        f"/api/notes/{note_id}",
        json={"content": "Tab 2 Stale Overwrite", "version": 1},
        headers=user_a_headers,
    )
    assert tab2_resp.status_code == 409
    detail = tab2_resp.json()["detail"]
    assert detail["error"] == "CONFLICT"
    assert detail["client_version"] == 1
    assert detail["server_note"]["version"] == 2
    assert detail["server_note"]["content"] == "Tab 1 Edits"


def test_conflict_resolution_and_recovery(client, user_a_headers):
    create_resp = client.post("/api/notes", json={"title": "Doc", "content": "Draft"}, headers=user_a_headers)
    note_id = create_resp.json()["id"]

    client.patch(f"/api/notes/{note_id}", json={"content": "Updated", "version": 1}, headers=user_a_headers)

    failed_resp = client.patch(
        f"/api/notes/{note_id}",
        json={"content": "Conflicting", "version": 1},
        headers=user_a_headers,
    )
    assert failed_resp.status_code == 409

    server_ver = failed_resp.json()["detail"]["server_note"]["version"]
    recovered_resp = client.patch(
        f"/api/notes/{note_id}",
        json={"content": "Merged Content", "version": server_ver},
        headers=user_a_headers,
    )
    assert recovered_resp.status_code == 200
    assert recovered_resp.json()["version"] == 3
    assert recovered_resp.json()["content"] == "Merged Content"


def test_sequential_atomic_updates(client, user_a_headers):
    create_resp = client.post("/api/notes", json={"title": "Multi-Step"}, headers=user_a_headers)
    note_id = create_resp.json()["id"]

    for expected_v in range(1, 6):
        resp = client.patch(
            f"/api/notes/{note_id}",
            json={"title": f"Step {expected_v}", "version": expected_v},
            headers=user_a_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["version"] == expected_v + 1


def test_real_concurrent_postgres_updates_only_one_succeeds():
    """
    Real PostgreSQL concurrency test:
    Commits a user + note, then launches two concurrent database transactions that both
    attempt an atomic conditional UPDATE with expected_version=1.
    Proves PostgreSQL row-level locking ensures exactly ONE update succeeds and ONE gets 0 rows.
    """
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=pg_engine)
    setup_db = SessionFactory()
    user = User(
        email="concurrent_occ@ryuu.app",
        username="concurrent_occ_user",
        hashed_password="hashed-password-placeholder",
    )
    setup_db.add(user)
    setup_db.flush()
    note = Note(title="Concurrent Note", content="Base v1", version=1, user_id=user.id)
    setup_db.add(note)
    setup_db.commit()
    note_id = note.id
    user_id = user.id
    setup_db.close()

    def attempt_atomic_update(new_content: str) -> int:
        sess = SessionFactory()
        try:
            stmt = (
                update(Note)
                .where(Note.id == note_id, Note.user_id == user_id, Note.version == 1)
                .values(content=new_content, version=Note.version + 1)
            )
            res = sess.execute(stmt)
            sess.commit()
            return res.rowcount or 0
        finally:
            sess.close()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(attempt_atomic_update, "Writer A")
            f2 = pool.submit(attempt_atomic_update, "Writer B")
            results = sorted([f1.result(), f2.result()])

        assert results == [0, 1], f"Expected exactly one writer to succeed, got rowcounts={results}"

        verify_db = SessionFactory()
        try:
            final_note = verify_db.query(Note).filter(Note.id == note_id).first()
            assert final_note is not None
            assert final_note.version == 2
            assert final_note.content in ("Writer A", "Writer B")
        finally:
            verify_db.close()
    finally:
        cleanup_db = SessionFactory()
        try:
            cleanup_db.query(User).filter(User.id == user_id).delete()
            cleanup_db.commit()
        finally:
            cleanup_db.close()
