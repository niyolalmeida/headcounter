"""Deletes guest photos and data older than RETENTION_DAYS (default 21).

Removes, for every guest last seen before the cutoff: their photo folder,
face/outfit embeddings, sightings and photo records. Events with nothing
left are removed too. Photo folders on disk that the database doesn't know
about (e.g. from --dry-run tests) are removed by file age.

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


def sweep_disk(photo_root: str | Path, cutoff: float, dry_run: bool = False) -> int:
    """Remove person folders whose newest photo is older than `cutoff`."""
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


def purge_database(db, photo_root: str | Path, retention_days: int, dry_run: bool = False) -> int:
    rows = db.execute(
        """SELECT e.slug, p.event_id, p.id FROM persons p JOIN events e ON e.id = p.event_id
           WHERE p.last_seen < now() - make_interval(days => %s)""",
        (retention_days,),
        fetch="all",
    )
    for slug, _, pid in rows:
        if not dry_run:
            shutil.rmtree(Path(photo_root) / slug / pid, ignore_errors=True)
    if not dry_run:
        db.execute("DELETE FROM detection_events WHERE at < now() - make_interval(days => %s)", (retention_days,))
    if not dry_run and rows:
        # ON DELETE CASCADE removes embeddings, sightings and photo rows.
        db.execute("DELETE FROM persons WHERE last_seen < now() - make_interval(days => %s)", (retention_days,))
        db.execute(
            """DELETE FROM events e WHERE e.started_at < now() - make_interval(days => %s)
               AND NOT EXISTS (SELECT 1 FROM persons p WHERE p.event_id = e.id)""",
            (retention_days,),
        )
    return len(rows)


def main() -> None:
    from .config import Settings, load_env_file

    load_env_file()
    ap = argparse.ArgumentParser(description="Delete data older than the retention period")
    ap.add_argument("--dry-run", action="store_true", help="show what would be deleted")
    ap.add_argument("--no-db", action="store_true", help="only clean the photo folder")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = Settings()
    n_db = 0
    if not args.no_db:
        from .db import Database

        n_db = purge_database(Database(s.database_url), s.photo_root, s.retention_days, args.dry_run)
    n_disk = sweep_disk(s.photo_root, time.time() - s.retention_days * 86400, args.dry_run)
    verb = "would delete" if args.dry_run else "deleted"
    log.info("%s %d guests from the database and %d leftover photo folders (older than %d days)", verb, n_db, n_disk, s.retention_days)


if __name__ == "__main__":
    main()
