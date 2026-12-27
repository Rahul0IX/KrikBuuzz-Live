import asyncio
import logging
import time

from app.lagwatch import throttled_ms, watch


def test_a_blocked_event_loop_is_logged_with_the_hosts_throttling(caplog):
    reading = [0.0]

    def throttled():                         # the host adds 40 ms of throttling between any two looks
        reading[0] += 40.0
        return reading[0]

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(watch(stop, threshold_s=0.05, interval_s=0.02,
                                         read_throttled=throttled))
        await asyncio.sleep(0.05)
        time.sleep(0.3)                      # block the loop, as CPU-bound work or a starved host would
        await asyncio.sleep(0.1)
        stop.set()
        await task

    with caplog.at_level(logging.WARNING, logger="krikbuzz.lag"):
        asyncio.run(run())
    lines = [r.getMessage() for r in caplog.records]
    assert any("event loop was blocked" in line and "host held the CPU back for 40 ms" in line for line in lines)


def test_a_healthy_loop_logs_nothing(caplog):
    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(watch(stop, threshold_s=0.25, interval_s=0.02, read_throttled=lambda: None))
        await asyncio.sleep(0.2)
        stop.set()
        await task

    with caplog.at_level(logging.WARNING, logger="krikbuzz.lag"):
        asyncio.run(run())
    assert not caplog.records


def test_throttle_reading_does_not_crash_when_unavailable():
    assert throttled_ms() is None or throttled_ms() >= 0
