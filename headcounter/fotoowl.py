"""Foto Owl hand-off.

Foto Owl does not publish an open API that we could confirm, so this module
gives you three ways to connect, from simplest to most automatic:

1. Export folder: every new or improved photo is listed in
   <FOTOOWL_EXPORT_DIR>/<event>/manifest.jsonl. `python -m headcounter.fotoowl
   zip` packs an event's photos into one ZIP for manual upload.
2. Webhook: set FOTOOWL_WEBHOOK_URL and each photo event is POSTed as JSON,
   signed with HMAC-SHA256 (header X-Headcounter-Signature) using
   FOTOOWL_WEBHOOK_SECRET. Point it at Foto Owl if they give you a webhook
   endpoint, or at Zapier/Make/n8n to forward elsewhere.
3. API: once Foto Owl gives you an API key and docs, fill in
   FotoOwlClient.upload_photo() below and set FOTOOWL_API_KEY.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import queue
import threading
import time
import zipfile
from pathlib import Path

log = logging.getLogger(__name__)


class FotoOwlClient:
    """Placeholder until Foto Owl confirms API access and documentation."""

    def __init__(self, api_key: str):
        self.api_key = api_key

    def upload_photo(self, event_slug: str, person_id: str, camera_id: str, path: str) -> None:
        # TODO: implement with Foto Owl's real endpoint once they provide it.
        raise NotImplementedError("Foto Owl API details not available yet")


def sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class FotoOwlExporter:
    def __init__(self, export_dir: str, event_slug: str, webhook_url: str = "", webhook_secret: str = "", api_key: str = ""):
        self.event_slug = event_slug
        self.dir = Path(export_dir) / event_slug
        self.webhook_url = webhook_url
        self.webhook_secret = webhook_secret
        self.client = FotoOwlClient(api_key) if api_key else None
        self._q: queue.Queue = queue.Queue(maxsize=10000)
        self._lock = threading.Lock()
        if webhook_url or self.client:
            threading.Thread(target=self._worker, name="fotoowl", daemon=True).start()

    def on_photo(self, person_id: str, camera_id: str, path: str, score: float) -> None:
        event = {
            "type": "photo.updated",
            "event": self.event_slug,
            "person_id": person_id,
            "camera_id": camera_id,
            "path": path,
            "score": score,
            "at": time.time(),
        }
        self.dir.mkdir(parents=True, exist_ok=True)
        with self._lock, open(self.dir / "manifest.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event) + "\n")
        if self.webhook_url or self.client:
            try:
                self._q.put_nowait(event)
            except queue.Full:
                log.warning("foto owl queue full; dropping event")

    def _worker(self) -> None:
        while True:
            event = self._q.get()
            for attempt in range(5):
                try:
                    if self.webhook_url:
                        self._post(event)
                    if self.client:
                        self.client.upload_photo(event["event"], event["person_id"], event["camera_id"], event["path"])
                    break
                except NotImplementedError:
                    break
                except Exception as exc:  # noqa: BLE001
                    log.warning("foto owl delivery failed (%s), retry %d", exc, attempt + 1)
                    time.sleep(2 ** attempt)

    def _post(self, event: dict) -> None:
        import urllib.request

        body = json.dumps(event).encode()
        req = urllib.request.Request(self.webhook_url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        if self.webhook_secret:
            req.add_header("X-Headcounter-Signature", sign(self.webhook_secret, body))
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 - URL is user config
            if resp.status >= 300:
                raise IOError(f"HTTP {resp.status}")


def zip_event(events_dir: str | Path, event_slug: str, out: str) -> int:
    """Pack the event's People folders (<events>/<event>/People/**) into a ZIP.
    Returns the number of photos."""
    from .storage import EventStorage

    base = EventStorage(events_dir, event_slug).people_dir
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(base.rglob("*.jpg")):
            zf.write(f, f.relative_to(base.parent))
            n += 1
    return n


def main() -> None:
    from .config import Settings, load_env_file

    load_env_file()
    s = Settings()
    ap = argparse.ArgumentParser(description="Foto Owl export tools")
    sub = ap.add_subparsers(dest="cmd", required=True)
    z = sub.add_parser("zip", help="ZIP all photos of an event for upload")
    z.add_argument("--event", default=s.event_slug)
    z.add_argument("--out", default=None)
    args = ap.parse_args()
    out = args.out or f"{args.event}-photos.zip"
    from .storage import events_root

    n = zip_event(events_root(s), args.event, out)
    print(f"wrote {n} photos to {out}")


if __name__ == "__main__":
    main()
