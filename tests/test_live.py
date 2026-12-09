"""Live monitoring: events, the processor's private link, camera workers,
the cameras API and the password reset command. No GPU or camera needed."""

import threading
import time

import numpy as np
import pytest
from conftest import unit
from fastapi.testclient import TestClient

from headcounter.config import CameraConfig, Settings
from headcounter.events import DetectionEventService, LiveHub
from headcounter.models import Detection
from headcounter.pipeline import CameraHealthService, CameraWorkers, DryRunStore, Processor
from headcounter.storage import EventStorage


# -- LiveHub / events -------------------------------------------------------------
def test_hub_long_poll_returns_only_new_changes():
    hub = LiveHub()
    hub.publish_detections("cam1", {"people": []})
    v = hub.version
    out = {}

    def wait():
        out["u"] = hub.updates(v, timeout=5)

    t = threading.Thread(target=wait)
    t.start()
    time.sleep(0.1)
    hub.publish_event({"type": "track_created", "camera_id": "cam1"})
    t.join(2)
    u = out["u"]
    assert [e["type"] for e in u["events"]] == ["track_created"]
    assert u["detections"] == {}  # unchanged since v
    # Nothing new: returns after the timeout with no changes.
    assert hub.updates(hub.version, timeout=0.05)["events"] == []


def test_events_are_saved_and_failures_do_not_stop_processing():
    saved = []

    class Store:
        def add_detection_event(self, ev):
            saved.append(ev)

    hub = LiveHub()
    svc = DetectionEventService(hub, Store(), {"cam1": "Main gate"})
    ev = svc.emit("guest_matched", "cam1", track_id=4, person_id="GUEST_002", confidence=0.876, detail="x")
    assert ev["camera_name"] == "Main gate" and ev["confidence"] == 0.876
    assert saved and saved[0]["person_id"] == "GUEST_002"

    class Broken:
        def add_detection_event(self, ev):
            raise RuntimeError("db down")

    DetectionEventService(hub, Broken()).emit("track_lost", "cam1", track_id=4)
    assert len(hub.events) == 2


# -- Processor events ---------------------------------------------------------------
def _processor(hub, tmp_path):
    s = Settings()
    s.event_slug = "test"
    s.min_track_frames = 2
    s.min_track_seconds = 1.0
    s.min_track_samples = 1
    s.checkpoint_seconds = 0
    cam = CameraConfig(id="cam1", source="x.mp4", name="Hall")
    return Processor(s, [cam], DryRunStore(), tracker=None,
                     outfit_embedder=lambda c: unit(int(c.mean()) % 500), hub=hub,
                     storage=EventStorage(tmp_path / "events", "test"))


def test_processor_reports_tracks_guests_and_lost_tracks(tmp_path):
    hub = LiveHub()
    p = _processor(hub, tmp_path)
    img = np.full((720, 1280, 3), 50, np.uint8)
    img[100:500, 100:300] = 200
    img[100:500:4, 100:300] = 120  # clothing texture: a flat block is too blurry to match on
    for t in range(3):
        p.process("cam1", img, [Detection(7, (100, 100, 300, 500), 0.93)], now=float(t))
    types = [e["type"] for e in hub.events]
    assert types.count("track_created") == 1  # same track ID: no new track each frame
    assert "guest_new" in types
    meta = hub.detections["cam1"]
    person = meta["people"][0]
    assert person["track_id"] == 7 and person["person_id"] == "GUEST_001"
    assert person["box"] == [round(100 / 1280, 4), round(100 / 720, 4), round(300 / 1280, 4), round(500 / 720, 4)]
    stats = p.camera_stats("cam1")
    assert stats["total_detections"] == 3 and stats["active_tracks"] == 1

    # Person walks out of view.
    p.process("cam1", img, [], now=10.0)
    assert hub.events[-1]["type"] == "track_lost"
    assert p.camera_stats("cam1")["active_tracks"] == 0


class FakeStream:
    def __init__(self, cam):
        self.cam = cam
        self.state = "connecting"
        self.last_frame_at = 0.0
        self.last_error = ""
        self.frame_size = None
        self.reconnects = 0
        self.input_fps = 0.0
        self.stopped = False

    def start(self):
        return self

    def stop(self):
        self.stopped = True


def test_camera_workers_restart_only_when_connection_changes():
    w = CameraWorkers(FakeStream)
    a = CameraConfig(id="a", source="rtsp://h/1")
    w.apply([a])
    first = w.streams["a"]
    w.apply([CameraConfig(id="a", source="rtsp://h/1", name="renamed")])
    assert w.streams["a"] is first and not first.stopped
    w.apply([CameraConfig(id="a", source="rtsp://h/2")])
    assert first.stopped and w.streams["a"] is not first
    w.apply([CameraConfig(id="a", source="rtsp://h/2", enabled=False)])
    assert "a" not in w.streams
    _, _, removed = w.apply([])
    assert removed == ["a"]


def test_health_reports_connect_disconnect_reconnect(tmp_path):
    hub = LiveHub()
    p = _processor(hub, tmp_path)
    health = CameraHealthService(p)
    cams = {"cam1": p.cams["cam1"].cam}
    s = FakeStream(cams["cam1"])
    health.check(cams, {"cam1": s})
    s.state, s.last_frame_at, s.frame_size = "online", time.time(), (1280, 720)
    health.check(cams, {"cam1": s})
    s.state, s.last_error = "offline", "timeout"
    health.check(cams, {"cam1": s})
    s.state, s.last_frame_at = "online", time.time()
    health.check(cams, {"cam1": s})
    types = [e["type"] for e in hub.events]
    assert types == ["camera_connecting", "camera_connected", "camera_disconnected", "camera_reconnected"]
    assert hub.cameras["cam1"]["status"] == "ONLINE"


