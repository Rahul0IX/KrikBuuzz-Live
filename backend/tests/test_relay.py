"""Two server instances: fans on either one see the same balls, chat and leaderboard, in order."""
import asyncio
import json
import time

import pytest
from websockets.asyncio.client import connect

from app.relay import INSTANCE_ID, Relay
from app.simulator import Bus

from .conftest import REDIS_BIN, bearer
from .test_predictions import predict
from .test_ws import recv_json, snapshot, ws_url

needs_redis = pytest.mark.skipif(not REDIS_BIN, reason="redis-server is not installed")


def bowl(base, token, match, n):
    import httpx
    r = httpx.post(f"{base}/api/matches/{match}/simulate", headers=bearer(token), json={"balls": n}, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()["balls"]


async def collect(ws, kinds, until, timeout=10):
    """Read messages until `until(messages)`; return those whose type is in `kinds`."""
    got = []
    async def go():
        while not until(got):
            message = json.loads(await ws.recv())
            if message["type"] in kinds:
                got.append(message)
    await asyncio.wait_for(go(), timeout)
    return got


@needs_redis
def test_a_ball_stored_on_one_instance_reaches_fans_on_the_other_within_a_second(
        base_url, admin_token, new_match, second_instance):
    b = second_instance(redis=True)
    m = new_match()

    async def run():
        async with connect(ws_url(base_url, matchId=m, since=0)) as on_a, \
                   connect(ws_url(b, matchId=m, since=0)) as on_b:
            await snapshot(on_a)
            await snapshot(on_b)
            latencies = []
            for _ in range(10):
                started = time.monotonic()
                await asyncio.to_thread(bowl, base_url, admin_token, m, 1)
                [ball_b] = await collect(on_b, {"ball"}, lambda g: len(g) == 1)
                latencies.append(time.monotonic() - started)
            await collect(on_a, {"ball"}, lambda g: len(g) == 10)
            return latencies

    latencies = asyncio.run(run())
    assert max(latencies) < 1.0, latencies


@needs_redis
def test_fans_on_both_instances_see_the_same_balls_in_order_while_both_instances_bowl(
        base_url, admin_token, new_match, second_instance):
    b = second_instance(redis=True)
    m = new_match(overs=20)

    async def run():
        async with connect(ws_url(base_url, matchId=m, since=0)) as on_a, \
                   connect(ws_url(b, matchId=m, since=0)) as on_b:
            await snapshot(on_a)
            await snapshot(on_b)
            # Admin calls land on A and on B at the same time: seq stays gapless through the database.
            await asyncio.gather(*(asyncio.to_thread(bowl, base, admin_token, m, 5)
                                   for base in (base_url, b, base_url, b)))
            seen_a = await collect(on_a, {"ball"}, lambda g: len(g) == 20)
            seen_b = await collect(on_b, {"ball"}, lambda g: len(g) == 20)
            return [x["seq"] for x in seen_a], [x["seq"] for x in seen_b]

    a, bb = asyncio.run(run())
    assert a == bb == list(range(1, 21))


@needs_redis
def test_chat_commentary_and_the_leaderboard_cross_instances(
        client, base_url, admin_token, make_fan, new_match, second_instance, fake_llm):
    b = second_instance(redis=True)
    m = new_match()
    token = make_fan()
    assert predict(client, token, m, over=0, bucket="6-10").status_code == 200

    async def run():
        async with connect(ws_url(b, matchId=m, since=0)) as on_b:
            await snapshot(on_b)
            await asyncio.to_thread(
                lambda: client.post(f"/api/matches/{m}/chat", headers=bearer(token), json={"text": "hello from A"}))
            chat = await collect(on_b, {"chat"}, lambda g: len(g) == 1)
            # bowl one ball at a time until the first over has ended, so the leaderboard moves
            def bowl_over():
                while not any(x["over"] == 0 and x["legal"] and x["ball"] == 6 for x in bowl(base_url, admin_token, m, 1)):
                    pass
            await asyncio.to_thread(bowl_over)
            more = await collect(on_b, {"leaderboard", "commentary"}, lambda g: any(x["type"] == "leaderboard" for x in g)
                                 and any(x["type"] == "commentary" for x in g), timeout=15)
            return chat, more

    chat, more = asyncio.run(run())
    assert chat[0]["text"] == "hello from A" and chat[0]["matchId"] == m
    board = next(x for x in more if x["type"] == "leaderboard")
    assert board["settled"]["over"] == 0 and len(board["top"]) == 1
    assert next(x for x in more if x["type"] == "commentary")["source"] == "llm"


def test_without_redis_a_second_instance_still_catches_up_from_the_database(
        base_url, admin_token, new_match, second_instance):
    b = second_instance(redis=False)
    m = new_match()

    async def run():
        async with connect(ws_url(b, matchId=m, since=0)) as on_b:
            await snapshot(on_b)
            started = time.monotonic()
            await asyncio.to_thread(bowl, base_url, admin_token, m, 8)
            seen = await collect(on_b, {"ball"}, lambda g: len(g) == 8, timeout=8)
            return [x["seq"] for x in seen], time.monotonic() - started

    seqs, took = asyncio.run(run())
    assert seqs == list(range(1, 9))
    assert took < 3      # the catch-up runs every 0.5 s in the second instance


def test_a_relay_ignores_its_own_messages_and_only_wakes_remote_aware_subscribers():
    bus = Bus()
    heard = []

    async def local_only(message):
        heard.append(("local", message["seq"]))

    async def remote_aware(message):
        heard.append(("remote", message["seq"]))

    bus.subscribe(local_only)
    bus.subscribe(remote_aware, remote=True)
    relay = Relay("redis://127.0.0.1:1/0", bus)

    def envelope(instance, seq):
        return json.dumps({"i": instance, "t": "ball", "m": {"matchId": "m", "seq": seq}})

    async def run():
        await relay._handle(envelope(INSTANCE_ID, 1))      # our own message coming back: ignored
        await relay._handle(envelope("another-instance", 2))
        await relay._handle("not json")                     # garbage must not raise
        await bus._deliver("ball", {"matchId": "m", "seq": 3}, remote_only=False)

    asyncio.run(run())
    assert heard == [("remote", 2), ("local", 3), ("remote", 3)]


def test_publishing_with_redis_down_never_raises_and_does_not_stall():
    bus = Bus()
    relay = Relay("redis://127.0.0.1:1/0", bus)

    async def run():
        import redis.asyncio as aioredis
        relay._redis = aioredis.from_url(relay.url, socket_connect_timeout=1)
        started = time.monotonic()
        await relay.publish("ball", {"matchId": "m", "seq": 1})
        await relay._redis.aclose()
        return time.monotonic() - started

    assert asyncio.run(run()) < 2.0
