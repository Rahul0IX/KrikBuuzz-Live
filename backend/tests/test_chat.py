"""Chat: moderation rules, the rate limit, storage, and live delivery."""
import asyncio
import json

import pytest
from websockets.asyncio.client import connect

from app import moderation
from app.hub import QUEUE_LIMIT, Client
from app.ratelimit import SlidingWindowLimiter

from .conftest import bearer
from .test_ws import recv_json, snapshot, ws_url


def say(client, token, match, text):
    return client.post(f"/api/matches/{match}/chat", headers=bearer(token), json={"text": text})


@pytest.mark.parametrize("text", [
    "What a shot!", "Kohli is class", "assist", "Scunthorpe", "pass the ball", "I a m here",
    "six! 6 6 6", "Great over, 14 off it", "ye match jeet gaye",
])
def test_normal_cricket_talk_passes(text):
    assert moderation.check(text) is None


@pytest.mark.parametrize("text,reason", [
    ("you are a bitch", "profanity"),
    ("sh1t bowling", "profanity"),
    ("FUUUUUCK", "profanity"),
    ("f u c k this", "profanity"),
    ("f.u.c.k", "profanity"),
    ("sh!t", "profanity"),
    ("h@rami umpire", "profanity"),
    ("kill   yourself", "profanity"),
    ("bhenchod", "profanity"),
    ("watch free at www.example.com", "link"),
    ("https://example.com/x", "link"),
    ("aaaaaaaaaaaaaaa", "spam"),
    ("go go go go go go", "spam"),
])
def test_moderation_refuses(text, reason):
    assert moderation.check(text) == reason


def test_the_limiter_allows_five_per_ten_seconds_then_recovers():
    now = [100.0]
    limiter = SlidingWindowLimiter(5, 10, clock=lambda: now[0])
    assert [limiter.hit("a") for _ in range(5)] == [0.0] * 5
    wait = limiter.hit("a")
    assert 9.9 < wait <= 10          # the oldest hit leaves the window in 10 s
    assert limiter.hit("b") == 0.0   # another fan is not affected
    now[0] += 3
    assert limiter.hit("a") > 0      # refused attempts are not counted: still blocked
    now[0] += 7.01
    assert limiter.hit("a") == 0.0   # the first five have aged out


def test_the_limiter_forgets_idle_keys_instead_of_growing():
    now = [0.0]
    limiter = SlidingWindowLimiter(1, 1, clock=lambda: now[0], max_keys=100)
    for i in range(100):
        limiter.hit(i)
    now[0] += 5
    limiter.hit("fresh")
    assert len(limiter._hits) == 1


def test_posting_needs_a_login_and_a_real_message(client, make_fan, new_match):
    m = new_match()
    assert client.post(f"/api/matches/{m}/chat", json={"text": "hi"}).status_code == 401
    token = make_fan()
    assert say(client, token, m, "   \n ").status_code == 400
    assert say(client, token, m, "x" * 281).status_code == 400
    assert client.post(f"/api/matches/{m}/chat", headers=bearer(token), json={}).status_code == 400
    assert say(client, token, "no-such-match", "hello").status_code == 404


def test_blocked_messages_get_422_and_are_not_stored(client, make_fan, new_match):
    m = new_match()
    token = make_fan()
    r = say(client, token, m, "you absolute bastard")
    assert r.status_code == 422 and "moderation" in r.json()["error"]
    assert client.get(f"/api/matches/{m}/chat").json()["messages"] == []


def test_the_sixth_message_in_ten_seconds_is_refused(client, make_fan, new_match):
    m = new_match()
    token, other = make_fan(), make_fan()
    assert [say(client, token, m, f"message {i}").status_code for i in range(5)] == [201] * 5
    r = say(client, token, m, "message 6")
    assert r.status_code == 429
    assert 1 <= int(r.headers["retry-after"]) <= 10
    assert say(client, other, m, "I can still talk").status_code == 201
    # A blocked message still counts against the limit, so moderation cannot be probed for free.
    spammer = make_fan()
    for _ in range(5):
        assert say(client, spammer, m, "bastard").status_code == 422
    assert say(client, spammer, m, "a clean one").status_code == 429


def test_messages_are_stored_cleaned_and_readable_by_anyone(client, make_fan, new_match):
    m = new_match()
    token = make_fan()
    first = say(client, token, m, "  great\u200b   shot \n  there ").json()["message"]
    assert first["text"] == "great shot there"
    assert first["user"]["name"].startswith("Fan ") and "email" not in first["user"]
    second = say(client, token, m, "second").json()["message"]
    assert second["id"] > first["id"]

    everything = client.get(f"/api/matches/{m}/chat").json()["messages"]
    assert [x["id"] for x in everything] == [first["id"], second["id"]]
    after = client.get(f"/api/matches/{m}/chat", params={"since": first["id"]}).json()["messages"]
    assert [x["id"] for x in after] == [second["id"]]
    assert client.get(f"/api/matches/{m}/chat", params={"since": "x"}).status_code == 400
    assert client.get("/api/matches/nope/chat").status_code == 404


def test_chat_reaches_connected_clients_and_new_joiners_get_history(client, base_url, make_fan, new_match):
    m = new_match()
    poster = make_fan()
    assert say(client, poster, m, "before you joined").status_code == 201

    async def run():
        url = ws_url(base_url, matchId=m, since=0)
        async with connect(url) as a, connect(url) as b:
            histories = []
            for ws in (a, b):
                board = await recv_json(ws)
                assert board["type"] == "scoreboard"
                assert (await recv_json(ws))["type"] == "leaderboard"
                histories.append(await recv_json(ws))
            assert all([x["text"] for x in h["messages"]] == ["before you joined"] for h in histories)

            await asyncio.to_thread(say, client, poster, m, "live message")
            for ws in (a, b):
                got = await recv_json(ws)
                assert got["type"] == "chat" and got["text"] == "live message"
                assert got["matchId"] == m
    asyncio.run(run())


def test_chat_is_per_match(client, base_url, make_fan, new_match):
    m1, m2 = new_match(), new_match()
    token = make_fan()

    async def run():
        async with connect(ws_url(base_url, matchId=m2, since=0)) as ws:
            await snapshot(ws)
            await asyncio.to_thread(say, client, token, m1, "only for match one")
            await asyncio.to_thread(say, client, token, m2, "for match two")
            got = await recv_json(ws)
            assert got["text"] == "for match two"
    asyncio.run(run())


def test_chat_is_shed_before_balls_when_a_client_is_slow():
    """A droppable item is skipped once the queue is half full; a ball is still accepted."""
    c = Client(None)
    for i in range(QUEUE_LIMIT // 2):
        c.offer((i, "ball", "score"))
    c.offer((None, "chat", None), droppable=True)
    assert c.queue.qsize() == QUEUE_LIMIT // 2 and not c.overflowed
    c.offer((QUEUE_LIMIT, "ball", "score"))
    assert c.queue.qsize() == QUEUE_LIMIT // 2 + 1
