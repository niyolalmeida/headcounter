"""Deletes guest photos and data older than RETENTION_DAYS (default 21).

Removes, for every guest last seen before the cutoff: their People folder,
appearance vectors, sightings, photo records and track records, plus old
activity events and review items. Events with nothing left are removed too.
Folders on disk that the database doesn't know about (e.g. from --dry-run
tests, or older versions' photo folders) are removed by file age.

Run once:            python -m headcounter.retention
Preview only:        python -m headcounter.retention --dry-run
Scheduled nightly by deploy/systemd/headcounter-retention.timer.
"""

from __future__ import annotations

import argparse
import logging
import shutil
import time
from pathlib import Path

log = logging.getLogger("headcounter.retention")


def _old_dirs(parent: Path, cutoff: float):
    for d in parent.iterdir():
        if not d.is_dir():
            continue
        files = [f for f in d.rglob("*") if f.is_file()]
        newest = max((f.stat().st_mtime for f in files), default=d.stat().st_mtime)
        if newest < cutoff:
            yield d


def sweep_events(events_dir: str | Path, cutoff: float, dry_run: bool = False,
                 cutoffs: dict[str, float] | None = None) -> int:
    """Remove People folders (and review photos) older than `cutoff`, or than
    the event's own cutoff in `cutoffs` (event folder name -> time)."""
    root = Path(events_dir)
    removed = 0
    if not root.exists():
        return 0
    for event_dir in [d for d in root.iterdir() if d.is_dir()]:
        event_cutoff = (cutoffs or {}).get(event_dir.name, cutoff)
        people = event_dir / "People"
        if people.is_dir():
            for d in list(_old_dirs(people, event_cutoff)):
                removed += 1
                if not dry_run:
                    shutil.rmtree(d, ignore_errors=True)
        review = event_dir / "Review"
        if review.is_dir() and not dry_run:
            for f in review.glob("*.jpg"):
                if f.stat().st_mtime < event_cutoff:
                    f.unlink(missing_ok=True)
        if not dry_run:
            for d in (people, review, event_dir):
                try:
                    if d.is_dir() and not any(d.iterdir()):
                        d.rmdir()
                except OSError:
                    pass
    return removed


def sweep_disk(photo_root: str | Path, cutoff: float, dry_run: bool = False) -> int:
    """Older versions' photo folders (<PHOTO_ROOT>/<event>/<person>): remove
    person folders whose newest photo is older than `cutoff`."""
    root = Path(photo_root)
    removed = 0
    if not root.exists():
        return 0
    for event_dir in root.iterdir():
        if not event_dir.is_dir():
            continue
        for person_dir in event_dir.iterdir():
            if not person_dir.is_dir():
                continue
            files = list(person_dir.glob("*"))
            newest = max((f.stat().st_mtime for f in files), default=person_dir.stat().st_mtime)
            if newest < cutoff:
                removed += 1
                if not dry_run:
                    shutil.rmtree(person_dir, ignore_errors=True)
        if not dry_run and not any(event_dir.iterdir()):
            event_dir.rmdir()
    return removed


def purge_database(db, events_dir: str | Path, retention_days: int, dry_run: bool = False) -> int:
    rows = db.execute(
        """SELECT e.slug, p.event_id, p.id FROM persons p JOIN events e ON e.id = p.event_id
           WHERE p.last_seen < now() - make_interval(days => COALESCE(e.retention_days, %s))""",
        (retention_days,),
        fetch="all",
    )
    from .storage import EventStorage

    for slug, _, pid in rows:
        if not dry_run:
            try:
                EventStorage(events_dir, slug).remove_person(pid)
            except ValueError:
                pass
    if not dry_run:
        db.execute("DELETE FROM detection_events WHERE at < now() - make_interval(days => %s)", (retention_days,))
        old = db.execute(
            "SELECT photo_path FROM identity_matches WHERE created_at < now() - make_interval(days => %s) AND photo_path IS NOT NULL",
            (retention_days,), fetch="all",
        )
        for (path,) in old:
            Path(path).unlink(missing_ok=True)
        db.execute("DELETE FROM identity_matches WHERE created_at < now() - make_interval(days => %s)", (retention_days,))
        db.execute("DELETE FROM camera_tracks WHERE last_seen < now() - make_interval(days => %s)", (retention_days,))
    if not dry_run and rows:
        # ON DELETE CASCADE removes embeddings, sightings and photo rows.
        # Each event may keep photos for its own number of days (Event Settings).
        db.execute("""DELETE FROM persons p USING events e WHERE e.id = p.event_id
                      AND p.last_seen < now() - make_interval(days => COALESCE(e.retention_days, %s))""", (retention_days,))
        removed = db.execute(
            """DELETE FROM events e WHERE e.started_at < now() - make_interval(days => %s)
               AND NOT EXISTS (SELECT 1 FROM persons p WHERE p.event_id = e.id)
               AND e.status <> 'running' AND coalesce(e.phase, '') NOT IN ('scheduled', 'starting', 'live', 'ending')
               AND (e.ends_at IS NULL OR e.ends_at < now() - make_interval(days => %s))
               RETURNING e.slug""",
            (retention_days, retention_days), fetch="all",
        ) or []
        for (slug,) in removed:  # the event's cover photo goes with it
            shutil.rmtree(EventStorage(events_dir, slug).event_dir / "Cover", ignore_errors=True)
    return len(rows)


def main() -> None:
    from .config import Settings, load_env_file
    from .storage import events_root

    load_env_file()
    ap = argparse.ArgumentParser(description="Delete data older than the retention period")
    ap.add_argument("--dry-run", action="store_true", help="show what would be deleted")
    ap.add_argument("--no-db", action="store_true", help="only clean the photo folder")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = Settings()
    n_db = 0
    cutoffs: dict[str, float] = {}
    if not args.no_db:
        from .db import Database
        from .storage import safe_name

        database = Database(s.database_url)
        n_db = purge_database(database, events_root(s), s.retention_days, args.dry_run)
        for slug, days in database.execute("SELECT slug, retention_days FROM events WHERE retention_days IS NOT NULL",
                                           fetch="all") or []:
            cutoffs[safe_name(slug)] = time.time() - int(days) * 86400
    cutoff = time.time() - s.retention_days * 86400
    n_disk = sweep_events(events_root(s), cutoff, args.dry_run, cutoffs) + sweep_disk(s.photo_root, cutoff, args.dry_run)
    verb = "would delete" if args.dry_run else "deleted"
    log.info("%s %d guests from the database and %d leftover photo folders (older than %d days)", verb, n_db, n_disk, s.retention_days)


if __name__ == "__main__":
    main()
