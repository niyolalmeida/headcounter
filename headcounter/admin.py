"""Small admin commands that work the same on Windows and Ubuntu.

    python -m headcounter.admin reset-password [--password NEW] [--default] [--env .env] [--restart]

Sets DASHBOARD_PASSWORD in the .env file, and the same password on the admin
account in the database when DATABASE_URL is in that file. With no
--password, a new password is generated. --default sets it back to admin
(the fresh-install login). Sign-in uses the database. The processor and the
dashboard both derive their private link token from the .env password, so
both must be restarted afterwards (--restart does it on Ubuntu; on Windows
`hc reset-password` restarts them).
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .config import DEFAULT_DASHBOARD_PASSWORD, DEFAULT_DASHBOARD_USER

SERVICES = ("headcounter-dashboard", "headcounter-processor")


def new_password() -> str:
    # Easy to read out loud and type: no 0/O or 1/l confusion.
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3))


def set_env_value(path: Path, key: str, value: str) -> None:
    """Replace (or add) KEY=value in an env file, keeping everything else."""
    if any(ch in value for ch in "\r\n"):
        raise ValueError("value may not contain line breaks")
    text = ""
    if path.exists():
        with open(path, encoding="utf-8-sig", newline="") as fh:  # keep Windows line endings
            text = fh.read()
    newline = "\r\n" if "\r\n" in text else "\n"
    line = f"{key}={value}"
    pattern = re.compile(rf"^[ \t]*{re.escape(key)}[ \t]*=[^\r\n]*", re.M)
    if pattern.search(text):
        text = pattern.sub(lambda _m: line, text)
    else:
        if text and not text.endswith(("\n", "\r\n")):
            text += newline
        text += line + newline
    # Write atomically, keeping the file's permissions (it holds passwords).
    fd, tmp = tempfile.mkstemp(dir=path.parent if str(path.parent) else ".", prefix=".env.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if path.exists():
            shutil.copymode(path, tmp)
            if hasattr(os, "chown"):
                st = path.stat()
                try:
                    os.chown(tmp, st.st_uid, st.st_gid)
                except PermissionError:
                    pass
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def env_value(path: Path, key: str) -> str:
    if not path.exists():
        return ""
    prefix = f"{key}="
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if stripped.startswith(prefix):
            value = stripped.split("=", 1)[1].strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value
    return ""


def update_stored_password(env_path: Path, username: str, password: str) -> str:
    """Write the login hash when this env file names a database.

    Returns 'updated', 'no-url', or 'unreachable'.
    """
    url = env_value(env_path, "DATABASE_URL")
    if not url:
        return "no-url"
    try:
        import psycopg

        from .auth import set_password
        from .db import SCHEMA_FILE, Database

        with psycopg.connect(url, autocommit=True, connect_timeout=3) as conn:
            conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        set_password(Database(url, retries=1), username, password)
    except Exception as exc:  # noqa: BLE001
        print(f"Could not update the login in the database ({exc}).", file=sys.stderr)
        return "unreachable"
    return "updated"


def restart_services() -> bool:
    if not shutil.which("systemctl"):
        return False
    result = subprocess.run(["systemctl", "restart", *SERVICES], check=False)
    return result.returncode == 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m headcounter.admin")
    sub = parser.add_subparsers(dest="command", required=True)
    rp = sub.add_parser("reset-password", help="set a new dashboard password")
    rp.add_argument("--password", help="the new password (default: generate one)")
    rp.add_argument(
        "--default",
        action="store_true",
        help=f'set the password back to "{DEFAULT_DASHBOARD_PASSWORD}"',
    )
    rp.add_argument("--env", default=".env", help="path of the .env file (default: .env)")
    rp.add_argument("--restart", action="store_true", help="restart the services (Ubuntu/systemd)")
    args = parser.parse_args(argv)

    if args.command == "reset-password":
        env = Path(args.env)
        if not env.exists():
            print(f"Can't find {env.resolve()}. Run this in the Headcounter folder.", file=sys.stderr)
            return 1
        if args.default and args.password:
            print("Use either --default or --password, not both.", file=sys.stderr)
            return 1
        password = DEFAULT_DASHBOARD_PASSWORD if args.default else (args.password or new_password())
        # The fresh-install password is shorter than the usual minimum.
        if password != DEFAULT_DASHBOARD_PASSWORD and len(password) < 6:
            print("Choose a password of at least 6 characters.", file=sys.stderr)
            return 1
        set_env_value(env, "DASHBOARD_PASSWORD", password)
        user = DEFAULT_DASHBOARD_USER
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            if line.strip().startswith("DASHBOARD_USER="):
                user = line.split("=", 1)[1].strip() or user
        print("Dashboard password changed.")
        print(f"  User name: {user}")
        print(f"  Password:  {password}")
        stored = update_stored_password(env, user, password)
        if stored == "updated":
            print("Login password updated in the database. Sign in on the login page.")
            print("Restart both services so the camera processor's private link uses the new password.")
        elif stored == "no-url":
            print("No DATABASE_URL in this file, so the database login was not changed.")
            print("If no account exists yet, the dashboard creates this admin the first time it starts.")
        else:
            print("The .env file was updated, but the database login was not.")
            return 1
        if args.restart:
            if restart_services():
                print("Services restarted. Log in again at http://<this computer>:8000")
            else:
                print("Could not restart the services. Restart them yourself so the new password is used.")
        else:
            print("Restart Headcounter so the new password is used.")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
