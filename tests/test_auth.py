"""Login, password hashing and sessions.

The database cases run with the same variable as the other database tests:

    HEADCOUNTER_TEST_DATABASE_URL=postgresql://user:pw@localhost/testdb pytest tests/test_auth.py
"""

import importlib
import os

import psycopg
import pytest

from headcounter.auth import authenticate, ensure_admin, hash_password, safe_next, set_password, verify_password

URL = os.environ.get("HEADCOUNTER_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="HEADCOUNTER_TEST_DATABASE_URL not set")


def test_password_hash_round_trip():
    hashed = hash_password("correct horse", rounds=4)
    assert hashed.startswith("$2") and "correct horse" not in hashed
    assert verify_password("correct horse", hashed)
    assert not verify_password("wrong", hashed)
    assert not verify_password("correct horse", "not-a-hash")


def test_password_longer_than_bcrypt_allows_is_rejected():
    with pytest.raises(ValueError):
        hash_password("x" * 73, rounds=4)


def test_safe_next_stays_on_this_site():
    assert safe_next("/events") == "/events"
    assert safe_next("/") == "/"
    for bad in (None, "", "events", "//evil.example", "https://evil.example", "/\\evil", "\\\\evil"):
        assert safe_next(bad) == "/"


@needs_db
def test_first_admin_is_created_once_and_later_env_password_is_ignored():
    from headcounter.db import Database

    db = Database(URL, retries=1)
    db.apply_schema()
    with db.transaction():
        db.execute("DELETE FROM sessions")
        db.execute("DELETE FROM users")
        assert ensure_admin(db, "admin", "from-env") is True
        admin = authenticate(db, "admin", "from-env")
        assert admin["username"] == "admin" and admin["role"] == "admin"
        stored = db.execute("SELECT password_hash FROM users WHERE username = 'admin'", fetch="one")[0]
        assert stored.startswith("$2") and "from-env" not in stored
        assert ensure_admin(db, "admin", "changed-in-env") is False
        assert authenticate(db, "admin", "changed-in-env") is None
        assert authenticate(db, "admin", "from-env")["role"] == "admin"
        raise psycopg.Rollback()


@needs_db
def test_login_page_accepts_admin_admin(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("DASHBOARD_USER", "admin")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "admin")
    monkeypatch.setenv("HC_SCHEDULER", "off")
    monkeypatch.setenv("PHOTO_ROOT", str(tmp_path / "photos"))
    monkeypatch.setenv("EVENT_SLUG", "auth-unused")
    monkeypatch.delenv("EVENTS_ROOT", raising=False)
    import headcounter.api as api

    importlib.reload(api)
    from fastapi.testclient import TestClient

    db = api.db()
    db.apply_schema()
    api.ensure_admin(db, "admin", "admin")
    set_password(db, "admin", "admin", role="admin", rounds=4)
    # A later .env password does not replace an account that already exists.
    assert api.ensure_admin(db, "admin", "something-else") is False

    client = TestClient(api.app)
    ok = client.post("/login", data={"username": "admin", "password": "admin"}, follow_redirects=False)
    assert ok.status_code == 303 and ok.headers["location"] == "/"
    assert client.get("/api/settings").status_code == 200
    client.post("/logout")

    other = TestClient(api.app)
    rejected = other.post(
        "/login", data={"username": "admin", "password": "something-else"}, follow_redirects=False
    )
    assert rejected.status_code == 401
    kept = other.post("/login", data={"username": "admin", "password": "admin"}, follow_redirects=False)
    assert kept.status_code == 303


@needs_db
def test_session_cookie_login_logout_and_same_access_for_both_roles(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "secret")
    monkeypatch.setenv("HC_SCHEDULER", "off")
    monkeypatch.setenv("PHOTO_ROOT", str(tmp_path / "photos"))
    monkeypatch.setenv("EVENT_SLUG", "auth-unused")
    monkeypatch.delenv("EVENTS_ROOT", raising=False)
    import headcounter.api as api

    importlib.reload(api)
    from fastapi.testclient import TestClient

    from headcounter.auth import set_password as save

    db = api.db()
    db.apply_schema()
    save(db, "admin", "secret", role="admin", rounds=4)
    save(db, "host", "secret", role="user", rounds=4)

    client = TestClient(api.app)
    wrong = client.post("/login", data={"username": "admin", "password": "nope", "next": "/"}, follow_redirects=False)
    assert wrong.status_code == 401 and "Wrong username or password." in wrong.text
    assert "hc_session" not in wrong.cookies

    stolen = client.post(
        "/login",
        data={"username": "admin", "password": "secret", "next": "https://evil.example/phish"},
        follow_redirects=False,
    )
    assert stolen.status_code == 303 and stolen.headers["location"] == "/"
    cookie = stolen.cookies.get("hc_session") or client.cookies.get("hc_session")
    assert cookie
    set_cookie = stolen.headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=lax" in set_cookie and "; secure" not in set_cookie

    assert client.get("/api/live").status_code == 200
    home = client.get("/login", follow_redirects=False)
    assert home.status_code == 303 and home.headers["location"] == "/"

    page = client.get("/", follow_redirects=False)
    assert page.status_code == 200 and "Log out" in page.text

    # A user-role account can open the same pages as an admin.
    other = TestClient(api.app)
    user_login = other.post("/login", data={"username": "host", "password": "secret"}, follow_redirects=False)
    assert user_login.status_code == 303
    assert other.get("/api/settings").status_code == 200
    assert other.get("/api/event-registry").status_code == 200

    gone = client.post("/logout")
    assert gone.status_code == 204
    assert client.get("/api/live").status_code == 401
    assert client.get("/", follow_redirects=False).status_code == 303

    # The other browser's session is still valid. Changing the password drops it.
    assert other.get("/api/live").status_code == 200
    set_password(db, "host", "secret", role="user", rounds=4)
    assert other.get("/api/live").status_code == 401

    # Behind HTTPS the cookie is marked Secure. Checked on its own client so it
    # does not replace the session used above (a Secure cookie is not sent on http).
    secure_client = TestClient(api.app)
    https = secure_client.post(
        "/login",
        data={"username": "admin", "password": "secret"},
        headers={"x-forwarded-proto": "https"},
        follow_redirects=False,
    )
    assert https.status_code == 303 and "; secure" in https.headers["set-cookie"].lower()
