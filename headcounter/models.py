"""Pretrained AI models. No training is needed.

* Person detection: Ultralytics YOLO11 (COCO-pretrained; class 0 = person).
* Tracking inside each camera: ByteTrack.

Graphics cards (DEVICE setting):
* NVIDIA: DEVICE=cuda:0. PyTorch + CUDA, Ultralytics' built-in ByteTrack.
* AMD or Intel on Windows: DEVICE=directml. YOLO11 is exported once to
  ONNX and run with ONNX Runtime's DirectML provider (any DirectX 12 card,
  e.g. Radeon RX 570); tracking uses supervision's ByteTrack.
* No usable GPU: DEVICE=cpu.

No face recognition is used. Body re-identification: OSNet (torchreid)
when installed, otherwise colour histograms of the head, upper and lower
body (weaker, but it keeps the system working).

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
    """YOLO11 detection + ByteTrack, using Ultralytics' built-in tracker.

    Each camera gets its own model instance so its tracker state (track IDs)
    stays separate. The weights are small (yolo11s ~ 20 MB), so this is cheap.
    """

    def __init__(self, model_path: str, device: str, confidence: float, tracker_cfg: str = "bytetrack.yaml"):
        self.model_path = model_path
        self.device = device
        self.confidence = confidence
        self.tracker_cfg = tracker_cfg
        self._models: dict[str, object] = {}

    def _model(self, camera_id: str):
        if camera_id not in self._models:
            from ultralytics import YOLO

            self._models[camera_id] = YOLO(self.model_path)
        return self._models[camera_id]

    def detect(self, camera_id: str, image: np.ndarray) -> list[Detection]:
        res = self._model(camera_id).track(
            image,
            persist=True,
            tracker=self.tracker_cfg,
            classes=[0],
            conf=self.confidence,
            device=self.device,
            verbose=False,
        )[0]
        boxes = res.boxes
        if boxes is None or boxes.id is None:
            return []
        xyxy = boxes.xyxy.cpu().numpy()
        ids = boxes.id.int().cpu().numpy()
        confs = boxes.conf.cpu().numpy()
        return [
            Detection(int(t), tuple(float(v) for v in b), float(c))
            for b, t, c in zip(xyxy, ids, confs)
        ]

    def detect_batch(self, camera_ids: list[str], images: list[np.ndarray]) -> list[list[Detection]]:
        return [self.detect(c, im) for c, im in zip(camera_ids, images)]


def onnx_providers(device: str) -> list[str]:
    """ONNX Runtime providers for a DEVICE setting, keeping only available ones."""
    import onnxruntime as ort

    wanted = {
        "directml": ["DmlExecutionProvider", "CPUExecutionProvider"],
        "cpu": ["CPUExecutionProvider"],
    }.get(device.split(":")[0], ["CUDAExecutionProvider", "CPUExecutionProvider"])
    available = set(ort.get_available_providers())
    chosen = [p for p in wanted if p in available] or ["CPUExecutionProvider"]
    if wanted[0] not in chosen:
        log.warning("%s not available; AI models will run on the CPU (slower)", wanted[0])
    return chosen


def export_onnx(model_path: str, imgsz: int = 640) -> str:
    """Export a YOLO .pt model to ONNX once (needed for AMD/DirectML)."""
    import os

    if model_path.endswith(".onnx"):
        return model_path
    onnx_path = os.path.splitext(model_path)[0] + ".onnx"
    if not os.path.exists(onnx_path):
        from ultralytics import YOLO

        log.info("exporting %s to ONNX for DirectML (one time)", model_path)
        YOLO(model_path).export(format="onnx", imgsz=imgsz, dynamic=False, simplify=True, opset=17)
    return onnx_path


class OnnxPersonTracker:
    """YOLO11 ONNX on DirectML (AMD/Intel GPUs) + ByteTrack per camera."""

    def __init__(self, model_path: str, device: str, confidence: float, imgsz: int = 640, fps: int = 15):
        import onnxruntime as ort

        path = export_onnx(model_path, imgsz)
        opts = ort.SessionOptions()
        # DirectML needs these off; harmless on CPU.
        opts.enable_mem_pattern = False
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        self.session = ort.InferenceSession(path, opts, providers=onnx_providers(device))
        log.info("person detector running on %s", self.session.get_providers()[0])
        self.input_name = self.session.get_inputs()[0].name
        self.imgsz = imgsz
        self.confidence = confidence
        self.fps = fps
        self._trackers: dict[str, object] = {}

    def _tracker(self, camera_id: str):
        import supervision as sv

        if camera_id not in self._trackers:
            self._trackers[camera_id] = sv.ByteTrack(frame_rate=self.fps)
        return self._trackers[camera_id]

    def _detect(self, image: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Returns (boxes xyxy in image pixels, confidences) for people."""
        import cv2

        h, w = image.shape[:2]
        scale = self.imgsz / max(h, w)
        nh, nw = int(round(h * scale)), int(round(w * scale))
        canvas = np.full((self.imgsz, self.imgsz, 3), 114, np.uint8)
        top, left = (self.imgsz - nh) // 2, (self.imgsz - nw) // 2
        canvas[top:top + nh, left:left + nw] = cv2.resize(image, (nw, nh))
        blob = canvas[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        out = self.session.run(None, {self.input_name: blob})[0][0]  # (84, N): cx,cy,w,h, 80 class scores
        scores = out[4]  # class 0 = person
        keep = scores >= self.confidence
        if not keep.any():
            return np.zeros((0, 4), np.float32), np.zeros(0, np.float32)
        cx, cy, bw, bh = out[0][keep], out[1][keep], out[2][keep], out[3][keep]
        conf = scores[keep]
        x1 = (cx - bw / 2 - left) / scale
        y1 = (cy - bh / 2 - top) / scale
        boxes = np.stack([x1, y1, x1 + bw / scale, y1 + bh / scale], axis=1)
        boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, w)
        boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, h)
        idx = cv2.dnn.NMSBoxes(
            [[float(b[0]), float(b[1]), float(b[2] - b[0]), float(b[3] - b[1])] for b in boxes],
            conf.tolist(), self.confidence, 0.5,
        )
        idx = np.array(idx).reshape(-1)
        return boxes[idx].astype(np.float32), conf[idx].astype(np.float32)

    def detect(self, camera_id: str, image: np.ndarray) -> list[Detection]:
        import supervision as sv

        boxes, conf = self._detect(image)
        dets = sv.Detections(xyxy=boxes, confidence=conf, class_id=np.zeros(len(conf), int))
        tracked = self._tracker(camera_id).update_with_detections(dets)
        if tracked.tracker_id is None:
            return []
        return [
            Detection(int(t), tuple(float(v) for v in b), float(c))
            for b, t, c in zip(tracked.xyxy, tracked.tracker_id, tracked.confidence)
        ]

    def detect_batch(self, camera_ids: list[str], images: list[np.ndarray]) -> list[list[Detection]]:
        return [self.detect(c, im) for c, im in zip(camera_ids, images)]


