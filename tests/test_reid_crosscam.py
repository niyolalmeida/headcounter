"""Cross-camera matching: OSNet loads without torchreid, decisions are
explained in the log, guests in transit get a slightly lower bar, close
calls still go to review."""

import logging

import numpy as np
import pytest
from conftest import near, unit

from headcounter.identity import IdentityResolver, MemoryStore
from headcounter.pipeline import describe_decision


def mix(a, b, s):
    b = b - (b @ a) * a
    b /= np.linalg.norm(b)
    v = s * a + np.sqrt(1 - s * s) * b
    return v / np.linalg.norm(v)


def resolver(**kw):
    r = IdentityResolver(MemoryStore(), min_track_frames=6, min_track_seconds=0.5, min_samples=3, **kw)
    r.set_camera_role("entrance", "entry")
    r.set_camera_role("hall", "monitoring")
    r.set_camera_role("buffet", "monitoring")
    return r


def walk(r, cam, tid, t0, look, frames=12, seed=0, noise=0.01):
    """Returns (person id at the end, frame index when decided or None)."""
    pid, when = None, None
    for i in range(frames):
        pid = r.observe(cam, tid, t0 + i * 0.2, appearance=near(look, noise, seed * 1000 + i), visible={tid})
        if pid and when is None:
            when = i
    return pid, when


def test_guest_in_transit_is_accepted_a_little_below_the_old_bar():
    r = resolver()
    alice = unit(41)
    walk(r, "entrance", 1, 0.0, alice)
    r.end_stale_tracks(10.0)
    assert round(r.transit_floor, 3) == 0.708  # was 0.716
    pid, _ = walk(r, "hall", 2, 25.0, mix(alice, unit(42), 0.712))
    assert pid == "GUEST_001"
    d = r.pop_decision("hall", 2)
    assert d["method"] == "appearance+transition"
    assert d["candidate_camera"] == "entrance" and d["candidate_in_transit"] is True
    assert d["thresholds"] == {"match": 0.78, "new": 0.62, "transit": 0.708, "transit_margin": 0.05, "walking_seconds": 180.0}


def test_two_guests_in_transit_close_together_go_to_review():
    r = resolver()
    base = unit(43)
    side = unit(44) - (unit(44) @ base) * base
    side /= np.linalg.norm(side)
    a = 0.76 * base + np.sqrt(1 - 0.76 ** 2) * side
    other = unit(45) - (unit(45) @ base) * base - (unit(45) @ side) * side
    other /= np.linalg.norm(other)
    b = 0.73 * base + np.sqrt(1 - 0.73 ** 2) * other  # 0.03 behind: the old margin would have taken a
    walk(r, "entrance", 1, 0.0, a / np.linalg.norm(a))
    r.end_stale_tracks(10.0)
    walk(r, "entrance", 2, 20.0, b / np.linalg.norm(b), seed=1)
    r.end_stale_tracks(30.0)
    assert r.unique_count == 2
    pid, _ = walk(r, "hall", 3, 40.0, base)
    assert pid is None
    assert r.pop_decision("hall", 3)["result"] == "uncertain"


def test_every_decision_is_explained_in_one_log_line():
    r = resolver()
    alice = unit(50)
    walk(r, "entrance", 1, 0.0, alice)
    r.end_stale_tracks(10.0)
    walk(r, "hall", 2, 25.0, mix(alice, unit(51), 0.712))
    line = describe_decision("hall", 2, r.pop_decision("hall", 2))
    assert "MATCHED GUEST_001" in line and "similarity 0.71" in line
    assert "CROSS-CAMERA: closest guest last seen on entrance" in line and "in transit" in line
    assert "same >= 0.78, in transit >= 0.708, new < 0.62" in line
    first = describe_decision("entrance", 1, {"result": "new", "person_id": "GUEST_001", "method": "appearance",
                                               "similarity": None, "thresholds": r.thresholds()})
    assert "NEW GUEST_001" in first and "no guest to compare with" in first


