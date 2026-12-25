"""Ask the match with no model: fixed patterns, fixed tools, fixed sentences."""
import pytest

from app.ask_rules import HELP, route
from app.llm import llm

from .conftest import bearer
from .test_ask import ask, known_match  # noqa: F401  (known_match is a fixture)


@pytest.fixture
def no_model(monkeypatch):
    monkeypatch.setattr(llm, "api_key", None)


@pytest.mark.parametrize("question,tool", [
    ("Who is the top scorer?", "get_top_scorers"),
    ("who scored the most runs", "get_top_scorers"),
    ("What's the score?", "get_scoreboard"),
    ("how many runs do they need?", "get_scoreboard"),
    ("How many wickets have fallen?", "get_wickets"),
    ("who was out", "get_wickets"),
    ("best bowler?", "get_bowling_figures"),
    ("what is the run rate", "get_run_rate"),
    ("required rate?", "get_run_rate"),
    ("runs in over 2", "get_over_summary"),
    ("how many runs in the 3rd over of the chase", "get_over_summary"),
    ("latest balls", "get_recent_balls"),
])
def test_questions_are_routed_to_a_tool(question, tool):
    assert route(question)[0] == tool


@pytest.mark.parametrize("question", [
    "who will win?", "what are the chances of a six", "predict the final score", "tell me a joke",
    "what is the run rate in over 5", "hello", "who is Virat Kohli",
])
def test_questions_the_data_cannot_answer_are_not_routed(question):
    assert route(question) is None


def test_general_knowledge_gets_this_matchs_data_only(client, make_fan, known_match, no_model):
    r = ask(client, make_fan(), known_match, "who is the best batter in the world")
    assert r.status_code == 200
    # It can only report this match's batters, and says so by naming the tool it used.
    assert r.json()["sources"] and r.json()["answer"].startswith("Top scorers:")


def test_the_score_top_scorers_wickets_and_bowling(client, make_fan, known_match, no_model):
    token = make_fan()

    def say(q):
        r = ask(client, token, known_match, q)
        assert r.status_code == 200 and r.json()["mode"] == "rules"
        return r.json()
    assert say("what is the score")["answer"] == "Jaipur Jaguars 15/1 after 1.3 overs (run rate 10.0)."
    top = say("top scorer")
    assert top["answer"] == ("Top scorers: S. Kulkarni (Jaipur Jaguars) 7 off 4 balls, strike rate 175.0; "
                             "R. Verma (Jaipur Jaguars) 7 off 5 balls, strike rate 140.0.")
    assert top["sources"] == [{"tool": "get_top_scorers", "args": {"limit": 3}}]
    assert say("how many wickets")["answer"] == "1 wicket so far: R. Verma (bowled, bowler F. Bose) at 1.2."
    assert say("best bowler")["answer"] == ("Bowling: F. Bose 1/1 off 0.3 overs, economy 2.0; "
                                            "E. Thakur 0/14 off 1.0 overs, economy 14.0.")
    assert say("what is the run rate")["answer"] == "Run rate: Jaipur Jaguars 10.0 after 1.3 overs."


def test_an_over_is_counted_from_one_and_a_missing_over_says_so(client, make_fan, known_match, no_model):
    token = make_fan()
    first = ask(client, token, known_match, "how many runs in over 1").json()["answer"]
    assert first.startswith("Over 1 of innings 1: 14 runs, 0 wickets from 7 deliveries")
    second = ask(client, token, known_match, "runs in over 2").json()["answer"]
    assert second.startswith("Over 2 of innings 1: 1 run, 1 wicket from 3 deliveries")
    assert "has not been bowled" in ask(client, token, known_match, "runs in over 9").json()["answer"]


def test_unknown_questions_get_the_help_line_not_a_guess(client, make_fan, known_match, no_model):
    r = ask(client, make_fan(), known_match, "who will win?")
    assert r.status_code == 200 and r.json() == {"answer": HELP, "sources": [], "mode": "rules"}


def test_an_empty_match_says_nothing_has_been_bowled(client, make_fan, new_match, no_model):
    m = new_match()
    token = make_fan()
    for q in ("top scorer", "score", "wickets", "best bowler", "latest balls"):
        assert "No balls have been bowled yet." in ask(client, token, m, q).json()["answer"], q


def test_login_and_limits_still_apply_without_a_model(client, make_fan, known_match, no_model):
    assert client.post(f"/api/matches/{known_match}/ask", json={"question": "score"}).status_code == 401
    token = make_fan()
    codes = [ask(client, token, known_match, "score").status_code for _ in range(7)]
    assert codes == [200] * 6 + [429]
