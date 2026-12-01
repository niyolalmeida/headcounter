"""Pre-download the pretrained models so the first event doesn't wait on them.

* YOLO11 person detector (Ultralytics, downloads automatically)
* OSNet re-ID weights must be downloaded by hand once (see README) and put
  at the OSNET_WEIGHTS path; this script only checks that they are there.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from headcounter.config import Settings, load_env_file  # noqa: E402

load_env_file()
s = Settings()
print(f"YOLO: {s.yolo_model}")
from ultralytics import YOLO  # noqa: E402

YOLO(s.yolo_model)
if s.device.startswith("directml"):
    from headcounter.models import export_onnx  # noqa: E402

    print("Exporting the detector to ONNX for AMD/Intel (DirectML)")
    export_onnx(s.yolo_model)

from headcounter.models import OutfitEmbedder  # noqa: E402

e = OutfitEmbedder("cpu", s.osnet_weights, s.models_dir)
if e.kind == "osnet":
    print(f"OSNet ready: {e.weights}")
else:
    print(f"OSNet NOT ready: {e.why}.")
    print("Without it the much weaker colour matcher is used and the same person on two cameras is often two guests.")
