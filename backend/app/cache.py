"""A tiny per-key cache with a short time-to-live, where concurrent misses share one load.

Used for data that every connecting fan asks for at once (the leaderboard, recent chat): after an
over ends, thousands of clients reconnect together, and they should cost one query, not thousands."""
import asyncio
import time


class SingleFlightCache:
    def __init__(self, ttl_s: float, max_keys: int = 500) -> None:
        self.ttl_s = ttl_s
        self.max_keys = max_keys
        self._values: dict[str, tuple[float, object]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def invalidate(self, key: str) -> None:
        self._values.pop(key, None)

    def clear(self) -> None:
        self._values.clear()

    async def get(self, key: str, loader):
        """The cached value for `key`, or the result of `await loader()` if it is missing or stale."""
        hit = self._values.get(key)
        if hit is not None and hit[0] >= time.monotonic():
            return hit[1]
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            hit = self._values.get(key)
            if hit is not None and hit[0] >= time.monotonic():
                return hit[1]  # another request loaded it while we waited
            value = await loader()
            if len(self._values) >= self.max_keys:
                self._values.clear()
            self._values[key] = (time.monotonic() + self.ttl_s, value)
        if len(self._locks) > self.max_keys:
            self._locks.clear()
        return value
