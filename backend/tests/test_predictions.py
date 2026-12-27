"""Predictions: validation, the lock when an over starts, scoring, and the lock/ball race."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.predictions import BUCKETS, bucket_for, points_for

from .conftest import bearer


def predict(client, token, match, innings=1, over=0, bucket="6-10"):
    return client.post(f"/api/matches/{match}/predictions", headers=bearer(token),
                       json={"innings": innings, "over": over, "bucket": bucket})


def bowl(client, admin_token, match, n=1):
    r = client.post(f"/api/matches/{match}/simulate", headers=bearer(admin_token), json={"balls": n})
    assert r.status_code == 200, r.text
    return r.json()["balls"]


def test_buckets_and_points_follow_the_rules():
    assert [bucket_for(r) for r in (0, 5, 6, 10, 11, 36)] == ["0-5", "0-5", "6-10", "6-10", "11+", "11+"]
    # exact = 10, adjacent = 3, two buckets apart = 0
    assert [points_for("0-5", 3), points_for("6-10", 3), points_for("11+", 3)] == [10, 3, 0]
    assert [points_for("0-5", 8), points_for("6-10", 8), points_for("11+", 8)] == [3, 10, 3]
    assert [points_for("0-5", 14), points_for("6-10", 14), points_for("11+", 14)] == [0, 3, 10]


def test_prediction_needs_a_login_and_valid_input(client, fan_token, new_match):
    m = new_match(overs=5)
    assert client.post(f"/api/matches/{m}/predictions",
                       json={"innings": 1, "over": 0, "bucket": "0-5"}).status_code == 401
    for bad in (
        dict(innings=3, over=0, bucket="0-5"),
        dict(innings=0, over=0, bucket="0-5"),
        dict(innings=1, over=-1, bucket="0-5"),
        dict(innings=1, over=5, bucket="0-5"),       # the match has overs 0..4
        dict(innings=1, over=0, bucket="7-9"),
        dict(innings=1, over=0, bucket=""),
        dict(innings=True, over=0, bucket="0-5"),
        dict(innings="1", over=0, bucket="0-5"),
    ):
        r = predict(client, fan_token, m, **bad)
        assert r.status_code == 400, (bad, r.text)
        assert "error" in r.json()
    assert client.post(f"/api/matches/{m}/predictions", headers=bearer(fan_token),
                       json={"innings": 1}).status_code == 400
    assert predict(client, fan_token, "no-such-match").status_code == 404


def test_a_fan_gets_one_prediction_per_over(client, fan_token, make_fan, new_match):
    m = new_match()
    first = predict(client, fan_token, m, bucket="0-5")
    assert first.status_code == 200
    assert first.json()["prediction"] == {"innings": 1, "over": 0, "bucket": "0-5", "points": None, "game": 1}
    # The same fan, the same over: refused, whatever the bucket, and the first one stands.
    assert predict(client, fan_token, m, bucket="11+").status_code == 409
    assert predict(client, fan_token, m, bucket="0-5").status_code == 409
    mine = client.get(f"/api/matches/{m}/predictions", headers=bearer(fan_token)).json()
    assert [(p["innings"], p["over"], p["bucket"]) for p in mine["predictions"]] == [(1, 0, "0-5")]
    # Another over, and another fan, are separate predictions.
    assert predict(client, fan_token, m, over=1, bucket="6-10").status_code == 200
    assert predict(client, make_fan(), m, bucket="11+").status_code == 200
    assert client.get(f"/api/matches/{m}/predictions").status_code == 401


def test_prediction_locks_when_the_over_starts(client, admin_token, fan_token, new_match):
    m = new_match()
    assert predict(client, fan_token, m, over=0).status_code == 200
    bowl(client, admin_token, m, 1)  # one delivery (even a wide) has started over 0
    locked = predict(client, fan_token, m, over=0, bucket="0-5")
    assert locked.status_code == 409
    # The earlier prediction is untouched.
    mine = client.get(f"/api/matches/{m}/predictions", headers=bearer(fan_token)).json()
    assert mine["predictions"][0]["bucket"] == "6-10"
    # Later overs, and the second innings, are still open.
    assert predict(client, fan_token, m, over=1).status_code == 200
    assert predict(client, fan_token, m, innings=2, over=0).status_code == 200


def test_the_over_is_scored_when_it_ends(client, admin_token, make_fan, fan_token, new_match, sql):
    m = new_match()
    tokens = {b: make_fan() for b in BUCKETS}
    for bucket, token in tokens.items():
        assert predict(client, token, m, over=0, bucket=bucket).status_code == 200
    assert predict(client, fan_token, m, over=1, bucket="0-5").status_code == 200  # a later over

    over_zero = []
    while not any(b["over"] == 0 and b["legal"] and b["ball"] == 6 for b in over_zero):
        over_zero += [b for b in bowl(client, admin_token, m, 3) if b["over"] == 0]
    actual = sum(b["runs"] for b in over_zero)

    for bucket, token in tokens.items():
        mine = client.get(f"/api/matches/{m}/predictions", headers=bearer(token)).json()
        want = points_for(bucket, actual)
        assert mine["predictions"][0]["points"] == want, (bucket, actual)
        assert mine["totalPoints"] == want
    assert sorted(
        client.get(f"/api/matches/{m}/predictions", headers=bearer(t)).json()["totalPoints"]
        for t in tokens.values()
    )[-1] >= 3  # someone is at least adjacent: three buckets cover every total

    # Over 1 has not been bowled yet, so that prediction is still unscored.
    later = client.get(f"/api/matches/{m}/predictions", headers=bearer(fan_token)).json()
    assert [p["points"] for p in later["predictions"] if p["over"] == 1] == [None]
    rows = sql("SELECT count(*) AS n FROM predictions WHERE match_id = %s AND points IS NOT NULL", (m,))
    assert rows[0]["n"] == 3


def test_a_wide_is_part_of_the_over_total(client, admin_token, make_fan, new_match, sql):
    """The over total is every run off that over's deliveries, extras included."""
    m = new_match()
    token = make_fan()
    assert predict(client, token, m, over=0, bucket="0-5").status_code == 200
    while True:
        done = [b for b in bowl(client, admin_token, m, 3) if b["over"] == 0 and b["legal"] and b["ball"] == 6]
        if done:
            break
    stored = sql("SELECT SUM(runs)::int AS runs FROM balls WHERE match_id = %s AND innings = 1 AND over = 0", (m,))
    points = client.get(f"/api/matches/{m}/predictions", headers=bearer(token)).json()["totalPoints"]
    assert points == points_for("0-5", stored[0]["runs"])


