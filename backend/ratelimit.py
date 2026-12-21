"""Sliding-window rate limiter (Redis sorted set, with an in-memory fallback)."""
import threading
import time
import uuid
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from .config import settings
from .redis_client import get_redis

_mem: dict[str, deque] = defaultdict(deque)
_mutex = threading.Lock()


def allow(key: str, limit: int, window_seconds: int) -> bool:
    now = time.time()
    client = get_redis()
    if client is not None:
        try:
            rkey = f"tf:rl:{key}"
            pipe = client.pipeline()
            pipe.zremrangebyscore(rkey, 0, now - window_seconds)
            pipe.zadd(rkey, {f"{now}:{uuid.uuid4().hex[:8]}": now})
            pipe.zcard(rkey)
            pipe.expire(rkey, window_seconds + 1)
            count = pipe.execute()[2]
            return count <= limit
        except Exception:  # noqa: BLE001
            pass
    with _mutex:
        window = _mem[key]
        while window and window[0] <= now - window_seconds:
            window.popleft()
        window.append(now)
        return len(window) <= limit


def rate_limit(name: str, limit: int, window_seconds: int):
    """FastAPI dependency factory. Keyed by client IP."""

    def dependency(request: Request):
        if not settings.RATE_LIMIT_ENABLED:
            return
        ip = request.client.host if request.client else "unknown"
        if not allow(f"{name}:{ip}", limit, window_seconds):
            raise HTTPException(status_code=429, detail="Too many requests. Please slow down.")

    return dependency
