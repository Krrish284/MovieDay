"""Temporary seat locks (the 5 minute hold).

Redis gives us a fast, atomic, self-expiring lock. The key idea is that checking and
acquiring happen in ONE indivisible step (a Lua script runs atomically inside Redis), so
two customers can never both believe they got the seat.

Redis is only the fast path. If it is lost, the DATABASE row lock + partial unique index
still prevent double booking (see services/booking.py and models.py).

Backends
  RedisLockStore   production (multi-instance safe)
  MemoryLockStore  single-process fallback when Redis is not installed (e.g. on a laptop)
  NoLockStore      disables the fast path entirely; used by tests to prove the DB alone is safe
"""
import logging
import threading
import time
from abc import ABC, abstractmethod

from .config import settings
from .redis_client import get_redis

log = logging.getLogger("MovieDay.locks")

# KEYS = seat lock keys. ARGV[1] = owner token, ARGV[2] = ttl seconds.
# Returns the list of keys that were already held. Nothing is written unless ALL are free.
_ACQUIRE_LUA = """
local conflicts = {}
for i, key in ipairs(KEYS) do
  if redis.call('EXISTS', key) == 1 then
    conflicts[#conflicts + 1] = key
  end
end
if #conflicts > 0 then
  return conflicts
end
for i, key in ipairs(KEYS) do
  redis.call('SET', key, ARGV[1], 'EX', ARGV[2])
end
return conflicts
"""

# Delete only the keys that still belong to this owner (never someone else's lock).
_RELEASE_LUA = """
local released = 0
for i, key in ipairs(KEYS) do
  if redis.call('GET', key) == ARGV[1] then
    redis.call('DEL', key)
    released = released + 1
  end
end
return released
"""


def seat_key(show_id: int, seat_id: int) -> str:
    return f"tf:lock:{show_id}:{seat_id}"


class LockStore(ABC):
    name = "abstract"

    @abstractmethod
    def acquire_all(self, show_id: int, seat_ids: list[int], token: str, ttl: int) -> list[int]:
        """All-or-nothing. Returns the seat ids that were already locked (empty = success)."""

    @abstractmethod
    def release_all(self, show_id: int, seat_ids: list[int], token: str) -> None: ...

    def healthy(self) -> bool:
        return True


class RedisLockStore(LockStore):
    name = "redis"

    def __init__(self, client):
        self.client = client
        self._acquire = client.register_script(_ACQUIRE_LUA)
        self._release = client.register_script(_RELEASE_LUA)

    def acquire_all(self, show_id, seat_ids, token, ttl):
        keys = [seat_key(show_id, s) for s in seat_ids]
        conflicts = self._acquire(keys=keys, args=[token, ttl])
        prefix = f"tf:lock:{show_id}:"
        return [int(k[len(prefix):]) for k in conflicts]

    def release_all(self, show_id, seat_ids, token):
        keys = [seat_key(show_id, s) for s in seat_ids]
        try:
            self._release(keys=keys, args=[token])
        except Exception as exc:  # noqa: BLE001 - the DB hold expiry is authoritative anyway
            log.warning("Could not release Redis locks: %s", exc)

    def healthy(self):
        try:
            return bool(self.client.ping())
        except Exception:  # noqa: BLE001
            return False


class MemoryLockStore(LockStore):
    name = "memory"

    def __init__(self):
        self._locks: dict[str, tuple[str, float]] = {}
        self._mutex = threading.Lock()

    def acquire_all(self, show_id, seat_ids, token, ttl):
        now = time.monotonic()
        keys = [seat_key(show_id, s) for s in seat_ids]
        with self._mutex:
            conflicts = []
            for seat_id, key in zip(seat_ids, keys):
                held = self._locks.get(key)
                if held and held[1] > now:
                    conflicts.append(seat_id)
            if conflicts:
                return conflicts
            for key in keys:
                self._locks[key] = (token, now + ttl)
            return []

    def release_all(self, show_id, seat_ids, token):
        with self._mutex:
            for seat_id in seat_ids:
                key = seat_key(show_id, seat_id)
                held = self._locks.get(key)
                if held and held[0] == token:
                    del self._locks[key]


class NoLockStore(LockStore):
    name = "none"

    def acquire_all(self, show_id, seat_ids, token, ttl):
        return []

    def release_all(self, show_id, seat_ids, token):
        return None


_store: LockStore | None = None
_store_mutex = threading.Lock()


def build_lock_store() -> LockStore:
    mode = settings.LOCK_BACKEND
    if mode == "none":
        return NoLockStore()
    if mode == "memory":
        return MemoryLockStore()
    client = get_redis()
    if client is not None:
        return RedisLockStore(client)
    if mode == "redis":
        raise RuntimeError("LOCK_BACKEND=redis but Redis is not reachable")
    log.warning("Using in-memory seat locks (single instance only). Install Redis for production.")
    return MemoryLockStore()


def get_lock_store() -> LockStore:
    global _store
    if _store is None:
        with _store_mutex:
            if _store is None:
                _store = build_lock_store()
    return _store


def set_lock_store(store: LockStore | None) -> None:
    """Swap the lock backend (used by tests)."""
    global _store
    _store = store