def make_tracker(model_path: str, device: str, confidence: float):
    if device.startswith("directml"):
        return OnnxPersonTracker(model_path, device, confidence)
    return PersonTracker(model_path, device, confidence)


# Default thresholds per matcher (cosine similarity of averaged vectors).
REID_DEFAULTS = {"osnet": (0.70, 0.55), "color": (0.88, 0.75)}


class OutfitEmbedder:
    """Body-appearance re-identification vector for one person crop."""

    def __init__(self, device: str, weights: str = ""):
        self._extractor = None
        self.kind = "color"
        try:
            from torchreid.utils import FeatureExtractor  # type: ignore

            import os

            path = weights if weights and os.path.exists(weights) else ""
            if not path:
                log.warning("OSNet weights not found (%s); using ImageNet weights - accuracy will be lower", weights)
            torch_device = device if device.startswith("cuda") else "cpu"  # AMD: OSNet runs on the CPU
            self._extractor = FeatureExtractor(model_name="osnet_x1_0", model_path=path, device=torch_device)
            self.kind = "osnet"
            log.info("person re-identification: OSNet%s", "" if path else " (ImageNet weights)")
        except Exception as exc:  # noqa: BLE001
            log.warning("OSNet unavailable (%s); using colour-histogram body matching (less accurate)", exc)

    def __call__(self, person_crop: np.ndarray) -> np.ndarray:
        if self._extractor is not None:
            import cv2

            rgb = cv2.cvtColor(person_crop, cv2.COLOR_BGR2RGB)
            feat = self._extractor([rgb])[0].cpu().numpy()
            return feat.astype(np.float32)
        return color_histogram_embedding(person_crop)


def color_histogram_embedding(img: np.ndarray) -> np.ndarray:
    """768-d HSV histogram of the head/shoulders, upper body and lower body
    (fallback body match when OSNet isn't installed)."""
    import cv2

    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, w = hsv.shape[:2]
    # Middle 70% of the width: less background at the sides of the box.
    hsv = hsv[:, int(w * 0.15): max(int(w * 0.85), int(w * 0.15) + 1)]
    parts = [hsv[: int(h * 0.25)], hsv[int(h * 0.25): int(h * 0.58)], hsv[int(h * 0.58):]]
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
