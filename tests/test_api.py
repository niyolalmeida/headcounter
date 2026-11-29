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
