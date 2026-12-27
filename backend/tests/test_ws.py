"""WebSocket hub: replay, live fan-out, reconnect, ordering and bad requests."""
import asyncio
import json

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from app.hub import QUEUE_LIMIT, Client, Hub

from .conftest import bearer


def ws_url(base_url: str, **params) -> str:
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return base_url.replace("http", "ws", 1) + "/ws" + (f"?{query}" if query else "")


async def recv_json(ws, timeout=10):
    return json.loads(await asyncio.wait_for(ws.recv(), timeout))


async def snapshot(ws):
    """The messages every connection gets after its replay: scoreboard, leaderboard, recent chat."""
    board = await recv_json(ws)
    assert board["type"] == "scoreboard"
    top = await recv_json(ws)
    assert top["type"] == "leaderboard"
    assert (await recv_json(ws))["type"] == "chat_history"
    return board, top


async def read_balls(ws, n, timeout=15):
    """Read until n ball messages arrived; return them and every other message seen on the way."""
    balls, others = [], []

    async def go():
        while len(balls) < n:
            message = json.loads(await ws.recv())
            (balls if message["type"] == "ball" else others).append(message)

    await asyncio.wait_for(go(), timeout)
    return balls, others


async def bowl(base_url, token, n, match="practice"):
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as c:
        r = await c.post(f"/api/matches/{match}/simulate", headers=bearer(token), json={"balls": n})
        assert r.status_code == 200, r.text
        return [b["seq"] for b in r.json()["balls"]]


async def last_seq(base_url, match="practice"):
    async with httpx.AsyncClient(base_url=base_url) as c:
        return (await c.get(f"/api/matches/{match}/balls", params={"since": 10**9})).json()["lastSeq"]


async def close_code(url):
    async with connect(url) as ws:
        try:
            await asyncio.wait_for(ws.recv(), 5)
        except ConnectionClosed as closed:
            return closed.rcvd.code
    return None


def test_replay_sends_missed_balls_in_order_then_a_scoreboard(base_url, admin_token):
    async def run():
        await bowl(base_url, admin_token, 15)
        last = await last_seq(base_url)
        async with connect(ws_url(base_url, matchId="practice", since=last - 10)) as ws:
            balls, others = await read_balls(ws, 10)
            assert [b["seq"] for b in balls] == list(range(last - 9, last + 1))
            assert others == []
            board, top = await snapshot(ws)
            assert board["seq"] == last
            assert top["settled"] is None and isinstance(top["top"], list)
    asyncio.run(run())


def test_a_live_ball_reaches_every_connected_client(base_url, admin_token):
    async def run():
        last = await last_seq(base_url)
        url = ws_url(base_url, matchId="practice", since=last)
        async with connect(url) as a, connect(url) as b, connect(url) as c:
            for ws in (a, b, c):
                await snapshot(ws)  # joined and replayed
            await bowl(base_url, admin_token, 3)
            for ws in (a, b, c):
                balls, others = await read_balls(ws, 3)
                assert [x["seq"] for x in balls] == [last + 1, last + 2, last + 3]
                assert all(x["type"] == "ball" for x in balls)
                assert all(o["type"] in ("scoreboard", "commentary") for o in others)
    asyncio.run(run())


def test_a_reconnecting_client_gets_every_missed_ball_in_order_before_live_ones(base_url, admin_token):
    async def run():
        last = await last_seq(base_url)
        async with connect(ws_url(base_url, matchId="practice", since=last)) as ws:
            await snapshot(ws)
            await bowl(base_url, admin_token, 4)
            balls, _ = await read_balls(ws, 4)
            seen = balls[-1]["seq"]
        # The client is now offline. Balls keep being bowled.
        await bowl(base_url, admin_token, 7)

        async def reconnect():
            async with connect(ws_url(base_url, matchId="practice", since=seen)) as ws2:
                got, _ = await read_balls(ws2, 12)
                return [b["seq"] for b in got]

        task = asyncio.create_task(reconnect())
        await asyncio.sleep(0.05)
        await bowl(base_url, admin_token, 5)  # bowled while the client is replaying or just after
        assert await task == list(range(seen + 1, seen + 13))
    asyncio.run(run())


def test_concurrent_writers_never_reorder_or_drop_a_live_ball(base_url, admin_token):
    async def run():
        last = await last_seq(base_url)
        async with connect(ws_url(base_url, matchId="practice", since=last)) as ws:
            await snapshot(ws)
            await asyncio.gather(*(bowl(base_url, admin_token, 5) for _ in range(6)))
            balls, _ = await read_balls(ws, 30)
            assert [b["seq"] for b in balls] == list(range(last + 1, last + 31))
    asyncio.run(run())


