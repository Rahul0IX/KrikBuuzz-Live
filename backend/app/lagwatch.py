"""Notices when the server stalls, and says whether the host was holding its CPU back.

A fan-out that is slow for some clients while the rest are fine can have two causes: the server's event
loop was blocked (too little CPU on a small host), or the delay was on the network. This task wakes every
100 ms; if it wakes much later than that, the loop was blocked for the difference. When the container's
CPU quota is readable (cgroup cpu.stat) the log line also says how long the host throttled the process in
the same stretch, which separates "starved by the host" from "busy with our own work"."""
import asyncio
import logging
import time

log = logging.getLogger("krikbuzz.lag")

CPU_STAT_PATHS = ("/sys/fs/cgroup/cpu.stat", "/sys/fs/cgroup/cpu/cpu.stat")


def throttled_ms() -> float | None:
    """Total time the host has held this container's CPU back, in ms; None where it cannot be read."""
    for path in CPU_STAT_PATHS:
        try:
            with open(path) as f:
                fields = dict(line.split() for line in f if len(line.split()) == 2)
        except OSError:
            continue
        if "throttled_usec" in fields:
            return int(fields["throttled_usec"]) / 1000
        if "throttled_time" in fields:                       # cgroup v1, nanoseconds
            return int(fields["throttled_time"]) / 1_000_000
    return None


async def watch(stop: asyncio.Event, threshold_s: float = 0.25, interval_s: float = 0.1,
                read_throttled=throttled_ms) -> None:
    last_throttled = read_throttled()
    while not stop.is_set():
        before = time.monotonic()
        await asyncio.sleep(interval_s)
        lag = time.monotonic() - before - interval_s
        now_throttled = read_throttled()
        if lag > threshold_s:
            held = None if now_throttled is None or last_throttled is None else now_throttled - last_throttled
            log.warning("event loop was blocked for %.0f ms%s", lag * 1000,
                        "" if held is None else f" (host held the CPU back for %.0f ms)" % held)
        last_throttled = now_throttled
