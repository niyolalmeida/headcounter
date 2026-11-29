"""Pre-download the pretrained models so the first event doesn't wait on them.

* YOLO11 person detector (Ultralytics, downloads automatically)
* InsightFace buffalo_l face models (downloads to ~/.insightface)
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

print("InsightFace buffalo_l")
from insightface.app import FaceAnalysis  # noqa: E402

FaceAnalysis(
    name="buffalo_l",
    root=os.path.abspath(os.path.join(s.models_dir, "insightface")),
    providers=["CPUExecutionProvider"],
).prepare(ctx_id=-1)

if s.osnet_weights and os.path.exists(s.osnet_weights):
    print(f"OSNet weights found: {s.osnet_weights}")
else:
    print(f"OSNet weights missing at '{s.osnet_weights}'. See README > Models. Colour fallback will be used.")
