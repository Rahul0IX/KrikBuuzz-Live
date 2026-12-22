"""Leaderboard: ranking, running totals, the REST endpoint and the live WebSocket message."""
import asyncio
import json

from websockets.asyncio.client import connect

from app.leaderboard import rank_rows
from app.predictions import BUCKETS, points_for

from .conftest import bearer
from .test_predictions import bowl, predict
from .test_ws import read_balls, recv_json, snapshot, ws_url


def bowl_through_over(client, admin_token, match, over, innings=1):
    """Bowl until `over` has had its sixth legal ball. Returns every ball bowled in that over, and
    needs a match that has not yet moved past it (a fresh one)."""
    bowled = []
    while not any(b["over"] == over and b["innings"] == innings and b["legal"] and b["ball"] == 6
                  for b in bowled):
        bowled += bowl(client, admin_token, match, 1)
    return [b for b in bowled if b["over"] == over and b["innings"] == innings]


def test_equal_points_share_a_rank():
    rows = [dict(user_id=i, name=n, points=p, exact=0, scored=1)
            for i, (n, p) in enumerate([("a", 20), ("b", 13), ("c", 13), ("d", 3)], start=1)]
    assert [r["rank"] for r in rank_rows(rows)] == [1, 2, 2, 4]


def test_unknown_match_and_bad_limit(client):
    assert client.get("/api/matches/nope/leaderboard").status_code == 404
    for limit in (0, 101, "x"):
        assert client.get("/api/matches/demo/leaderboard", params={"limit": limit}).status_code == 400


def test_empty_board_then_ranked_board_after_an_over(client, admin_token, make_fan, new_match, sql):
    m = new_match()
    assert client.get(f"/api/matches/{m}/leaderboard").json() == {
        "matchId": m, "leaderboard": [], "me": None}  # this also warms the cache

    tokens = {b: make_fan() for b in BUCKETS}
    for bucket, token in tokens.items():
        assert predict(client, token, m, over=0, bucket=bucket).status_code == 200
    over = bowl_through_over(client, admin_token, m, 0)
    actual = sum(b["runs"] for b in over)

    # No wait for the cache to expire: settling an over drops it.
    body = client.get(f"/api/matches/{m}/leaderboard").json()
    board = body["leaderboard"]
    assert len(board) == 3
    assert [r["points"] for r in board] == sorted((points_for(b, actual) for b in BUCKETS), reverse=True)
    assert board[0]["rank"] == 1 and board[0]["points"] == 10
    assert all(r["scored"] == 1 and set(r) >= {"rank", "userId", "name", "points", "exact"} for r in board)
    assert "email" not in board[0]  # only a display name is public

    # Signed in, a fan also gets their own line.
    mine = client.get(f"/api/matches/{m}/leaderboard", headers=bearer(tokens["6-10"])).json()["me"]
    assert mine["points"] == points_for("6-10", actual)
    assert mine["rank"] == next(r["rank"] for r in board if r["userId"] == mine["userId"])
    assert client.get(f"/api/matches/{m}/leaderboard", headers=bearer(admin_token)).json()["me"] is None

    assert len(client.get(f"/api/matches/{m}/leaderboard", params={"limit": 2}).json()["leaderboard"]) == 2


def test_points_accumulate_over_several_overs_and_match_the_predictions(
        client, admin_token, make_fan, new_match, sql):
    m = new_match()
    token = make_fan()
    picks = {0: "0-5", 1: "6-10", 2: "11+"}
    for over, bucket in picks.items():
        assert predict(client, token, m, over=over, bucket=bucket).status_code == 200
    expected = 0
    for over, bucket in picks.items():
        runs = sum(b["runs"] for b in bowl_through_over(client, admin_token, m, over))
        expected += points_for(bucket, runs)

    me = client.get(f"/api/matches/{m}/leaderboard", headers=bearer(token)).json()["me"]
    assert me["points"] == expected and me["scored"] == 3

    # The running totals always equal the sum of the stored prediction points.
    drift = sql("""SELECT s.user_id FROM scores s
                    WHERE s.match_id = %s AND s.points <>
                          (SELECT COALESCE(SUM(p.points), 0) FROM predictions p
                            WHERE p.match_id = s.match_id AND p.user_id = s.user_id)""", (m,))
    assert drift == []


def test_a_connected_client_is_pushed_the_new_leaderboard_when_an_over_ends(
        client, base_url, admin_token, make_fan, new_match):
    m = new_match()
    tokens = [make_fan() for _ in range(3)]
    for token, bucket in zip(tokens, BUCKETS):
        assert predict(client, token, m, over=0, bucket=bucket).status_code == 200

    async def run():
        async with connect(ws_url(base_url, matchId=m, since=0)) as ws:
            _, first = await snapshot(ws)
            assert first["top"] == [] and first["settled"] is None

            await asyncio.to_thread(bowl_through_over, client, admin_token, m, 0)

            seen, board = [], None
            while board is None:
                message = json.loads(await asyncio.wait_for(ws.recv(), 10))
                seen.append(message)
                if message["type"] == "leaderboard":
                    board = message
            return seen, board

    seen, board = asyncio.run(run())
    balls = [x for x in seen if x["type"] == "ball"]
    assert balls and balls[-1]["legal"] and balls[-1]["ball"] == 6   # the over's last ball came first
    assert board["settled"]["over"] == 0 and board["settled"]["scored"] == 3
    assert len(board["top"]) == 3
    assert board["top"][0]["points"] == 10
    assert board["settled"]["runs"] == sum(b["runs"] for b in balls if b["over"] == 0)
    assert board["settled"]["bucket"] in BUCKETS


def test_a_reconnecting_client_gets_the_current_board_in_its_snapshot(
        client, base_url, admin_token, make_fan, new_match):
    m = new_match()
    token = make_fan()
    assert predict(client, token, m, over=0, bucket="6-10").status_code == 200
    bowl_through_over(client, admin_token, m, 0)

    async def run():
        async with connect(ws_url(base_url, matchId=m, since=0)) as ws:
            await read_balls(ws, 1)
            # replay of the whole match, then scoreboard + leaderboard
            while True:
                message = json.loads(await asyncio.wait_for(ws.recv(), 10))
                if message["type"] == "leaderboard":
                    return message
    board = asyncio.run(run())
    assert [r["scored"] for r in board["top"]] == [1]
