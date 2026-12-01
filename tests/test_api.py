import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_PASSWORD", "secret")
    monkeypatch.setenv("PHOTO_ROOT", str(tmp_path / "photos"))
    monkeypatch.setenv("EVENT_SLUG", "ev")
    monkeypatch.delenv("EVENTS_ROOT", raising=False)
    import headcounter.api as api

    importlib.reload(api)
    folder = tmp_path / "events" / "ev" / "People" / "GUEST_001"
    folder.mkdir(parents=True)
    (folder / "GUEST_001_cam1.jpg").write_bytes(b"\xff\xd8jpg")
    (tmp_path / "secret.jpg").write_bytes(b"\xff\xd8no")
    return TestClient(api.app)


PHOTO = "/api/people/GUEST_001/files/GUEST_001_cam1.jpg?event=ev"


def test_health_is_public(client):
    assert client.get("/healthz").json() == {"ok": True}


def test_dashboard_and_photos_need_login(client):
    assert client.get("/").status_code == 401
    assert client.get(PHOTO).status_code == 401
    assert client.get("/", auth=("admin", "wrong")).status_code == 401
    assert client.get("/", auth=("admin", "secret")).status_code == 200


def test_page_is_utf8_with_style_and_script_inlined(client):
    r = client.get("/", auth=("admin", "secret"))
    assert r.headers["content-type"] == "text/html; charset=utf-8"
    html = r.content.decode("utf-8")
    assert "◉" in html and "â" not in html  # no cp1252 garbling
    assert "<style>" in html and 'href="app.css"' not in html
    assert "pollLive()" in html and 'src="app.js"' not in html
    assert 'name="theme"' in html and "headcounter-theme" in html and 'data-theme' in html
    assert 'name="count-mode"' in html and "headcounter-count" in html and 'id="total"' in html
    assert "Peak arrival" in html and 'id="peak-chart"' in html and "every 15 minutes" in html
    for name, kind in (("app.css", "text/css"), ("app.js", "text/javascript")):
        f = client.get(f"/static/{name}", auth=("admin", "secret"))
        assert f.headers["content-type"] == kind + "; charset=utf-8" and f.headers["x-content-type-options"] == "nosniff"


def test_person_photo_served_with_login(client):
    r = client.get(PHOTO, auth=("admin", "secret"))
    assert r.status_code == 200 and r.content.startswith(b"\xff\xd8")


def test_photo_path_traversal_blocked(client):
    auth = ("admin", "secret")
    assert client.get("/api/people/GUEST_001/files/..%2F..%2F..%2Fsecret.jpg", auth=auth).status_code == 404
    assert client.get("/api/people/..%2F..%2F/files/secret.jpg", auth=auth).status_code == 404
    assert client.get("/api/people/GUEST_001/files/x.jpg?event=..%2F..", auth=auth).status_code == 404


def test_env_file_loader(tmp_path, monkeypatch):
    from headcounter.config import load_env_file

    (tmp_path / ".env").write_text('﻿# comment\nHC_A=1\nHC_B="two words"\nHC_C=keep\n', encoding="utf-8")
    monkeypatch.setenv("HC_C", "already-set")
    monkeypatch.delenv("HC_A", raising=False)
    monkeypatch.delenv("HC_B", raising=False)
    load_env_file(tmp_path / ".env")
    import os

    assert os.environ["HC_A"] == "1"
    assert os.environ["HC_B"] == "two words"
    assert os.environ["HC_C"] == "already-set"