def test_no_prediction_is_accepted_after_the_first_ball_of_the_over(
        client, admin_token, make_fan, new_match, sql):
    """Race: fans hammer the endpoint while the first ball is bowled. Every accepted prediction must
    have been stored strictly before that ball, and every other one must have been refused."""
    m = new_match()
    tokens = [make_fan() for _ in range(8)]
    statuses = []
    bowled = threading.Event()

    def hammer(token):
        out, i = [], 0
        while not bowled.is_set() or i < 5:   # keep going until a few requests land after the ball
            out.append(predict(client, token, m, over=0, bucket=BUCKETS[i % 3]).status_code)
            i += 1
        return out

    def bowl_once():
        time.sleep(0.15)
        bowl(client, admin_token, m, 1)
        bowled.set()

    with ThreadPoolExecutor(max_workers=9) as pool:
        futures = [pool.submit(hammer, t) for t in tokens]
        pool.submit(bowl_once).result()
        for f in futures:
            statuses += f.result()

    assert set(statuses) <= {200, 409}
    first_ball = sql("SELECT created_at FROM balls WHERE match_id = %s ORDER BY seq LIMIT 1", (m,))[0]["created_at"]
    stored = sql("SELECT created_at FROM predictions WHERE match_id = %s AND over = 0", (m,))
    assert stored, "expected some predictions to land before the ball"
    assert all(p["created_at"] < first_ball for p in stored)
    assert 409 in statuses, "expected some requests to arrive after the ball and be refused"


def _play_until(client, admin_token, match, done, limit=200):
    """Bowl one ball at a time until done(ball) is true for a ball; returns every ball bowled."""
    bowled = []
    for _ in range(limit):
        bowled += bowl(client, admin_token, match, 1)
        if done(bowled[-1]):
            return bowled
    pytest.fail("the condition was never reached")


def test_points_survive_a_game_ending_and_the_next_game_starting(client, admin_token, make_fan, new_match, sql):
    """A fan's points are for the match, not the game: they carry across the rollover, the next game
    takes fresh predictions for the same over, and nothing is settled twice."""
    m = new_match(overs=1)
    fans = {b: make_fan() for b in BUCKETS}          # one fan per bucket, so exactly one is exact
    for bucket, token in fans.items():
        assert predict(client, token, m, innings=1, over=0, bucket=bucket).status_code == 200

    # Game 1 is played to its last ball; the match moves on to game 2.
    game_one = _play_until(client, admin_token, m, lambda b: b["gameEnd"])
    assert {b["game"] for b in game_one} == {1}
    assert sql("SELECT current_game FROM matches WHERE id = %s", (m,))[0]["current_game"] == 2

    first_over = [b for b in game_one if b["innings"] == 1 and b["over"] == 0]
    actual_one = sum(b["runs"] for b in first_over)
    after_one = {}
    for bucket, token in fans.items():
        mine = client.get(f"/api/matches/{m}/predictions", headers=bearer(token)).json()
        assert mine["totalPoints"] == points_for(bucket, actual_one), (bucket, actual_one)
        assert mine["predictions"] == []             # game 2 has no predictions yet; game 1's are kept
        after_one[bucket] = mine["totalPoints"]
    assert max(after_one.values()) == 10

    # The same over of the new game takes a fresh prediction, and the points add to the old ones.
    for bucket, token in fans.items():
        assert predict(client, token, m, innings=1, over=0, bucket=bucket).status_code == 200
    game_two = _play_until(client, admin_token, m,
                           lambda b: b["game"] == 2 and b["innings"] == 1 and b["over"] == 0 and b["legal"] and b["ball"] == 6)
    actual_two = sum(b["runs"] for b in game_two if b["game"] == 2 and b["innings"] == 1 and b["over"] == 0)
    totals = {}
    for bucket, token in fans.items():
        mine = client.get(f"/api/matches/{m}/predictions", headers=bearer(token)).json()
        assert mine["totalPoints"] == after_one[bucket] + points_for(bucket, actual_two), bucket
        totals[bucket] = mine["totalPoints"]

    # Both games' predictions are stored, every scored one once, and the leaderboard agrees.
    rows = sql("SELECT game, count(*)::int AS n, count(points)::int AS scored FROM predictions "
               "WHERE match_id = %s GROUP BY game ORDER BY game", (m,))
    assert [(r["game"], r["n"], r["scored"]) for r in rows] == [(1, 3, 3), (2, 3, 3)]
    board = client.get(f"/api/matches/{m}/leaderboard").json()["leaderboard"]
    assert sorted(r["points"] for r in board) == sorted(totals.values())
    assert sql("SELECT sum(points)::int AS p FROM scores WHERE match_id = %s", (m,))[0]["p"] == sum(totals.values())
    assert all(r["scored"] == 2 for r in sql("SELECT scored FROM scores WHERE match_id = %s", (m,)))
