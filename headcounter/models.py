"""Pretrained AI models. No training is needed.

* Person detection: Ultralytics YOLO11 (COCO-pretrained; class 0 = person).
* Tracking inside each camera: ByteTrack (via the `supervision` package).
* Face embedding: InsightFace "buffalo_l" (RetinaFace detector + ArcFace).
* Outfit embedding: OSNet person re-ID (torchreid). If OSNet isn't
  installed, a colour-histogram embedding is used instead (weaker, but it
  keeps the system working).

Heavy libraries are imported lazily so tests and tools run without a GPU.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np

log = logging.getLogger(__name__)

EMBED_DIM = 512


@dataclass
class Detection:
    track_id: int
    box: tuple[float, float, float, float]  # x1, y1, x2, y2 pixels
    confidence: float


class PersonTracker:
    """YOLO detection + one ByteTrack instance per camera."""

    def __init__(self, model_path: str, device: str, confidence: float, fps: int = 15):
        from ultralytics import YOLO

        self.model = YOLO(model_path)
        self.device = device
        self.confidence = confidence
        self.fps = fps
        self._trackers: dict[str, object] = {}

    def _tracker(self, camera_id: str):
        import supervision as sv

        if camera_id not in self._trackers:
            self._trackers[camera_id] = sv.ByteTrack(frame_rate=self.fps)
        return self._trackers[camera_id]

    def detect_batch(self, camera_ids: list[str], images: list[np.ndarray]) -> list[list[Detection]]:
        """Detect people in several cameras' frames in one GPU call."""
        import supervision as sv

        results = self.model.predict(
            images, classes=[0], conf=self.confidence, device=self.device, verbose=False
        )
        out = []
        for cam, res in zip(camera_ids, results):
            dets = sv.Detections.from_ultralytics(res)
            tracked = self._tracker(cam).update_with_detections(dets)
            out.append(
                [
                    Detection(int(tid), tuple(float(v) for v in box), float(conf))
                    for box, tid, conf in zip(tracked.xyxy, tracked.tracker_id, tracked.confidence)
                    if tid is not None
                ]
            )
        return out


@dataclass
class Face:
    embedding: np.ndarray
    frontal: float  # 0..1, 1 = looking straight at the camera
    box: tuple[float, float, float, float]


class FaceEmbedder:
    def __init__(self, device: str, min_face_px: int = 36, min_score: float = 0.6):
        from insightface.app import FaceAnalysis

        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if device.startswith("cuda") else ["CPUExecutionProvider"]
        ctx = int(device.split(":")[1]) if device.startswith("cuda:") else (0 if device == "cuda" else -1)
        self.app = FaceAnalysis(name="buffalo_l", providers=providers, allowed_modules=["detection", "recognition"])
        self.app.prepare(ctx_id=ctx, det_size=(320, 320))
        self.min_face_px = min_face_px
        self.min_score = min_score

    def __call__(self, person_crop: np.ndarray) -> Face | None:
        faces = self.app.get(person_crop)
        best = None
        for f in faces:
            x1, y1, x2, y2 = f.bbox
            if (x2 - x1) < self.min_face_px or f.det_score < self.min_score:
                continue
            if best is None or (x2 - x1) > (best.bbox[2] - best.bbox[0]):
                best = f
        if best is None:
            return None
        return Face(np.asarray(best.normed_embedding, np.float32), frontal_score(best.kps), tuple(best.bbox))


def frontal_score(kps: np.ndarray) -> float:
    """From 5 landmarks (eyes, nose, mouth corners): how frontal the face is."""
    le, re, nose = kps[0], kps[1], kps[2]
    dl = float(np.linalg.norm(nose - le))
    dr = float(np.linalg.norm(nose - re))
    if dl + dr == 0:
        return 0.0
    return max(0.0, 1.0 - abs(dl - dr) / (dl + dr) * 2.0)


class OutfitEmbedder:
    def __init__(self, device: str, weights: str = ""):
        self._extractor = None
        try:
            from torchreid.utils import FeatureExtractor  # type: ignore

            import os

            path = weights if weights and os.path.exists(weights) else ""
            if not path:
                log.warning("OSNet weights not found (%s); using ImageNet weights - accuracy will be lower", weights)
            self._extractor = FeatureExtractor(model_name="osnet_x1_0", model_path=path, device=device.split(":")[0] if device == "cpu" else device)
            log.info("outfit re-ID: OSNet")
        except Exception as exc:  # noqa: BLE001
            log.warning("OSNet unavailable (%s); using colour-histogram outfit matching", exc)

    def __call__(self, person_crop: np.ndarray) -> np.ndarray:
        if self._extractor is not None:
            import cv2

            rgb = cv2.cvtColor(person_crop, cv2.COLOR_BGR2RGB)
            feat = self._extractor([rgb])[0].cpu().numpy()
            return feat.astype(np.float32)
        return color_histogram_embedding(person_crop)


def color_histogram_embedding(img: np.ndarray) -> np.ndarray:
    """512-d HSV histogram of the upper and lower body (fallback outfit match)."""
    import cv2

    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h = hsv.shape[0]
    parts = [hsv[int(h * 0.15): int(h * 0.55)], hsv[int(h * 0.55):]]
    feats = []
    for part in parts:
        if part.size == 0:
            feats.append(np.zeros(256, np.float32))
            continue
        hist = cv2.calcHist([part], [0, 1, 2], None, [16, 4, 4], [0, 180, 0, 256, 0, 256]).ravel()
        hist = np.sqrt(hist / max(1.0, hist.sum()))  # Hellinger
        feats.append(hist.astype(np.float32))
    v = np.concatenate(feats)
    n = np.linalg.norm(v)
    return v / n if n else v