def test_scoreboard_snapshot_after_each_ball_matches_the_rest_api(base_url, admin_token):
    async def run():
        last = await last_seq(base_url)
        async with connect(ws_url(base_url, matchId="practice", since=last)) as ws:
            await snapshot(ws)
            await bowl(base_url, admin_token, 6)
            _, others = await read_balls(ws, 6)
            boards = [o for o in others if o["type"] == "scoreboard"]
            while len(boards) < 6:   # the sixth scoreboard follows the sixth ball
                message = await recv_json(ws)
                if message["type"] == "scoreboard":
                    boards.append(message)
            final = boards[-1]
            async with httpx.AsyncClient(base_url=base_url) as c:
                rest = (await c.get("/api/matches/practice/scoreboard")).json()
            assert final["seq"] == rest["seq"]
            assert final["innings"] == rest["innings"]
    asyncio.run(run())


def test_bad_requests_close_with_a_specific_code(base_url):
    async def run():
        assert await close_code(ws_url(base_url)) == 4400
        assert await close_code(ws_url(base_url, matchId="practice", since="abc")) == 4400
        assert await close_code(ws_url(base_url, matchId="nope")) == 4404
        assert await close_code(ws_url(base_url, matchId="practice", since=10**9)) == 4409
    asyncio.run(run())


def test_ping_gets_a_pong(base_url):
    async def run():
        last = await last_seq(base_url)
        async with connect(ws_url(base_url, matchId="practice", since=last)) as ws:
            await snapshot(ws)
            await ws.send(json.dumps({"type": "ping"}))
            assert (await recv_json(ws))["type"] == "pong"
    asyncio.run(run())


def test_a_client_that_cannot_keep_up_is_flagged_instead_of_blocking_others():
    slow = Client(None)
    for seq in range(QUEUE_LIMIT + 5):
        slow.offer((seq, "ball", "score"))
    assert slow.overflowed
    assert slow.queue.qsize() == QUEUE_LIMIT


def test_sequencer_publishes_in_order_drops_duplicates_and_fills_gaps(monkeypatch):
    import app.hub as hub_module

    async def fake_score(match_id, upto_seq=None):
        return {"type": "scoreboard", "seq": upto_seq}

    async def fake_fetch_all(_sql, params):
        _match, low, high = params
        return [{"seq": s} for s in range(low + 1, high)]

    monkeypatch.setattr(hub_module, "get_scoreboard", fake_score)
    monkeypatch.setattr(hub_module, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(hub_module, "to_ball_json", lambda m, row: {"type": "ball", "matchId": m, "seq": row["seq"]})

    async def run():
        hub = Hub()
        client = Client(None)
        hub.join("m", client, 0)
        ball = lambda seq: {"type": "ball", "matchId": "m", "seq": seq}  # noqa: E731
        await hub.on_ball(ball(3))   # arrives first: 1 and 2 must be filled in before it
        await hub.on_ball(ball(1))   # late duplicates are dropped
        await hub.on_ball(ball(2))
        await hub.on_ball(ball(3))
        await hub.on_ball(ball(4))
        seqs = []
        while not client.queue.empty():
            seq, text, _score = client.queue.get_nowait()
            if text is not None:      # balls only; each is followed by its scoreboard item
                seqs.append(seq)
        assert seqs == [1, 2, 3, 4]
    asyncio.run(run())


def test_a_ball_is_queued_before_its_scoreboard_is_computed(monkeypatch):
    """A slow scoreboard query must not hold the ball back from fans."""
    import app.hub as hub_module

    async def slow_score(match_id, upto_seq=None):
        await asyncio.sleep(0.4)
        return {"type": "scoreboard", "seq": upto_seq}

    monkeypatch.setattr(hub_module, "get_scoreboard", slow_score)

    async def run():
        hub = Hub()
        client = Client(None)
        hub.join("m", client, 0)
        task = asyncio.create_task(hub.on_ball({"type": "ball", "matchId": "m", "seq": 1}))
        await asyncio.sleep(0.05)
        assert client.queue.qsize() == 1                 # the ball is already queued...
        assert client.queue.get_nowait()[1] is not None
        assert not task.done()                           # ...while the scoreboard is still being built
        await task
        seq, text, score = client.queue.get_nowait()
        assert (seq, text) == (1, None) and '"scoreboard"' in score
    asyncio.run(run())
