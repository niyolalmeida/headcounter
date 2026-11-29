import time

import cv2
import numpy as np

from headcounter.config import CameraConfig
from headcounter.ingest import CameraStream


def write_video(path, n=20, fps=50):
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (64, 48))
    for i in range(n):
        vw.write(np.full((48, 64, 3), i * 10 % 255, np.uint8))
    vw.release()


def test_file_replay_delivers_every_frame_offline(tmp_path):
    p = tmp_path / "v.avi"
    write_video(p, n=20)
    s = CameraStream(CameraConfig(id="c", source=str(p), realtime=False)).start()
    got = 0
    deadline = time.time() + 10
    while time.time() < deadline:
        f = s.latest()
        if f is not None:
            got += 1
            assert f.camera_id == "c"
        elif s.finished.is_set():
            break
        time.sleep(0.001)
    s.stop()
    assert got == 20
    assert s.finished.is_set()


class FlakyCapture:
    def __init__(self, ok, frames):
        self._ok, self._frames = ok, frames

    def isOpened(self):
        return self._ok

    def get(self, _):
        return 0

    def read(self):
        if self._frames > 0:
            self._frames -= 1
            return True, np.zeros((4, 4, 3), np.uint8)
        return False, None

    def release(self):
        pass


def test_live_stream_reconnects_after_failures():
    attempts = []

    def opener(_):
        attempts.append(1)
        # First two connection attempts fail (camera rebooting after power cut).
        return FlakyCapture(ok=len(attempts) > 2, frames=5)

    cam = CameraConfig(id="live", source="rtsp://cam/stream")
    s = CameraStream(cam, opener=opener, sleep=lambda _: time.sleep(0.001)).start()
    deadline = time.time() + 5
    frame = None
    while frame is None and time.time() < deadline:
        frame = s.latest()
        time.sleep(0.001)
    s.stop()
    assert frame is not None
    assert len(attempts) >= 3
    assert s.reconnects >= 2


def test_missing_video_file_is_skipped(tmp_path):
    s = CameraStream(CameraConfig(id="c", source=str(tmp_path / "nope.mp4"))).start()
    assert s.finished.wait(2)
    s.stop()
