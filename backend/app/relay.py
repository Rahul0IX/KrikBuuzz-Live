"""Redis pub/sub between server instances (so the WebSocket hub scales past one process).

Each instance holds the WebSocket clients connected to it. A ball is stored by one instance, which
publishes it to its own clients and to Redis; every other instance receives it from Redis and hands
it to its own clients. One pattern subscription covers every match: channel `kb:m:<matchId>`.

Redis only carries "something just happened" notifications. It is not the source of truth, so losing
a message is repairable: a missed ball is filled from the database (the hub's sequencer does it on
the next ball, and a periodic catch-up does it even if no ball follows), and a reconnecting fan
replays from the database anyway. If Redis is down, publishing is skipped and the listener keeps
retrying; the instances stay correct, just up to CATCH_UP_S seconds later."""
import asyncio
import json
import logging
import uuid

import redis.asyncio as aioredis

log = logging.getLogger("krikbuzz.relay")

INSTANCE_ID = uuid.uuid4().hex
PATTERN = "kb:m:*"
PUBLISH_TIMEOUT_S = 1.0


class Relay:
    def __init__(self, url: str, bus) -> None:
        self.url = url
        self.bus = bus
        self._redis: aioredis.Redis | None = None
        self._task: asyncio.Task | None = None
        self._stopping = False

    async def start(self) -> None:
        self._redis = aioredis.from_url(self.url, decode_responses=True, socket_connect_timeout=2)
        self.bus.relay = self
        self._task = asyncio.create_task(self._listen())

    async def stop(self) -> None:
        self._stopping = True
        self.bus.relay = None
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        if self._redis:
            await self._redis.aclose()

    async def publish(self, topic: str, message: dict) -> None:
        """Tell the other instances. Never raises: the local fans have already been served."""
        try:
            payload = json.dumps({"i": INSTANCE_ID, "t": topic, "m": message}, separators=(",", ":"))
            await asyncio.wait_for(self._redis.publish(f"kb:m:{message['matchId']}", payload), PUBLISH_TIMEOUT_S)
        except Exception as exc:
            log.warning("relay publish skipped (%s): %s", topic, exc)

    async def _listen(self) -> None:
        delay = 0.5
        while not self._stopping:
            pubsub = self._redis.pubsub()
            try:
                await pubsub.psubscribe(PATTERN)
                log.info("relay subscribed (instance %s)", INSTANCE_ID[:8])
                delay = 0.5
                async for item in pubsub.listen():
                    if item["type"] == "pmessage":
                        await self._handle(item["data"])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("relay listener lost Redis (%s); retrying in %.1fs", exc, delay)
            finally:
                try:
                    await pubsub.aclose()
                except Exception:
                    pass
            await asyncio.sleep(delay)
            delay = min(delay * 2, 10.0)

    async def _handle(self, raw: str) -> None:
        try:
            envelope = json.loads(raw)
            if envelope["i"] == INSTANCE_ID:
                return  # our own message coming back
            await self.bus.deliver_remote(envelope["m"], envelope["t"])
        except Exception:
            log.exception("bad relay message")
