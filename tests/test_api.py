import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_PASSWORD", "secret")
    monkeypatch.setenv("PHOTO_ROOT", str(tmp_path))
    import headcounter.api as api

    importlib.reload(api)
    (tmp_path / "ev" / "P-0001").mkdir(parents=True)
    (tmp_path / "ev" / "P-0001" / "cam1.jpg").write_bytes(b"\xff\xd8jpg")
    return TestClient(api.app)


def test_health_is_public(client):
    assert client.get("/healthz").json() == {"ok": True}


def test_dashboard_and_photos_need_login(client):
    assert client.get("/").status_code == 401
    assert client.get("/photos/ev/P-0001/cam1.jpg").status_code == 401
    assert client.get("/", auth=("admin", "wrong")).status_code == 401
    assert client.get("/", auth=("admin", "secret")).status_code == 200


def test_photo_served_with_login(client):
    r = client.get("/photos/ev/P-0001/cam1.jpg", auth=("admin", "secret"))
    assert r.status_code == 200 and r.content.startswith(b"\xff\xd8")


def test_photo_path_traversal_blocked(client):
    r = client.get("/photos/..%2F..%2Fetc/x/passwd.jpg", auth=("admin", "secret"))
    assert r.status_code == 404
