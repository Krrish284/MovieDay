"""Cache-aside helper: look in the cache, fall back to the database, then fill the cache.

PostgreSQL stays the source of truth; Redis (or process memory) only makes reads cheaper.
Seat availability is deliberately NOT cached: it must be exact.
"""
import json
import threading
import time
from typing import Callable

from .redis_client import get_redis

_memory: dict[str, tuple[float, str]] = {}
_mutex = threading.Lock()
PREFIX = "tf:cache:"


def get_or_set(key: str, ttl: int, loader: Callable[[], object]):
    full = PREFIX + key
    client = get_redis()
    if client is not None:
        try:
            cached = client.get(full)
            if cached is not None:
                return json.loads(cached)
            value = loader()
            client.set(full, json.dumps(value, default=str), ex=ttl)
            return value
        except Exception:  # noqa: BLE001 - cache problems must never break a request
            return loader()
    now = time.time()
    with _mutex:
        hit = _memory.get(full)
        if hit and hit[0] > now:
            return json.loads(hit[1])
    value = loader()
    with _mutex:
        _memory[full] = (now + ttl, json.dumps(value, default=str))
    return value


def invalidate(prefix: str) -> None:
    full = PREFIX + prefix
    with _mutex:
        for key in [k for k in _memory if k.startswith(full)]:
            del _memory[key]
    client = get_redis()
    if client is not None:
        try:
            for key in client.scan_iter(match=full + "*", count=200):
                client.delete(key)
        except Exception:  # noqa: BLE001
            pass
