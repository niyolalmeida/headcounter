"""Event cover photos (shown on the Events page and the event header).

Stored apart from guest photos, inside the event's own folder:

    <EVENTS_ROOT>/<event>/Cover/cover-<version>.jpg       (up to 2000 px wide)
    <EVENTS_ROOT>/<event>/Cover/cover-<version>-card.jpg  (960 px, for the cards)

Safety: the browser's file name and extension are never used. The bytes
must start like a JPEG, PNG or WEBP *and* decode as an image (OpenCV); the
picture is then re-encoded as a fresh JPEG, which drops any metadata (GPS,
camera serials) and anything appended to the file. Size and pixel limits
stop oversized uploads. Files are written atomically.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .storage import EventStorage, write_bytes_atomic

log = logging.getLogger(__name__)

MAX_PIXELS = 60_000_000      # 60 MP: refuse decompression bombs
MIN_SIDE = 200
FULL_WIDTH = 2000
CARD_WIDTH = 960
ALLOWED = "JPG, PNG or WEBP"


class CoverError(ValueError):
    pass


def sniff(data: bytes) -> str | None:
    """The real image type from the first bytes (not the file name)."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def cover_dir(events_root, slug: str) -> Path:
    return EventStorage(events_root, slug).event_dir / "Cover"


def _resize(img, width: int):
    import cv2

    h, w = img.shape[:2]
    if w <= width:
        return img
    return cv2.resize(img, (width, max(1, round(h * width / w))), interpolation=cv2.INTER_AREA)


def _jpeg(img, quality: int) -> bytes:
    import cv2

    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality, cv2.IMWRITE_JPEG_OPTIMIZE, 1])
    if not ok:
        raise CoverError("The photo could not be saved. Try another file.")
    return buf.tobytes()


def prepare(data: bytes, max_bytes: int) -> tuple[bytes, bytes, int, int]:
    """Validate an upload and return (full_jpeg, card_jpeg, width, height)."""
    import cv2
    import numpy as np

    if not data:
        raise CoverError("The file is empty. Choose a JPG, PNG or WEBP photo.")
    if len(data) > max_bytes:
        raise CoverError(f"The photo is too large ({len(data) / 1e6:.1f} MB). The limit is {max_bytes / 1e6:.0f} MB.")
    if sniff(data) is None:
        raise CoverError(f"That file isn't a supported photo. Use {ALLOWED}.")
    arr = np.frombuffer(data, dtype=np.uint8)
    # Read the size first (cheap) to refuse huge pixel counts before decoding fully.
    img = cv2.imdecode(arr, cv2.IMREAD_REDUCED_COLOR_8)
    if img is None:
        raise CoverError(f"The photo could not be read. It may be damaged; try another {ALLOWED} file.")
    if img.shape[0] * img.shape[1] * 64 > MAX_PIXELS:
        raise CoverError("The photo has too many pixels (over 60 megapixels). Use a smaller version.")
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)  # also applies the EXIF rotation
    if img is None:
        raise CoverError(f"The photo could not be read. Try another {ALLOWED} file.")
    h, w = img.shape[:2]
    if min(h, w) < MIN_SIDE:
        raise CoverError(f"The photo is too small ({w}×{h}). Use one at least {MIN_SIDE} pixels on each side.")
    return _jpeg(_resize(img, FULL_WIDTH), 88), _jpeg(_resize(img, CARD_WIDTH), 82), w, h


def _pos(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 50.0
    return min(100.0, max(0.0, f)) if f == f else 50.0


def save_cover(db, events_root, slug: str, data: bytes, max_bytes: int, pos_x=50, pos_y=50) -> dict:
    full, card, w, h = prepare(data, max_bytes)
    row = db.execute("SELECT id, cover_file, cover_version FROM events WHERE slug = %s AND deleting_at IS NULL",
                     (slug,), fetch="one")
    if not row:
        raise LookupError(slug)
    eid, old, version = row[0], row[1], int(row[2] or 0) + 1
    folder = cover_dir(events_root, slug)
    name = f"cover-{version}.jpg"
    write_bytes_atomic(folder / name, full)
    write_bytes_atomic(folder / name.replace(".jpg", "-card.jpg"), card)
    db.execute("""UPDATE events SET cover_file = %s, cover_pos_x = %s, cover_pos_y = %s, cover_version = %s
                  WHERE id = %s""", (name, _pos(pos_x), _pos(pos_y), version, eid))
    if old and old != name:
        _remove_files(folder, old)
    log.info("event %s: cover photo saved (%dx%d)", slug, w, h)
    return {"width": w, "height": h, "version": version}


def set_position(db, slug: str, pos_x, pos_y) -> bool:
    row = db.execute("""UPDATE events SET cover_pos_x = %s, cover_pos_y = %s
                        WHERE slug = %s AND cover_file IS NOT NULL AND deleting_at IS NULL RETURNING id""",
                     (_pos(pos_x), _pos(pos_y), slug), fetch="one")
    return bool(row)


def _remove_files(folder: Path, name: str) -> None:
    for n in (name, name.replace(".jpg", "-card.jpg")):
        try:
            (folder / Path(n).name).unlink(missing_ok=True)
        except OSError as exc:
            log.warning("could not remove old cover %s: %s", n, exc)


def remove_cover(db, events_root, slug: str) -> bool:
    row = db.execute("SELECT cover_file FROM events WHERE slug = %s AND deleting_at IS NULL", (slug,), fetch="one")
    if row is None:
        raise LookupError(slug)
    db.execute("UPDATE events SET cover_file = NULL, cover_version = cover_version + 1 WHERE slug = %s", (slug,))
    if row[0]:
        _remove_files(cover_dir(events_root, slug), row[0])
        log.info("event %s: cover photo removed", slug)
    return bool(row[0])


def cover_file(db, events_root, slug: str, size: str = "full") -> Path | None:
    row = db.execute("SELECT cover_file FROM events WHERE slug = %s AND deleting_at IS NULL", (slug,), fetch="one")
    if not row or not row[0]:
        return None
    name = Path(row[0]).name  # never a path from anywhere else
    if size == "card":
        name = name.replace(".jpg", "-card.jpg")
    p = cover_dir(events_root, slug) / name
    return p if p.is_file() else None
