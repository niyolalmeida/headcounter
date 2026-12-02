"""Pretrained AI models. No training is needed.

* Person detection: Ultralytics YOLO11 (COCO-pretrained; class 0 = person).
* Tracking inside each camera: ByteTrack.

Graphics cards (DEVICE setting):
* NVIDIA: DEVICE=cuda:0. PyTorch + CUDA, Ultralytics' built-in ByteTrack.
* AMD or Intel on Windows: DEVICE=directml. YOLO11 is exported once to
  ONNX and run with ONNX Runtime's DirectML provider (any DirectX 12 card,
  e.g. Radeon RX 570); tracking uses supervision's ByteTrack.
* No usable GPU: DEVICE=cpu.

No face recognition is used. Body re-identification: OSNet (network in
osnet.py, plain PyTorch, trained weights file in the models folder),
otherwise colour histograms of the head, upper and lower body (much weaker,
but it keeps the system working).

Heavy libraries are imported lazily so tests and tools run without a GPU.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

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

    def forget(self, camera_id: str) -> None:
        """Drop one camera's model and tracker state (its event ended)."""
        self._models.pop(camera_id, None)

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

    def forget(self, camera_id: str) -> None:
        """Drop one camera's tracker state (its event ended)."""
        self._trackers.pop(camera_id, None)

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
REID_DEFAULTS = {"osnet": (0.70, 0.55), "color": (0.84, 0.72)}


def find_osnet_weights(explicit: str = "", models_dir: str = "models") -> str:
    """The OSNet weights file to use: OSNET_WEIGHTS if that file exists,
    otherwise any OSNet .pth file in the models folder (the file names from
    the torchreid model zoo are long, e.g.
    osnet_x1_0_msmt17_256x128_amsgrad_ep150_..._flip.pth). MSMT17-trained
    and full-size (x1_0) weights are preferred. "" if none."""
    if explicit and Path(explicit).is_file():
        return explicit
    dirs = []
    for d in (Path(explicit).parent if explicit else None, Path(models_dir) if models_dir else None, Path("models")):
        if d is not None and d.is_dir() and d.resolve() not in [x.resolve() for x in dirs]:
            dirs.append(d)
    found = [f for d in dirs for f in d.iterdir()
             if f.is_file() and "osnet" in f.name.lower() and f.name.lower().endswith((".pth", ".pth.tar", ".pt"))
             and "ain" not in f.name.lower().replace("train", "")]
    if not found:
        return ""
    found.sort(key=lambda f: ("msmt" in f.name.lower(), "x1_0" in f.name.lower(), f.stat().st_size), reverse=True)
    return str(found[0])


class OutfitEmbedder:
    """Body-appearance re-identification vector for one person crop.

    OSNet when its weights file is found (and PyTorch is installed, which it
    is with the person detector); otherwise the colour fallback. `kind` says
    which ("osnet" or "color") and `why` explains a fallback."""

    MEAN = np.array([0.485, 0.456, 0.406], np.float32)
    STD = np.array([0.229, 0.224, 0.225], np.float32)

    def __init__(self, device: str, weights: str = "", models_dir: str = "models"):
        self._model = None
        self._torch = None
        self.kind = "color"
        self.weights = ""
        self.why = ""
        path = find_osnet_weights(weights, models_dir)
        if not path:
            self.why = (f"no OSNet weights file found (OSNET_WEIGHTS={weights or 'not set'}, models folder "
                        f"{models_dir}); put osnet_x1_0_msmt17.pth in the models folder")
            log.warning("OSNet unavailable: %s. Using colour-histogram body matching (much less accurate)", self.why)
            return
        try:
            import torch

            from . import osnet

            self._device = device if device.startswith("cuda") and torch.cuda.is_available() else "cpu"
            self._model = osnet.load(path, device=self._device)  # AMD/DirectML: OSNet runs on the CPU
            self._torch = torch
            self.kind, self.weights = "osnet", path
            log.info("person re-identification: OSNet (%s) from %s on %s", osnet.arch_from_filename(Path(path).name),
                     path, self._device)
        except Exception as exc:  # noqa: BLE001
            self._model = None
            self.why = f"could not load OSNet from {path}: {exc}"
            log.warning("OSNet unavailable: %s. Using colour-histogram body matching (much less accurate)", self.why)

    def __call__(self, person_crop: np.ndarray) -> np.ndarray:
        if self._model is None:
            return color_histogram_embedding(person_crop)
        import cv2

        rgb = cv2.cvtColor(cv2.resize(person_crop, (128, 256), interpolation=cv2.INTER_LINEAR), cv2.COLOR_BGR2RGB)
        x = (rgb.astype(np.float32) / 255.0 - self.MEAN) / self.STD
        t = self._torch.from_numpy(np.ascontiguousarray(x.transpose(2, 0, 1)[None])).to(self._device)
        with self._torch.no_grad():
            feat = self._model(t)[0].cpu().numpy()
        return feat.astype(np.float32)


