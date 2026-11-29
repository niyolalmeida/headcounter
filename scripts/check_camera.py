"""Check that a camera link works, and save one picture from it.

    python scripts/check_camera.py "rtsp://user:pass@192.168.1.101:554/..."

Prints the resolution and frame rate and saves camera_check.jpg.
"""

import os
import sys
import time

os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
import cv2  # noqa: E402

if len(sys.argv) != 2:
    sys.exit(__doc__)
url = sys.argv[1]
safe = url.split("@")[-1]  # don't print the password
print(f"Connecting to ...@{safe}")
cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
if not cap.isOpened():
    sys.exit("FAILED: could not connect. Check the IP address, port, username/password and that this computer is on the camera's network.")
start, frames, img = time.time(), 0, None
while time.time() - start < 5:
    ok, f = cap.read()
    if ok:
        frames += 1
        img = f
if img is None:
    sys.exit("FAILED: connected but got no pictures. Try the camera's sub-stream or main-stream link.")
h, w = img.shape[:2]
cv2.imwrite("camera_check.jpg", img)
print(f"OK: {w}x{h}, about {frames / 5:.0f} frames per second. Saved camera_check.jpg")
