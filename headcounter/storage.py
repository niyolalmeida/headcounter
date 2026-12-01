"""Where each event's files live on disk.

    <EVENTS_ROOT>/<event>/People/GUEST_001/photos/GUEST_001_<camera>.jpg
                                          /metadata.json
                         /People/GUEST_002/...
                         /Review/review_<n>.jpg     (uncertain matches waiting for review)

EVENTS_ROOT defaults to an "events" folder next to PHOTO_ROOT (for example
C:\\headcounter\\data\\events on Windows, /var/lib/headcounter/events on
Ubuntu). A person folder is created only when a person is confirmed. Every
file is written to a temporary name first and then renamed, so a power cut
never leaves a half-written photo or metadata file.

The database (PostgreSQL) is the source of truth; metadata.json is a copy
of the person's record kept next to their photos.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

PERSON_ID_RE = re.compile(r"^GUEST_[0-9]{3,9}$")


def events_root(settings) -> Path:
    explicit = os.environ.get("EVENTS_ROOT")
    if explicit:
        return Path(explicit)
    return Path(settings.photo_root).parent / "events"


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", text).strip("-") or "camera"


def display_code(person_id: str) -> str:
    """GUEST_001 -> G-0001: the short guest code shown on the website. Codes
    start again in every event; the guest ID underneath stays event-scoped."""
    m = re.fullmatch(r"GUEST_0*([0-9]+)", person_id or "")
    return f"G-{int(m.group(1)):04d}" if m else (person_id or "")


def zone_key(zone: str) -> str:
    """'Main hall' -> 'MAIN-HALL': the zone part of a photo file name."""
    return safe_name((zone or "").strip()).upper()[:32] or "CAMERA"


def write_bytes_new(path: Path, data: bytes) -> bool:
    """Write a new file atomically, never replacing an existing one. Returns
    False (and writes nothing) if the name is already taken."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.link(tmp, path)  # fails if the name exists: nothing is overwritten
        except FileExistsError:
            return False
        except OSError:
            # File systems without hard links: fall back to an exclusive create.
            try:
                with open(path, "xb") as out:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
            except FileExistsError:
                return False
        return True
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


