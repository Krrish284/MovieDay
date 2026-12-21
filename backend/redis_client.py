"""Shared, lazily created Redis connection. Returns None when Redis is unavailable."""
import logging
import threading
import time

import redis

from .config import settings

log = logging.getLogger("MovieDay.redis")

_client: redis.Redis | None = None
_failed_at = 0.0
_lock = threading.Lock()
RETRY_AFTER = 15.0


def get_redis() -> redis.Redis | None:
    global _client, _failed_at
    if _client is not None:
        return _client
    with _lock:
        if _client is not None:
            return _client
        if time.time() - _failed_at < RETRY_AFTER:
            return None
        try:
            client = redis.Redis.from_url(
                settings.REDIS_URL, socket_connect_timeout=1.0, socket_timeout=2.0, decode_responses=True
            )
            client.ping()
            _client = client
            log.info("Connected to Redis at %s", settings.REDIS_URL)
        except Exception as exc:  # noqa: BLE001
            _failed_at = time.time()
            log.warning("Redis unavailable (%s). Falling back to in-process memory.", exc)
            return None
    return _client


def reset_redis() -> None:
    global _client, _failed_at
    _client = None
    _failed_at = 0.0
