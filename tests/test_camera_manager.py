import pytest

from headcounter.camera_manager import CameraManager, mask_source, merge_source, redact


def test_mask_and_redact():
    assert mask_source("rtsp://admin:s3cret@10.0.0.5:554/Streaming/101") == "rtsp://admin:****@10.0.0.5:554/Streaming/101"
    assert mask_source("rtsp://10.0.0.5/live") == "rtsp://10.0.0.5/live"
    assert mask_source("videos/entrance.mp4") == "videos/entrance.mp4"
    assert "s3cret" not in redact("could not open rtsp://admin:s3cret@10.0.0.5/x today")


def test_merge_keeps_stored_password():
    old = "rtsp://admin:s3cret@10.0.0.5/101"
    assert merge_source("rtsp://admin:****@10.0.0.9/102", old) == "rtsp://admin:s3cret@10.0.0.9/102"
    assert merge_source("rtsp://admin:new@10.0.0.9/102", old) == "rtsp://admin:new@10.0.0.9/102"


def test_crud_round_trip(tmp_path):
    m = CameraManager(tmp_path / "cameras.yaml")
    assert m.load() == []
    cam = m.add({"name": "Main Gate", "source": "rtsp://u:pw@1.2.3.4/a", "role": "gate", "location": "Entrance"})
    assert cam.id == "main-gate" and cam.line  # default gate line
    m.add({"name": "Main Gate", "source": "rtsp://u:pw@1.2.3.5/a"})
    assert [c.id for c in m.load()] == ["main-gate", "main-gate-2"]

    view = CameraManager.public_view(m.get("main-gate"))
    assert view["source"] == "rtsp://u:****@1.2.3.4/a"
    assert "pw" not in str(view)

    # Editing with the masked link keeps the password.
    m.update("main-gate", {"source": view["source"], "detection": False, "zones": {"buffet": [[0, 0], [1, 0], [1, 1]]}})
    cam = m.get("main-gate")
    assert cam.source == "rtsp://u:pw@1.2.3.4/a" and cam.detection is False and "buffet" in cam.zones

    m.remove("main-gate-2")
    assert [c.id for c in m.load()] == ["main-gate"]
    with pytest.raises(KeyError):
        m.remove("nope")


def test_validation(tmp_path):
    m = CameraManager(tmp_path / "cameras.yaml")
    with pytest.raises(ValueError):
        m.add({"name": "x", "source": ""})
    with pytest.raises(ValueError):
        m.add({"name": "x", "source": "rtsp://u:****@h/x"})
    with pytest.raises(ValueError):
        m.add({"name": "x", "source": "rtsp://h/x", "zones": {"z": [[0, 0], [1, 1]]}})
