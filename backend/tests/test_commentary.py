"""Per-ball commentary: grounding checks, the template fallback, and the background pipeline."""
import asyncio
import json
import random
import time
from datetime import datetime, timezone

import pytest
from websockets.asyncio.client import connect

from app.commentary import build_facts, template_line, validate
from app.engine import new_game_state, next_delivery
from app.llm import LLM, LLMError, llm
from app.simulator import to_ball_json

from .conftest import bearer
from .test_ws import recv_json, snapshot, ws_url

BOARD = {"innings": [{"innings": 1, "team": "Jaipur Jaguars", "runs": 45, "wickets": 2,
                      "overs": "4.3", "runRate": 10.0}],
         "target": None, "runsNeeded": None, "ballsRemaining": None, "result": None}


def sample_ball(**over):
    ball = {"type": "ball", "matchId": "m", "seq": 1, "game": 1, "innings": 1, "over": 4, "ball": 3,
            "label": "4.3", "legal": True, "batter": "R. Verma", "bowler": "Y. Agarwal", "runsBat": 4,
            "extras": 0, "extraType": None, "runs": 4, "wicket": False, "wicketKind": None,
            "dismissed": None, "inningsEnd": False, "gameEnd": False, "commentary": None, "ts": ""}
    ball.update(over)
    return ball


FACTS = build_facts(sample_ball(), BOARD)


def test_facts_carry_only_this_delivery_and_the_score():
    assert FACTS["bowler"] == "Y. Agarwal" and FACTS["runsScored"] == 4 and FACTS["score"] == "45/2"
    assert "wicket" not in FACTS and "extraType" not in FACTS   # empty fields are left out


@pytest.mark.parametrize("text", [
    "Y. Agarwal to R. Verma, FOUR! Jaipur Jaguars 45/2.",
    "Beautifully timed, four runs for R. Verma off Agarwal.",
    "FOUR! Verma finds the gap and Jaipur Jaguars move to 45/2 after 4.3 overs.",
    "Four runs. That is 45 for 2.",
])
def test_grounded_lines_are_accepted(text):
    line, reason = validate(text, FACTS)
    assert line and reason is None


@pytest.mark.parametrize("text,why", [
    ("What a shot, that is 99 for the batter", "numbers"),
    ("Four runs and the 50 comes up for Jaipur Jaguars", "numbers"),
    ("Superb timing from Kohli there", "name"),
    ("Four runs, and Mumbai Indians are in trouble", "name"),
    ("Four runs.\nAnd another line", "single line"),
    ("", "single line"),
    ("word " * 60, "too long"),
])
def test_invented_numbers_names_and_odd_shapes_are_rejected(text, why):
    line, reason = validate(text, FACTS)
    assert line is None and why in reason


def test_the_template_is_always_acceptable_to_the_same_check():
    """Whatever the engine bowls, the fallback line is correct and passes the grounding check."""
    rng = random.Random(7)
    state = new_game_state(1)
    for seq in range(1, 400):
        ball, state = next_delivery(state, 10, rng.random)
        row = dict(ball, seq=seq, commentary=None, created_at=datetime.now(timezone.utc))
        facts = build_facts(to_ball_json("m", row), BOARD)
        line = template_line(facts)
        assert validate(line, facts) == (line, None), (line, facts)


