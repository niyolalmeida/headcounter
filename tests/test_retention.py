import os
import time

from headcounter.retention import sweep_disk


def test_sweep_removes_only_old_person_folders(tmp_path):
    old = tmp_path / "ev" / "P-0001"
    new = tmp_path / "ev" / "P-0002"
    for d in (old, new):
        d.mkdir(parents=True)
        (d / "cam1.jpg").write_bytes(b"x")
    past = time.time() - 30 * 86400
    os.utime(old / "cam1.jpg", (past, past))

    assert sweep_disk(tmp_path, time.time() - 21 * 86400, dry_run=True) == 1
    assert old.exists()
    assert sweep_disk(tmp_path, time.time() - 21 * 86400) == 1
    assert not old.exists() and new.exists()
