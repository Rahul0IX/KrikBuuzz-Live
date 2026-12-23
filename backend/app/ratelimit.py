"""Sliding-window rate limiter, kept in memory per server process.

With several server instances each one counts on its own, so the effective limit is the limit times
the number of instances. A shared counter (Redis) would make it exact; see ARCHITECTURE.md."""
import time
from collections import deque


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_s: float, clock=time.monotonic, max_keys: int = 50_000) -> None:
        self.limit = limit
        self.window_s = window_s
        self.clock = clock
        self.max_keys = max_keys
        self._hits: dict[object, deque] = {}

    def hit(self, key) -> float:
        """Count one attempt for `key`. Returns 0 if it is allowed, otherwise the seconds to wait.
        Refused attempts are not counted, so waiting out the window always works."""
        now = self.clock()
        hits = self._hits.get(key)
        if hits is None:
            if len(self._hits) >= self.max_keys:
                self._sweep(now)
            hits = self._hits[key] = deque()
        while hits and hits[0] <= now - self.window_s:
            hits.popleft()
        if len(hits) >= self.limit:
            return max(0.0, hits[0] + self.window_s - now)
        hits.append(now)
        return 0.0

    def _sweep(self, now: float) -> None:
        stale = [k for k, h in self._hits.items() if not h or h[-1] <= now - self.window_s]
        for k in stale:
            del self._hits[k]
        if len(self._hits) >= self.max_keys:  # everyone is active: start over rather than grow
            self._hits.clear()
