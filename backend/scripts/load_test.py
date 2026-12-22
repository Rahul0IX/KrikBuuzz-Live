#!/usr/bin/env python3
"""Fan-out load test.

Opens N WebSocket clients on one match and checks, for every ball bowled while it runs:
  * every client receives every ball, in seq order, with no duplicates;
  * the ball reaches every client within --max-ms of being created (and the clients receive it
    within --max-ms of each other);
  * a client that drops and reconnects with its last seq gets every missed ball, in order.

Usage (against the always-live demo match, no login needed):
    python scripts/load_test.py --url http://127.0.0.1:8000 --clients 50 --balls 8 --drop 10

Faster, by driving the admin-only practice match with one ball every 0.2 s:
    python scripts/load_test.py --match practice --balls 30 --drive 0.2 \
        --admin-email admin@krikbuzz.test --admin-password 'Admin#12345'

Latency is measured from the ball's server timestamp, so it is only meaningful when the test
machine's clock agrees with the server's (same machine, or NTP-synced). The spread between
clients does not depend on clocks.
"""
import argparse
import asyncio
import json
import statistics
import sys
import time
from datetime import datetime

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed


def ws_url(base: str, match: str, since: int) -> str:
    return base.replace("http", "ws", 1).rstrip("/") + f"/ws?matchId={match}&since={since}"


async def run_client(index: int, args, since: int, need: int, drop_after: int | None, out: dict) -> None:
    """Collect `need` balls after `since`. If drop_after is set, go offline once after that many."""
    arrivals: list[tuple[int, float, float]] = []  # (seq, received_at, server_created_at)
    last = since
    dropped = False
    deadline = time.time() + args.timeout
    while len(arrivals) < need and time.time() < deadline:
        try:
            async with connect(ws_url(args.url, args.match, last), open_timeout=15) as ws:
                async for raw in ws:
                    message = json.loads(raw)
                    if message["type"] != "ball":
                        continue
                    now = time.time()
                    created = datetime.fromisoformat(message["ts"]).timestamp()
                    arrivals.append((message["seq"], now, created))
                    last = message["seq"]
                    if len(arrivals) >= need:
                        break
                    if drop_after is not None and not dropped and len(arrivals) >= drop_after:
                        dropped = True
                        break
        except (ConnectionClosed, OSError, asyncio.TimeoutError):
            await asyncio.sleep(0.5)
            continue
        if dropped and len(arrivals) < need:
            out[index]["offline_since"] = time.time()
            await asyncio.sleep(args.offline)
    out[index].update(arrivals=arrivals, dropped=dropped)


async def drive(args) -> None:
    """Bowl balls on the match through the admin endpoint."""
    async with httpx.AsyncClient(base_url=args.url, timeout=30) as http:
        login = await http.post("/api/auth/login", json={"email": args.admin_email, "password": args.admin_password})
        login.raise_for_status()
        headers = {"authorization": f"Bearer {login.json()['token']}"}
        await asyncio.sleep(1.0)  # let every client finish joining
        for _ in range(args.balls + 2):
            await http.post(f"/api/matches/{args.match}/simulate", headers=headers, json={"balls": 1})
            await asyncio.sleep(args.drive)


def pct(values, p):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * p))]


async def main(args) -> int:
    async with httpx.AsyncClient(base_url=args.url, timeout=15) as http:
        r = await http.get(f"/api/matches/{args.match}/balls", params={"since": 10**12})
        r.raise_for_status()
        start_seq = r.json()["lastSeq"]
    print(f"match={args.match} start_seq={start_seq} clients={args.clients} balls={args.balls} "
          f"dropping={args.drop} offline={args.offline}s")

    out: dict[int, dict] = {i: {} for i in range(args.clients)}
    tasks = [
        asyncio.create_task(run_client(i, args, start_seq, args.balls, args.drop_after if i < args.drop else None, out))
        for i in range(args.clients)
    ]
    if args.admin_email:
        tasks.append(asyncio.create_task(drive(args)))
    await asyncio.gather(*tasks)

    expected = list(range(start_seq + 1, start_seq + args.balls + 1))
    failures = []
    steady_latency_ms, spread_ms = [], []
    per_seq_times: dict[int, list[float]] = {}

    for i, info in out.items():
        arrivals = info.get("arrivals", [])
        seqs = [a[0] for a in arrivals]
        if seqs != expected:
            missing = sorted(set(expected) - set(seqs))
            dupes = len(seqs) - len(set(seqs))
            failures.append(f"client {i}: got {len(seqs)}/{len(expected)} balls, missing {missing[:5]}, duplicates {dupes}, "
                            f"in order={seqs == sorted(seqs)}")
        if i >= args.drop:  # clients that stayed connected measure live latency
            for seq, received, created in arrivals:
                steady_latency_ms.append((received - created) * 1000)
                per_seq_times.setdefault(seq, []).append(received)

    for times in per_seq_times.values():
        spread_ms.append((max(times) - min(times)) * 1000)

    reconnected = [i for i, info in out.items() if info.get("dropped")]
    print(f"\nclients complete in order, no gaps or duplicates: {args.clients - len(failures)}/{args.clients}")
    print(f"clients that dropped and reconnected: {len(reconnected)}")
    if steady_latency_ms:
        print(f"latency from server timestamp (ms): p50={statistics.median(steady_latency_ms):.0f} "
              f"p95={pct(steady_latency_ms, 0.95):.0f} max={max(steady_latency_ms):.0f}")
    if spread_ms:
        print(f"spread between first and last client per ball (ms): median={statistics.median(spread_ms):.0f} "
              f"max={max(spread_ms):.0f}")

    if steady_latency_ms and max(steady_latency_ms) > args.max_ms and not args.skip_latency:
        failures.append(f"slowest delivery {max(steady_latency_ms):.0f} ms exceeds {args.max_ms} ms")
    if spread_ms and max(spread_ms) > args.max_ms:
        failures.append(f"spread {max(spread_ms):.0f} ms exceeds {args.max_ms} ms")

    for line in failures[:10]:
        print("FAIL:", line)
    print("\nRESULT:", "PASS" if not failures else f"FAIL ({len(failures)} problems)")
    return 0 if not failures else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--match", default="demo")
    parser.add_argument("--clients", type=int, default=50)
    parser.add_argument("--balls", type=int, default=8, help="live balls every client must receive")
    parser.add_argument("--drop", type=int, default=10, help="how many clients go offline once and reconnect")
    parser.add_argument("--drop-after", type=int, default=3, help="balls received before a dropping client leaves")
    parser.add_argument("--offline", type=float, default=6.0, help="seconds a dropping client stays offline")
    parser.add_argument("--max-ms", type=float, default=1000.0)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--skip-latency", action="store_true", help="ignore the server-timestamp latency check (clock skew)")
    parser.add_argument("--drive", type=float, default=0.0, help="seconds between admin-driven balls")
    parser.add_argument("--admin-email")
    parser.add_argument("--admin-password")
    parsed = parser.parse_args()
    if parsed.admin_email and not parsed.drive:
        parsed.drive = 0.3
    sys.exit(asyncio.run(main(parsed)))
