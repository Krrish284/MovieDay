"""Real-time seat updates over WebSockets.

Flow: service commits a seat change -> hub.publish() -> Redis pub/sub -> every backend
instance forwards the message to the browsers watching that show.
Without Redis the hub delivers directly to this process's sockets.
"""
import asyncio
import json
import logging

from fastapi import WebSocket

from .redis_client import get_redis

log = logging.getLogger("MovieDay.realtime")
CHANNEL_PREFIX = "tf:show:"


class Hub:
    def __init__(self):
        self.rooms: dict[int, set[WebSocket]] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self._listener: asyncio.Task | None = None

    # ----- socket lifecycle (runs on the event loop)
    async def connect(self, show_id: int, ws: WebSocket):
        await ws.accept()
        self.rooms.setdefault(show_id, set()).add(ws)

    def disconnect(self, show_id: int, ws: WebSocket):
        room = self.rooms.get(show_id)
        if room:
            room.discard(ws)
            if not room:
                self.rooms.pop(show_id, None)

    async def _fanout(self, show_id: int, message: dict):
        for ws in list(self.rooms.get(show_id, ())):
            try:
                await ws.send_json(message)
            except Exception:  # noqa: BLE001
                self.disconnect(show_id, ws)

    # ----- publishing (called from worker threads after a DB commit)
    def publish(self, show_id: int, message: dict):
        client = get_redis()
        if client is not None:
            try:
                client.publish(f"{CHANNEL_PREFIX}{show_id}", json.dumps(message))
                return
            except Exception:  # noqa: BLE001
                log.warning("Redis publish failed, delivering locally")
        self._local(show_id, message)

    def _local(self, show_id: int, message: dict):
        if self.loop is not None and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(self._fanout(show_id, message), self.loop)

    # ----- Redis subscriber (one per backend instance)
    async def start(self):
        self.loop = asyncio.get_running_loop()
        self._listener = asyncio.create_task(self._listen())

    async def stop(self):
        if self._listener:
            self._listener.cancel()
            try:
                await self._listener
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def _listen(self):
        from redis import asyncio as aioredis

        from .config import settings

        while True:
            client = None
            try:
                client = aioredis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
                pubsub = client.pubsub()
                await pubsub.psubscribe(f"{CHANNEL_PREFIX}*")
                async for item in pubsub.listen():
                    if item.get("type") != "pmessage":
                        continue
                    show_id = int(item["channel"][len(CHANNEL_PREFIX):])
                    await self._fanout(show_id, json.loads(item["data"]))
            except asyncio.CancelledError:
                if client is not None:
                    await client.aclose()
                raise
            except Exception:  # noqa: BLE001 - Redis down: retry quietly
                await asyncio.sleep(3)


hub = Hub()


def seat_update(show_id: int, seats: list[dict]):
    """seats: [{'seat_id': 12, 'status': 'LOCKED'}, ...]"""
    if seats:
        hub.publish(show_id, {"type": "seat_update", "show_id": show_id, "seats": seats})