# -- processor's private link -------------------------------------------------------------
def test_live_server_needs_token():
    from headcounter.live_server import create_app

    hub = LiveHub()
    hub.publish_event({"type": "camera_connected", "camera_id": "c"})
    c = TestClient(create_app(hub, "tok"))
    assert c.get("/internal/updates?since=0&timeout=0").status_code in (401, 403)
    assert c.get("/internal/updates?since=0&timeout=0", headers={"X-Internal-Token": "bad"}).status_code in (401, 403)
    r = c.get("/internal/updates?since=0&timeout=0", headers={"X-Internal-Token": "tok"})
    assert r.status_code == 200 and r.json()["events"][0]["type"] == "camera_connected"


def test_dashboard_gets_a_full_snapshot_after_a_processor_restart():
    from headcounter.live_server import create_app

    old = LiveHub()
    for _ in range(50):
        old.publish_event({"type": "track_created", "camera_id": "c"})
    seen = (old.boot, old.version)
    new = LiveHub()  # processor restarted: versions start again from 1
    new.publish_event({"type": "camera_connected", "camera_id": "c"})
    c = TestClient(create_app(new, "tok"))
    r = c.get(f"/internal/updates?since={seen[1]}&timeout=0&boot={seen[0]}", headers={"X-Internal-Token": "tok"}).json()
    assert r["boot"] == new.boot and [e["type"] for e in r["events"]] == ["camera_connected"]


# -- camera links ------------------------------------------------------------------------
def test_camera_link_format_is_checked(tmp_path):
    from headcounter.camera_manager import mask_source, validate_source

    ok = "rtsp://admin:Sup3rSecret@192.168.1.64:554/Streaming/Channels/102"
    assert validate_source(ok) == ok
    assert validate_source("rtsps://cam.local/live") and validate_source("http://10.0.0.5:8080/video.mjpg")
    video = tmp_path / "door.mp4"
    video.write_bytes(b"x")
    assert validate_source(str(video)) == str(video)  # recorded footage, for testing
    for bad in ["", "192.168.1.64", "rtsp://", "rtsp://host:99999/x", "ftp://host/x", "rtsp://host/a b",
                str(tmp_path / "missing.mp4")]:
        with pytest.raises(ValueError):
            validate_source(bad)
    assert mask_source(ok) == "rtsp://admin:****@192.168.1.64:554/Streaming/Channels/102"


# -- password reset ----------------------------------------------------------------------
def test_reset_password_rewrites_only_that_line(tmp_path, capsys):
    from headcounter.admin import main

    env = tmp_path / ".env"
    env.write_text("# c\r\nDASHBOARD_USER=admin\r\nDASHBOARD_PASSWORD=old\r\nDEVICE=directml\r\n", encoding="utf-8")
    assert main(["reset-password", "--env", str(env), "--password", "new-pass-1"]) == 0
    assert env.read_bytes() == b"# c\r\nDASHBOARD_USER=admin\r\nDASHBOARD_PASSWORD=new-pass-1\r\nDEVICE=directml\r\n"
    assert "new-pass-1" in capsys.readouterr().out
    assert main(["reset-password", "--env", str(env)]) == 0
    assert "DASHBOARD_PASSWORD=new-pass-1" not in env.read_text()
    assert main(["reset-password", "--env", str(tmp_path / "missing.env")]) == 1


def test_reset_password_default_sets_admin_and_leaves_other_lines(tmp_path, capsys):
    from headcounter.admin import main

    env = tmp_path / ".env"
    env.write_text("DASHBOARD_USER=admin\nDASHBOARD_PASSWORD=venue-secret\nDEVICE=cpu\n", encoding="utf-8")
    assert main(["reset-password", "--env", str(env), "--password", "short"]) == 1
    assert "DASHBOARD_PASSWORD=venue-secret" in env.read_text()
    assert main(["reset-password", "--env", str(env), "--default", "--password", "another-1"]) == 1
    assert "DASHBOARD_PASSWORD=venue-secret" in env.read_text()
    assert main(["reset-password", "--env", str(env), "--default"]) == 0
    text = env.read_text(encoding="utf-8")
    assert text == "DASHBOARD_USER=admin\nDASHBOARD_PASSWORD=admin\nDEVICE=cpu\n"
    assert "Password:  admin" in capsys.readouterr().out
    assert main(["reset-password", "--env", str(env), "--password", "admin"]) == 0
    assert "DASHBOARD_PASSWORD=admin" in env.read_text(encoding="utf-8")


def test_fresh_env_defaults_to_admin_and_setup_does_not_replace_it(monkeypatch):
    from pathlib import Path

    from headcounter.config import Settings

    example = Path(".env.example").read_text(encoding="utf-8")
    assert "DASHBOARD_USER=admin\n" in example
    assert "DASHBOARD_PASSWORD=admin\n" in example
    ubuntu = Path("scripts/setup_ubuntu.sh").read_text(encoding="utf-8")
    windows = Path("scripts/windows/setup_windows.ps1").read_text(encoding="utf-8")
    assert "change-me-too" not in ubuntu and "change-me-too" not in windows
    assert "Dashboard login: admin / admin" in ubuntu
    assert "Dashboard login: admin / admin" in windows
    assert 'if [[ ! -f "$APP/.env" ]]' in ubuntu
    assert "if (-not (Test-Path $envFile))" in windows
    monkeypatch.delenv("DASHBOARD_USER", raising=False)
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    settings = Settings()
    assert settings.dashboard_user == "admin"
    assert settings.dashboard_password == "admin"