GREY_BINS, HUE_BINS, SAT_BINS, VAL_BINS = 8, 12, 3, 3
_PART_SIZE = GREY_BINS + HUE_BINS * SAT_BINS * VAL_BINS


def _soft(values: np.ndarray, bins: int, circular: bool = False):
    """Soft binning: each value is shared between its two nearest bins, so a
    slightly different exposure moves weight gradually instead of jumping
    to another bin. Returns (low bin, high bin, weight of the high bin)."""
    x = values * bins - 0.5
    lo = np.floor(x).astype(np.int64)
    frac = (x - lo).astype(np.float32)
    hi = lo + 1
    if circular:
        return lo % bins, hi % bins, frac
    return np.clip(lo, 0, bins - 1), np.clip(hi, 0, bins - 1), frac


def _part_histogram(hsv: np.ndarray) -> np.ndarray:
    h = hsv[..., 0].ravel().astype(np.float32) / 180.0
    s = hsv[..., 1].ravel().astype(np.float32) / 255.0
    v = hsv[..., 2].ravel().astype(np.float32) / 255.0
    # Whites, greys and blacks have no meaningful hue (a white shirt's "hue"
    # is camera noise): they go to brightness-only bins. Clear colours go to
    # hue x saturation x brightness bins. In between is shared.
    chroma = np.clip((s * v - 0.08) / 0.12, 0.0, 1.0)
    out = np.zeros(_PART_SIZE, np.float32)
    g0, g1, gf = _soft(v, GREY_BINS)
    grey = 1.0 - chroma
    out[:GREY_BINS] += np.bincount(g0, grey * (1 - gf), GREY_BINS) + np.bincount(g1, grey * gf, GREY_BINS)
    h0, h1, hf = _soft(h, HUE_BINS, circular=True)
    s0, s1, sf = _soft(np.clip((s - 0.15) / 0.85, 0.0, 0.999), SAT_BINS)
    v0, v1, vf = _soft(v, VAL_BINS)
    n = HUE_BINS * SAT_BINS * VAL_BINS
    colour = np.zeros(n, np.float32)
    for hb, hw in ((h0, 1 - hf), (h1, hf)):
        for sb, sw in ((s0, 1 - sf), (s1, sf)):
            for vb, vw in ((v0, 1 - vf), (v1, vf)):
                idx = (hb * SAT_BINS + sb) * VAL_BINS + vb
                colour += np.bincount(idx, chroma * hw * sw * vw, n).astype(np.float32)
    out[GREY_BINS:] = colour
    return out


def color_histogram_embedding(img: np.ndarray) -> np.ndarray:
    """Colour description of the head/shoulders, upper body and lower body
    (fallback body match when OSNet isn't installed). Greys and whites are
    described by brightness only, colours by hue/saturation/brightness, with
    soft bins, so the same outfit under slightly different light stays close."""
    import cv2

    h, w = img.shape[:2]
    if h > 128:  # same detail whether the person is near or far
        img = cv2.resize(img, (max(1, round(w * 128 / h)), 128), interpolation=cv2.INTER_AREA)
        h = 128
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    cuts = [0, int(h * 0.25), int(h * 0.58), h]
    feats = []
    for a, b in zip(cuts, cuts[1:]):
        part = hsv[a:b]
        if part.size == 0:
            feats.append(np.zeros(_PART_SIZE, np.float32))
            continue
        hist = _part_histogram(part)
        feats.append(np.sqrt(hist / max(1e-6, float(hist.sum()))).astype(np.float32))  # Hellinger
    v = np.concatenate(feats)
    n = np.linalg.norm(v)
    return v / n if n else v