def wait_for(predicate, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("timed out waiting")


def bowl_one(client, admin_token, match):
    r = client.post(f"/api/matches/{match}/simulate", headers=bearer(admin_token), json={"balls": 1})
    assert r.status_code == 200, r.text
    return r.json()["balls"][0]


def stored(sql, match, seq):
    rows = sql("SELECT commentary, commentary_source FROM balls WHERE match_id = %s AND seq = %s", (match, seq))
    return rows[0] if rows and rows[0]["commentary"] else None


def test_a_line_is_written_in_the_background_stored_and_broadcast(
        client, base_url, admin_token, new_match, sql, fake_llm):
    m = new_match()

    async def run():
        async with connect(ws_url(base_url, matchId=m, since=0)) as ws:
            await snapshot(ws)
            ball = await asyncio.to_thread(bowl_one, client, admin_token, m)
            seen = []
            while not any(x["type"] == "commentary" for x in seen):
                seen.append(await recv_json(ws))
            return ball, seen

    ball, seen = asyncio.run(run())
    types = [x["type"] for x in seen]
    assert types.index("ball") < types.index("commentary")        # the ball never waits for its line
    line = next(x for x in seen if x["type"] == "commentary")
    assert line["seq"] == ball["seq"] and line["source"] == "llm" and line["matchId"] == m
    assert line["text"].startswith(f"{ball['bowler']} to {ball['batter']}")

    assert stored(sql, m, ball["seq"]) == {"commentary": line["text"], "commentary_source": "llm"}
    # A fan who reloads gets the same line and knows where it came from.
    replay = client.get(f"/api/matches/{m}/balls?since=0").json()["balls"][0]
    assert replay["commentary"] == line["text"] and replay["commentarySource"] == "llm"
    # What the model was given: the system rules, and JSON facts of this ball only.
    call = fake_llm.calls[-1]
    assert "Use only names and numbers that appear in the JSON" in call["messages"][0]["content"]
    facts = json.loads(call["messages"][1]["content"])
    assert facts["over"] == ball["label"] and facts["bowler"] == ball["bowler"]
    assert "seq" not in facts and "matchId" not in facts

    # A fan who connects later gets the line with the ball.
    replay = client.get(f"/api/matches/{m}/balls").json()["balls"]
    assert replay[0]["commentary"] == line["text"]


def test_the_feed_does_not_wait_for_a_slow_model(client, base_url, admin_token, new_match, sql, fake_llm):
    m = new_match()
    fake_llm.delay = 2.0       # longer than the 1 s timeout the tests configure

    async def run():
        async with connect(ws_url(base_url, matchId=m, since=0)) as ws:
            await snapshot(ws)
            started = time.monotonic()
            await asyncio.to_thread(bowl_one, client, admin_token, m)
            while (await recv_json(ws))["type"] != "ball":
                pass
            return time.monotonic() - started

    assert asyncio.run(run()) < 0.8
    row = wait_for(lambda: stored(sql, m, 1))
    assert row["commentary_source"] == "template"        # the timeout fell back


def test_a_line_with_an_invented_number_or_name_is_replaced_by_the_template(
        client, admin_token, new_match, sql, fake_llm):
    m = new_match()
    fake_llm.responder = lambda payload: {"role": "assistant", "content": "A record 99 for that batter!"}
    bowl_one(client, admin_token, m)
    assert wait_for(lambda: stored(sql, m, 1))["commentary_source"] == "template"

    fake_llm.responder = lambda payload: {"role": "assistant", "content": "Vintage stuff from Kohli."}
    bowl_one(client, admin_token, m)
    row = wait_for(lambda: stored(sql, m, 2))
    assert row["commentary_source"] == "template" and "Kohli" not in row["commentary"]


def test_model_errors_fall_back_and_then_the_breaker_stops_calling_it(
        client, admin_token, new_match, sql, fake_llm):
    m = new_match()
    fake_llm.status = 500
    for _ in range(6):
        bowl_one(client, admin_token, m)
        time.sleep(0.15)
    for seq in range(1, 7):
        assert wait_for(lambda: stored(sql, m, seq))["commentary_source"] == "template"
    # Five failures opened the breaker, so the sixth ball never reached the model.
    assert len(fake_llm.calls) == 5

    fake_llm.status = 200
    llm.reset()   # the pause is 30 s in production
    bowl_one(client, admin_token, m)
    assert wait_for(lambda: stored(sql, m, 7))["commentary_source"] == "llm"


def test_without_an_api_key_every_ball_still_gets_a_template_line(
        client, admin_token, new_match, sql, fake_llm, monkeypatch):
    monkeypatch.setattr(llm, "api_key", None)
    m = new_match()
    bowl_one(client, admin_token, m)
    assert wait_for(lambda: stored(sql, m, 1))["commentary_source"] == "template"
    assert fake_llm.calls == []


def test_the_breaker_opens_and_closes_by_itself():
    now = [0.0]
    model = LLM("http://127.0.0.1:1/v1", "k", "m", 1, 2, breaker_failures=2, breaker_pause_s=30, clock=lambda: now[0])

    async def attempt():
        with pytest.raises(LLMError):
            await model.complete([{"role": "user", "content": "hi"}])

    async def run():
        await attempt(); await attempt()          # two connection failures open the breaker
        assert not model.available
        with pytest.raises(LLMError, match="circuit open"):
            await model.complete([])
        now[0] += 31
        assert model.available                    # after the pause one trial call is allowed
        await model.aclose()
    asyncio.run(run())


def test_model_budget_and_watching_limit_when_the_model_is_used():
    from app import commentary
    ball = {"matchId": "m"}
    watching = {"n": 0}
    try:
        commentary.configure()                                   # defaults: always use the model
        assert all(commentary.use_model_for(ball) for _ in range(20))

        commentary.configure(per_minute=3)                       # a budget: three, then templates
        assert [commentary.use_model_for(ball) for _ in range(5)] == [True, True, True, False, False]

        commentary.configure(only_when_watched=True, watchers=lambda m: watching["n"])
        assert commentary.use_model_for(ball) is False           # nobody has the match open
        watching["n"] = 2
        assert commentary.use_model_for(ball) is True

        commentary.configure(per_minute=1, only_when_watched=True, watchers=lambda m: watching["n"])
        watching["n"] = 0
        assert commentary.use_model_for(ball) is False and commentary.use_model_for(ball) is False
        watching["n"] = 1                                        # unwatched balls did not use the budget
        assert commentary.use_model_for(ball) is True and commentary.use_model_for(ball) is False
    finally:
        commentary.configure()


@pytest.mark.parametrize("kind,expected", [
    ("bowled", "is out, bowled by D. Iyer."),
    ("run out", "is out, run out."),
    ("stumped", "is out, stumped, off D. Iyer."),
    ("caught", "is out, caught, off D. Iyer."),
])
def test_wicket_lines_only_credit_the_bowler_where_that_is_right(kind, expected):
    facts = {"bowler": "D. Iyer", "batter": "G. Reddy", "wicket": True, "dismissed": "O. Malik", "wicketKind": kind}
    assert expected in template_line(facts)
