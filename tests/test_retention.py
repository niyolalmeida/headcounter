import os
import time

from headcounter.retention import sweep_disk, sweep_events
from headcounter.storage import EventStorage


def _age(path, days):
    past = time.time() - days * 86400
    os.utime(path, (past, past))


def test_sweep_removes_only_old_person_folders(tmp_path):
    disk = EventStorage(tmp_path, "ev")
    for pid in ("GUEST_001", "GUEST_002"):
        disk.ensure_person(pid)
        disk.photo_path(pid, "cam1").write_bytes(b"x")
    _age(disk.photo_path("GUEST_001", "cam1"), 30)
    review = disk.review_path(1)
    review.parent.mkdir(parents=True)
    review.write_bytes(b"x")
    _age(review, 30)

    cutoff = time.time() - 21 * 86400
    assert sweep_events(tmp_path, cutoff, dry_run=True) == 1
    assert disk.person_dir("GUEST_001").exists()
    assert sweep_events(tmp_path, cutoff) == 1
    assert not disk.person_dir("GUEST_001").exists() and disk.person_dir("GUEST_002").exists()
    assert not review.exists()


def test_sweep_old_layout(tmp_path):
    old = tmp_path / "ev" / "P-0001"
    new = tmp_path / "ev" / "P-0002"
    for d in (old, new):
        d.mkdir(parents=True)
        (d / "cam1.jpg").write_bytes(b"x")
    _age(old / "cam1.jpg", 30)
    assert sweep_disk(tmp_path, time.time() - 21 * 86400) == 1
    assert not old.exists() and new.exists()
