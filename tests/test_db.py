"""Database tests. Run against a throwaway PostgreSQL database:

    HEADCOUNTER_TEST_DATABASE_URL=postgresql://user:pw@localhost/testdb pytest tests/test_db.py
"""

import os
import uuid

import pytest
from conftest import near, unit

URL = os.environ.get("HEADCOUNTER_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="HEADCOUNTER_TEST_DATABASE_URL not set")


@pytest.fixture
def store():
    from headcounter.db import Database, PostgresStore

    db = Database(URL)
    db.apply_schema()
    return PostgresStore(db, f"test-{uuid.uuid4().hex[:8]}", "Test")


def test_person_ids_survive_restart(store):
    from headcounter.db import PostgresStore
    from headcounter.identity import IdentityResolver

    r = IdentityResolver(store, min_track_frames=1)
    face = unit(1)
    a = r.observe("entrance", 1, 1000.0, face=face, outfit=unit(2))
    b = r.observe("entrance", 2, 1001.0, face=unit(3), outfit=unit(4))
    assert (a, b) == ("P-0001", "P-0002")
    store.add_crossing("entrance", a, "in", 1000.0)
    store.add_crossing("entrance", b, "in", 1001.0)
    store.add_crossing("entrance", b, "out", 1002.0)

    # "Power cut": new connection, new store, new resolver.
    from headcounter.db import Database

    store2 = PostgresStore(Database(URL), store_slug(store), "Test")
    r2 = IdentityResolver(store2, min_track_frames=1)
    assert r2.unique_count == 2
    assert r2.observe("hall", 9, 2000.0, face=near(face, 0.3, 1)) == "P-0001"
    assert r2.observe("hall", 10, 2000.5, face=unit(99)) == "P-0003"
    assert store2.last_counts() == (2, 1)


def store_slug(store):
    return store.db.execute("SELECT slug FROM events WHERE id = %s", (store.event_id,), fetch="one")[0]


def test_merge_and_photos(store):
    from headcounter.identity import IdentityResolver

    r = IdentityResolver(store, min_track_frames=1)
    face = unit(7)
    first = r.observe("entrance", 1, 0.0, face=face, outfit=unit(8))
    second = r.observe("hall", 5, 10.0, outfit=unit(9))
    store.upsert_photo(second, "hall", "/x/hall.jpg", 0.5, 10, 20)
    store.add_sighting(second, "hall", "buffet", 10.0)
    assert r.observe("hall", 5, 11.0, face=near(face, 0.2, 2)) == first
    rows = store.db.execute(
        "SELECT person_id FROM sightings WHERE event_id = %s", (store.event_id,), fetch="all"
    )
    assert rows == [(first,)]
    merged = store.db.execute(
        "SELECT merged_into FROM persons WHERE event_id = %s AND id = %s", (store.event_id, second), fetch="one"
    )
    assert merged == (first,)
    store.upsert_photo(first, "hall", "/x/hall.jpg", 0.6, 10, 20)
    store.upsert_photo(first, "hall", "/x/hall.jpg", 0.7, 10, 20)
    assert store.photo_scores() == [(first, "hall", pytest.approx(0.7))]
    store.save_counts(1, 1, 0, 1)


def test_retention_purges_old_guests(store, tmp_path):
    from headcounter.retention import purge_database

    old = store.create_person("entrance", 0.0)  # 1970: older than any retention
    (tmp_path / store_slug(store) / old).mkdir(parents=True)
    store.add_embedding(old, "face", unit(1), "entrance")
    n = purge_database(store.db, tmp_path, 21)
    assert n >= 1
    assert not (tmp_path / store_slug(store) / old).exists()
    left = store.db.execute("SELECT count(*) FROM embeddings WHERE event_id = %s", (store.event_id,), fetch="one")
    assert left == (0,)


def test_detection_events_saved_and_listed(monkeypatch, tmp_path):
    import importlib

    from fastapi.testclient import TestClient

    from headcounter.events import DetectionEventService, LiveHub

    from headcounter.db import Database, PostgresStore

    slug = f"test-{uuid.uuid4().hex[:8]}"
    db = Database(URL)
    db.apply_schema()
    store = PostgresStore(db, slug, "Test")
    svc = DetectionEventService(LiveHub(), store, {"gate": "Main gate"})
    svc.emit("track_created", "gate", track_id=3, confidence=0.91, at=1000.0)
    svc.emit("guest_matched", "gate", track_id=3, person_id="P-0001", confidence=0.71,
             extra={"method": "face"}, at=1001.0)

    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "secret")
    monkeypatch.setenv("CAMERAS_FILE", str(tmp_path / "cameras.yaml"))
    import headcounter.api as api

    importlib.reload(api)
    c = TestClient(api.app)
    rows = c.get(f"/api/events?event={slug}", auth=("admin", "secret")).json()["events"]
    assert [r["type"] for r in rows] == ["guest_matched", "track_created"]  # newest first
    assert rows[0]["person_id"] == "P-0001" and rows[0]["confidence"] == pytest.approx(0.71)
    only = c.get(f"/api/events?event={slug}&type=track_created", auth=("admin", "secret")).json()["events"]
    assert len(only) == 1
