"""Innings summary: facts from the stored balls, three checked highlights, fallbacks."""
import asyncio
import json
import time

import pytest
from websockets.asyncio.client import connect

from app import summary
from app.llm import llm

from .conftest import bearer
from .test_ask import DELIVERIES, say
from .test_ws import recv_json, snapshot, ws_url


def load(sql, match_id, ended=True):
    """The same ten deliveries as the Ask tests, with the innings ending on the last one."""
    for seq, x in enumerate(DELIVERIES, start=1):
        last = ended and seq == len(DELIVERIES)
        sql("""INSERT INTO balls (match_id, seq, game, innings, over, ball, legal, batter, bowler, runs_bat,
                                  extras, extra_type, runs, wicket, wicket_kind, dismissed, innings_end)
               VALUES (%s,%s,1,1,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (match_id, seq, x["over"], x["ball"], x["legal"], x["batter"], x["bowler"], x["runs_bat"],
             x["extras"], x["extra_type"], x["runs_bat"] + x["extras"], x["wicket"], x["wicket_kind"],
             x["dismissed"], last))
    sql("UPDATE matches SET last_seq = %s, current_game = 1 WHERE id = %s", (len(DELIVERIES), match_id))


@pytest.fixture
def ended_match(new_match, sql):
    m = new_match()
    load(sql, m)
    return m


def get_summary(client, match):
    return client.get(f"/api/matches/{match}/summary")


FACTS = {
    "team": "Jaipur Jaguars", "innings": 1, "runs": 15, "wickets": 1, "overs": "1.3", "runRate": 10.0,
    "extras": 1, "fours": 1, "sixes": 1,
    "topBatters": [{"name": "S. Kulkarni", "runs": 7, "ballsFaced": 4, "fours": 0, "sixes": 1}],
    "bestBowler": {"name": "F. Bose", "wickets": 1, "runsConceded": 1, "overs": "0.3"},
    "biggestOver": {"overNumber": 1, "runs": 14},
}


def test_the_template_highlights_are_correct_and_pass_the_same_check():
    lines = summary.template_highlights(FACTS)
    assert lines == [
        "S. Kulkarni top-scored for Jaipur Jaguars with 7 off 4 balls, including 1 six.",
        "F. Bose was the pick of the bowlers with 1 wicket for 1 run in 0.3 overs.",
        "The most expensive over was over 1, which went for 14 runs.",
    ]
    assert [summary.check_highlight(x, FACTS) for x in lines] == [None, None, None]
    two_sixes = {**FACTS, "topBatters": [{"name": "R. Verma", "runs": 21, "ballsFaced": 8, "fours": 2, "sixes": 2}]}
    assert "including 2 fours and 2 sixes." in summary.template_highlights(two_sixes)[0]
    with_result = summary.template_highlights({**FACTS, "result": "Pune Panthers won by 3 wickets"})
    assert with_result[2] == "Pune Panthers won by 3 wickets."


def test_the_highlights_reply_must_be_exactly_three_strings():
    ok = json.dumps({"highlights": ["a", "b", "c"]})
    assert summary.parse_highlights(ok) == ["a", "b", "c"]
    assert summary.parse_highlights("```json\n" + ok + "\n```") == ["a", "b", "c"]
    for bad in ('{"highlights": ["a", "b"]}', '{"highlights": ["a", "b", "c", "d"]}',
                '{"highlights": ["a", "b", 3]}', '["a", "b", "c"]', "not json", ""):
        assert summary.parse_highlights(bad) is None


def test_the_facts_come_from_the_stored_balls(client, ended_match, fake_llm):
    r = get_summary(client, ended_match)
    assert r.status_code == 200
    facts = json.loads(fake_llm.calls[0]["messages"][-1]["content"])
    assert facts == {
        "team": "Jaipur Jaguars", "innings": 1, "runs": 15, "wickets": 1, "overs": "1.3", "runRate": 10.0,
        "extras": 1, "fours": 1, "sixes": 1,
        "topBatters": [{"name": "S. Kulkarni", "runs": 7, "ballsFaced": 4, "fours": 0, "sixes": 1},
                       {"name": "R. Verma", "runs": 7, "ballsFaced": 5, "fours": 1, "sixes": 0}],
        "bestBowler": {"name": "F. Bose", "wickets": 1, "runsConceded": 1, "overs": "0.3"},
        "biggestOver": {"overNumber": 1, "runs": 14},
    }
    assert "Use only names and numbers that appear in the JSON" in fake_llm.calls[0]["messages"][0]["content"]


def test_a_finished_innings_gets_three_checked_highlights_once(client, ended_match, fake_llm):
    body = get_summary(client, ended_match).json()
    [item] = body["summaries"]
    assert (item["innings"], item["team"], item["runs"], item["wickets"], item["overs"]) == (
        1, "Jaipur Jaguars", 15, 1, "1.3")
    assert len(item["highlights"]) == 3 and item["source"] == "llm"
    assert item["highlights"][0] == "S. Kulkarni made 7 for Jaipur Jaguars."
    calls = len(fake_llm.calls)
    assert get_summary(client, ended_match).json() == body    # stored: no second model call
    assert len(fake_llm.calls) == calls


def test_a_match_with_no_finished_innings_has_no_summary(client, new_match, sql, fake_llm):
    assert get_summary(client, new_match()).json() == {"summaries": []}
    m = new_match()
    load(sql, m, ended=False)
    assert get_summary(client, m).json() == {"summaries": []}
    assert fake_llm.calls == []
    assert get_summary(client, "nope").status_code == 404


def reply(highlights):
    return lambda payload: {"role": "assistant", "content": json.dumps({"highlights": highlights})}


def test_a_highlight_with_an_invented_number_or_name_is_replaced(client, ended_match, fake_llm):
    fake_llm.responder = reply([
        "S. Kulkarni smashed 7 in the innings.",         # fine
        "F. Bose took 9 wickets.",                       # 9 is not in the facts
        "A masterclass that Kohli would admire.",        # Kohli is not in the facts
    ])
    [item] = get_summary(client, ended_match).json()["summaries"]
    plain = summary.template_highlights(FACTS)
    assert item["source"] == "mixed"
    assert item["highlights"] == ["S. Kulkarni smashed 7 in the innings.", plain[1], plain[2]]


@pytest.mark.parametrize("content", ["not json", '{"highlights": ["only one"]}', ""])
def test_an_unusable_reply_falls_back_to_templates(client, ended_match, fake_llm, content):
    fake_llm.responder = lambda payload: {"role": "assistant", "content": content}
    [item] = get_summary(client, ended_match).json()["summaries"]
    assert item["source"] == "template" and item["highlights"] == summary.template_highlights(FACTS)


def test_a_model_error_or_no_key_still_gives_three_highlights(client, new_match, sql, fake_llm, monkeypatch):
    m = new_match(); load(sql, m)
    fake_llm.status = 500
    [item] = get_summary(client, m).json()["summaries"]
    assert item["source"] == "template" and len(item["highlights"]) == 3

    fake_llm.status = 200
    monkeypatch.setattr(llm, "api_key", None)
    m2 = new_match(); load(sql, m2)
    [item] = get_summary(client, m2).json()["summaries"]
    assert item["source"] == "template" and len(fake_llm.calls) == 1


def test_the_summary_is_pushed_when_an_innings_ends(client, base_url, admin_token, new_match, fake_llm):
    m = new_match(overs=2)     # two overs: the first innings ends within about 14 deliveries

    async def run():
        async with connect(ws_url(base_url, matchId=m, since=0)) as ws:
            await snapshot(ws)
            def bowl_the_innings():
                while True:   # one ball at a time, stopping when the innings ends
                    ball = client.post(f"/api/matches/{m}/simulate", headers=bearer(admin_token),
                                       json={"balls": 1}).json()["balls"][0]
                    if ball["inningsEnd"]:
                        return
            await asyncio.to_thread(bowl_the_innings)
            while True:
                message = await recv_json(ws, timeout=15)
                if message["type"] == "innings_summary":
                    return message

    pushed = asyncio.run(run())
    assert pushed["matchId"] == m and pushed["innings"] == 1 and len(pushed["highlights"]) == 3
    stored = get_summary(client, m).json()["summaries"]
    assert pushed in stored


def test_nothing_is_spent_on_a_summary_when_nobody_is_watching():
    watching = {"n": 0}
    ball = {"matchId": "m", "inningsEnd": True, "game": 1, "innings": 1, "seq": 1}
    try:
        summary.configure(only_when_watched=True, watchers=lambda m: watching["n"])
        assert summary.nobody_watching("m")
        asyncio.run(summary.on_ball(ball))
        assert not summary._pending                      # no task, so no model call
        watching["n"] = 1
        assert not summary.nobody_watching("m")
        summary.configure()                              # off: the default for the other tests
        assert not summary.nobody_watching("m")
    finally:
        summary.configure()