def test_startup_log_names_the_matcher_and_warns_about_the_fallback(tmp_path, caplog):
    from headcounter.config import CameraConfig, Settings
    from headcounter.pipeline import DryRunStore, Processor
    from headcounter.storage import EventStorage

    class Colour:
        kind, weights, why = "color", "", "no OSNet weights file found"

        def __call__(self, crop):
            return unit(1)

    s = Settings()
    s.photo_root = str(tmp_path / "p")
    with caplog.at_level(logging.INFO, logger="headcounter"):
        Processor(s, [CameraConfig(id="c", source="x")], DryRunStore(), None, Colour(),
                  storage=EventStorage(tmp_path / "e", "x"))
    text = caplog.text
    assert "unique-person matching: color (no OSNet weights file found)" in text
    assert "same guest >= 0.84" in text and "accepted from 0.786" in text
    assert "NOT OSNet" in text


# -- OSNet without torchreid --------------------------------------------------------------
def test_osnet_weights_are_found_whatever_their_name(tmp_path):
    from headcounter.models import find_osnet_weights

    assert find_osnet_weights("", str(tmp_path)) == ""
    (tmp_path / "readme.txt").write_text("x")
    (tmp_path / "osnet_ain_x1_0_msmt17.pth").write_bytes(b"x")       # not supported: skipped
    (tmp_path / "osnet_x0_25_imagenet.pth").write_bytes(b"x")
    long = tmp_path / "osnet_x1_0_msmt17_256x128_amsgrad_ep150_stp60_lr0.0015_b64_fb10_softmax_labelsmooth_flip.pth"
    long.write_bytes(b"x")
    # The .env names a file that isn't there (e.g. renamed when downloaded): the folder is searched.
    assert find_osnet_weights(str(tmp_path / "osnet_x1_0_msmt17.pth"), "") == str(long)
    assert find_osnet_weights("", str(tmp_path)) == str(long)
    exact = tmp_path / "mine.pth"
    exact.write_bytes(b"x")
    assert find_osnet_weights(str(exact), str(tmp_path)) == str(exact)


def test_osnet_loads_torchreid_checkpoints_and_gives_512_values(tmp_path):
    torch = pytest.importorskip("torch")
    from headcounter import osnet
    from headcounter.models import OutfitEmbedder

    state = {"module." + k: v for k, v in osnet.build("osnet_x1_0").state_dict().items()}
    path = tmp_path / "osnet_x1_0_msmt17_256x128_amsgrad.pth"
    torch.save({"state_dict": state, "epoch": 150}, path)
    e = OutfitEmbedder("cpu", "", str(tmp_path))
    assert e.kind == "osnet" and e.weights == str(path)
    rng = np.random.default_rng(0)
    crop = rng.integers(0, 255, (300, 110, 3), dtype=np.uint8)
    v = e(crop)
    assert v.shape == (512,) and np.isfinite(v).all()
    assert np.allclose(v, e(crop))  # deterministic (evaluation mode)


def test_wrong_weights_fall_back_to_colour_with_the_reason(tmp_path):
    torch = pytest.importorskip("torch")
    from headcounter import osnet
    from headcounter.models import OutfitEmbedder

    torch.save(osnet.build("osnet_x0_25").state_dict(), tmp_path / "osnet_x1_0_msmt17.pth")  # wrong size inside
    e = OutfitEmbedder("cpu", "", str(tmp_path))
    assert e.kind == "color" and "doesn't fit osnet_x1_0" in e.why
    assert e(np.zeros((200, 80, 3), np.uint8)).shape == (348,)
    with pytest.raises(ValueError):
        osnet.arch_from_filename("osnet_ain_x1_0_msmt17.pth")
    assert osnet.arch_from_filename("osnet_ibn_x1_0_market.pth") == "osnet_ibn_x1_0"
