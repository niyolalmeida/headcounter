"""Database backup that works on Windows and Linux.

    python scripts/backup.py

Writes a pg_dump file to BACKUP_DIR (default: data/backups) and deletes
dumps older than BACKUP_KEEP_DAYS (default 7). Copy that folder to an
external drive or cloud storage for extra safety.

Restore:  pg_restore --clean --if-exists -d "<DATABASE_URL>" <file>.dump
"""

import glob
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from headcounter.config import load_env_file  # noqa: E402


def find_pg_dump() -> str:
    exe = shutil.which("pg_dump")
    if exe:
        return exe
    # Windows: the PostgreSQL installer doesn't add itself to PATH.
    hits = sorted(glob.glob(r"C:\Program Files\PostgreSQL\*\bin\pg_dump.exe"))
    if hits:
        return hits[-1]
    sys.exit("pg_dump not found. Is PostgreSQL installed?")


def main() -> None:
    load_env_file()
    url = os.environ.get("DATABASE_URL") or sys.exit("DATABASE_URL not set")
    out_dir = Path(os.environ.get("BACKUP_DIR", "data/backups"))
    keep = int(os.environ.get("BACKUP_KEEP_DAYS", "7"))
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"headcounter_{datetime.now():%Y-%m-%d_%H%M}.dump"
    tmp = out.with_suffix(".tmp")
    subprocess.run([find_pg_dump(), "--format=custom", f"--file={tmp}", url], check=True)
    os.replace(tmp, out)
    cutoff = time.time() - keep * 86400
    for old in out_dir.glob("headcounter_*.dump"):
        if old.stat().st_mtime < cutoff:
            old.unlink()
    print(f"backup written: {out}")


if __name__ == "__main__":
    main()
