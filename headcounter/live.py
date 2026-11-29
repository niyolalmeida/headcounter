"""Live numbers in Redis, read by the dashboard.

Redis is optional: leave REDIS_URL empty (the default on Windows) and the
dashboard reads the counts from PostgreSQL instead, a few seconds behind.
Where used, Redis runs with append-only persistence, but it is only a fast cache: the source of truth after a power cut is PostgreSQL.
If Redis is down the counter keeps working and the dashboard falls back to
the database."""

from __future__ import annotations

import json
import logging
import time

log = logging.getLogger(__name__)


def live_key(event_slug: str) -> str:
    return f"headcounter:{event_slug}:live"


def channel(event_slug: str) -> str:
    return f"headcounter:{event_slug}:updates"


class LivePublisher:
    def __init__(self, redis_url: str, event_slug: str):
        self.event_slug = event_slug
        self._url = redis_url
        self._client = None
        self._next_retry = 0.0

    def _redis(self):
        if not self._url:
            return None  # Redis not configured (e.g. on Windows): DB only
        if self._client is None and time.time() >= self._next_retry:
            try:
                import redis

                self._client = redis.Redis.from_url(self._url, socket_timeout=1, socket_connect_timeout=1)
                self._client.ping()
            except Exception as exc:  # noqa: BLE001
                log.warning("redis unavailable: %s", exc)
                self._client = None
                self._next_retry = time.time() + 10
        return self._client

    def publish(self, snapshot: dict) -> None:
        r = self._redis()
        if r is None:
            return
        try:
            payload = json.dumps(snapshot)
            r.set(live_key(self.event_slug), payload)
            r.publish(channel(self.event_slug), payload)
        except Exception as exc:  # noqa: BLE001
            log.warning("redis publish failed: %s", exc)
            self._client = None