class EventStorage:
    def __init__(self, root: str | Path, event_slug: str):
        self.root = Path(root)
        self.event_slug = event_slug
        self.event_dir = self.root / safe_name(event_slug)
        self.people_dir = self.event_dir / "People"
        self.review_dir = self.event_dir / "Review"

    def person_dir(self, person_id: str) -> Path:
        if not PERSON_ID_RE.match(person_id):
            raise ValueError(f"bad person id {person_id!r}")
        return self.people_dir / person_id

    def photos_dir(self, person_id: str) -> Path:
        return self.person_dir(person_id) / "photos"

    def photo_path(self, person_id: str, camera_id: str, slot: int = 1) -> Path:
        """People/GUEST_001/photos/GUEST_001_<camera>.jpg (snapshot 1), then
        GUEST_001_<camera>_2.jpg, _3.jpg ... for the other snapshots."""
        suffix = "" if slot <= 1 else f"_{int(slot)}"
        return self.photos_dir(person_id) / f"{person_id}_{safe_name(camera_id)}{suffix}.jpg"

    def zone_photo_path(self, person_id: str, zone: str, index: int) -> Path:
        """People/GUEST_001/photos/G-0001_ENTRY_01.jpg: several photos per
        guest per zone, all in the guest's one folder."""
        return self.photos_dir(person_id) / f"{display_code(person_id)}_{zone_key(zone)}_{int(index):02d}.jpg"

    def review_path(self, review_id: int) -> Path:
        return self.review_dir / f"review_{int(review_id)}.jpg"

    def ensure_person(self, person_id: str) -> Path:
        d = self.person_dir(person_id)
        (d / "photos").mkdir(parents=True, exist_ok=True)
        return d

    def write_metadata(self, person_id: str, data: dict) -> None:
        body = json.dumps(data, indent=2, sort_keys=False, default=str).encode("utf-8")
        write_bytes_atomic(self.person_dir(person_id) / "metadata.json", body)

    def read_metadata(self, person_id: str) -> dict | None:
        try:
            return json.loads((self.person_dir(person_id) / "metadata.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def list_files(self, person_id: str) -> list[dict]:
        d = self.person_dir(person_id)
        if not d.is_dir():
            return []
        out = []
        for folder in (d, d / "photos"):
            if not folder.is_dir():
                continue
            for f in sorted(folder.iterdir()):
                if f.is_file() and not f.name.startswith("."):
                    st = f.stat()
                    rel = f.name if folder == d else f"photos/{f.name}"
                    out.append({"name": f.name, "path": rel, "size": st.st_size, "modified": st.st_mtime})
        return out

    def file_path(self, person_id: str, name: str) -> Path | None:
        """A file inside a person's folder, or None (no path tricks)."""
        if "/" in name or "\\" in name or name.startswith("."):
            return None
        for folder in (self.photos_dir(person_id), self.person_dir(person_id)):
            p = folder / name
            if p.is_file():
                return p
        return None

    def remove_person(self, person_id: str) -> None:
        shutil.rmtree(self.person_dir(person_id), ignore_errors=True)

    def move_photo(self, src: Path, person_id: str, camera_id: str, slot: int = 1) -> Path:
        dest = self.photo_path(person_id, camera_id, slot)
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dest)
        return dest


def migrate_legacy_photos(db, root: str | Path) -> int:
    """Move photos saved by older versions (<PHOTO_ROOT>/<event>/<P-0001>/<camera>.jpg)
    into the People folders, and update their database rows. Safe to repeat."""
    rows = db.execute(
        """SELECT e.slug, ph.event_id, ph.person_id, ph.camera_id, ph.path
           FROM photos ph JOIN events e ON e.id = ph.event_id""",
        fetch="all",
    )
    moved = 0
    for slug, event_id, pid, cam, path in rows:
        store = EventStorage(root, slug)
        try:
            dest = store.photo_path(pid, cam)
        except ValueError:
            continue
        if Path(path) == dest:
            continue
        src = Path(path)
        if src.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            moved += 1
            parent = src.parent
            try:
                if not any(parent.iterdir()):
                    parent.rmdir()
            except OSError:
                pass
        if dest.is_file():
            db.execute(
                "UPDATE photos SET path = %s WHERE event_id = %s AND person_id = %s AND camera_id = %s",
                (str(dest), event_id, pid, cam),
            )
        else:
            db.execute("DELETE FROM photos WHERE event_id = %s AND person_id = %s AND camera_id = %s", (event_id, pid, cam))
    # Folders of the old 000001 layout: their photos have moved, and their
    # metadata.json is rewritten in the new GUEST_001 folder.
    renamed = set()
    for (slug,) in db.execute("SELECT slug FROM events", fetch="all"):
        people = EventStorage(root, slug).people_dir
        if not people.is_dir():
            continue
        for d in people.iterdir():
            if d.is_dir() and re.fullmatch(r"[0-9]{6}", d.name):
                (d / "metadata.json").unlink(missing_ok=True)
                try:
                    d.rmdir()
                except OSError:
                    log.warning("old folder %s still holds files; left in place", d)
                renamed.add(slug)
    for slug in renamed:
        _rewrite_metadata(db, root, slug)
    if moved:
        log.info("moved %d photos into the People folders", moved)
    return moved


def _rewrite_metadata(db, root, slug: str) -> None:
    from .db import person_details
    from .pipeline import metadata_document

    row = db.execute("SELECT id, name FROM events WHERE slug = %s", (slug,), fetch="one")
    if not row:
        return
    store = EventStorage(root, slug)
    for pid, info in person_details(db, row[0]).items():
        try:
            store.ensure_person(pid)
            store.write_metadata(pid, metadata_document(info, slug, row[1]))
        except (OSError, ValueError) as exc:
            log.warning("metadata for %s not written: %s", pid, exc)
