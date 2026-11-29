"""Per-camera colour correction, so the same outfit looks the same on every camera.

Two cameras rarely agree on colour: one hall has warm yellow lights, the
entrance is lit by daylight, one camera's automatic white balance runs blue,
another exposes darker. Body re-identification (OSNet, and even more the
colour-histogram fallback) then sees a white shirt as cream on one camera and
light blue on the other, and treats one guest as two.

Each camera's colour cast and brightness are measured from its WHOLE frame
(grey-world assumption: averaged over a whole scene, colours come out grey),
smoothed over time so a guest in a red dress walking past doesn't change it.
Person crops are corrected with that camera's gains before they are turned
into appearance vectors. Saved photos are never altered.

Pure numpy; no ML imports.
"""

from __future__ import annotations

import threading

import numpy as np

TARGET_LEVEL = 118.0     # average brightness every camera is brought to (0..255)
MIN_WB, MAX_WB = 0.6, 1.6        # limits of the per-channel white balance gains
MIN_GAMMA, MAX_GAMMA = 0.5, 2.0  # limits of the brightness curve
SMOOTHING = 0.15         # weight of a new measurement (exponential moving average)
MEASURE_EVERY = 15       # frames between measurements per camera


def frame_means(image: np.ndarray) -> np.ndarray | None:
    """Mean B, G, R of a frame, ignoring blown-out and near-black pixels
    (lamps, windows, deep shadow say nothing about the camera's colour cast)."""
    if image is None or image.ndim != 3 or image.shape[2] != 3 or image.size == 0:
        return None
    step = max(1, min(image.shape[0], image.shape[1]) // 72)  # ~72 rows: plenty for an average
    small = image[::step, ::step].reshape(-1, 3).astype(np.float32)
    lum = small.mean(axis=1)
    keep = (lum > 16) & (lum < 240)
    if keep.sum() < 50:
        return None
    return small[keep].mean(axis=0)


def correction_for(means: np.ndarray) -> tuple[np.ndarray, float]:
    """White balance gains (B, G, R) and brightness gamma for a camera whose
    frames average `means`.

    White balance brings the three channel averages together (grey world).
    Brightness is then fixed with a curve (out = 255 * (in/255) ** gamma)
    rather than a plain multiplier, so a dark camera's bright clothes are
    lifted without being blown out to white: a cream and a white shirt stay
    different, and the order of light and dark is never changed."""
    m = np.maximum(np.asarray(means, np.float32), 1.0)
    grey = float(m.mean())
    wb = np.clip(grey / m, MIN_WB, MAX_WB).astype(np.float32)
    level = float(np.clip((m * wb).mean(), 2.0, 253.0)) / 255.0
    gamma = float(np.clip(np.log(TARGET_LEVEL / 255.0) / np.log(level), MIN_GAMMA, MAX_GAMMA))
    return wb, gamma


class CameraColour:
    """Running per-camera white balance and exposure correction."""

    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._means: dict[str, np.ndarray] = {}
        self._frames: dict[str, int] = {}
        self._luts: dict[str, np.ndarray | None] = {}
        self._lock = threading.Lock()

    def observe(self, camera_id: str, image: np.ndarray, force: bool = False) -> None:
        """Feed a camera frame (cheap; measures only every MEASURE_EVERY frames)."""
        if not self.enabled:
            return
        n = self._frames.get(camera_id, 0)
        self._frames[camera_id] = n + 1
        if not force and n % MEASURE_EVERY and camera_id in self._means:
            return
        m = frame_means(image)
        if m is None:
            return
        with self._lock:
            old = self._means.get(camera_id)
            self._means[camera_id] = m if old is None else (1 - SMOOTHING) * old + SMOOTHING * m
            self._luts.pop(camera_id, None)

    def correction(self, camera_id: str) -> tuple[np.ndarray, float]:
        """(white balance gains B, G, R; gamma) for this camera; neutral until measured."""
        m = self._means.get(camera_id)
        if m is None or not self.enabled:
            return np.ones(3, np.float32), 1.0
        return correction_for(m)

    def _lut(self, camera_id: str) -> np.ndarray | None:
        with self._lock:
            if camera_id in self._luts:
                return self._luts[camera_id]
            wb, gamma = self.correction(camera_id)
            if np.allclose(wb, 1.0, atol=0.02) and abs(gamma - 1.0) < 0.03:
                lut = None
            else:
                x = np.arange(256, dtype=np.float32)[:, None] * wb[None, :] / 255.0
                lut = np.clip(255.0 * np.power(np.clip(x, 0, 1), gamma) + 0.5, 0, 255).astype(np.uint8)
            self._luts[camera_id] = lut  # 256 x 3: one curve per channel
            return lut

    def correct(self, camera_id: str, crop: np.ndarray) -> np.ndarray:
        """The crop as it would look under neutral, evenly exposed light."""
        if (not self.enabled or crop is None or crop.size == 0 or crop.ndim != 3
                or crop.shape[2] != 3 or camera_id not in self._means):
            return crop
        lut = self._lut(camera_id)
        if lut is None:
            return crop
        out = np.empty_like(crop)
        for c in range(3):
            out[..., c] = lut[crop[..., c], c]
        return out

    def forget(self, camera_id: str) -> None:
        with self._lock:
            self._means.pop(camera_id, None)
            self._frames.pop(camera_id, None)
            self._luts.pop(camera_id, None)

    def describe(self) -> dict[str, dict]:
        """Per-camera correction (white balance gains and gamma), for diagnostics."""
        out = {}
        for cid in list(self._means):
            wb, gamma = self.correction(cid)
            out[cid] = {"white_balance": [round(float(x), 2) for x in wb], "gamma": round(gamma, 2)}
        return out
