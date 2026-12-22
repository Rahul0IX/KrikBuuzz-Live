from app.scoreboard import build_scoreboard, overs_text, run_rate

from .conftest import bearer


def agg(innings, runs, wickets, legal_balls, extras=0, complete=False):
    return {"innings": innings, "runs": runs, "wickets": wickets, "legal_balls": legal_balls,
            "extras": extras, "complete": complete}


def test_overs_count_legal_balls_only():
    assert overs_text(0) == "0.0"
    assert overs_text(13) == "2.1"
    assert overs_text(36) == "6.0"


def test_run_rate_is_runs_per_over_rounded_and_safe_at_zero():
    assert run_rate(20, 13) == 9.23
    assert run_rate(0, 0) == 0.0
    assert run_rate(6, 6) == 6.0


def test_first_innings_in_progress_has_no_target():
    board = build_scoreboard("m", 20, 1, [agg(1, 45, 2, 32, extras=3)], seq=32)
    assert board["target"] is None and board["result"] is None
    inn = board["innings"][0]
    assert (inn["runs"], inn["wickets"], inn["overs"], inn["runRate"]) == (45, 2, "5.2", 8.44)
    assert inn["team"] == "Jaipur Jaguars"   # odd games: team A bats first


def test_even_games_have_the_other_team_batting_first():
    board = build_scoreboard("m", 20, 2, [agg(1, 10, 0, 6)], seq=6)
    assert board["innings"][0]["team"] == "Pune Panthers"


def test_chase_in_progress_reports_target_and_required_rate():
    board = build_scoreboard("m", 20, 1, [agg(1, 150, 6, 120, complete=True), agg(2, 100, 2, 60)], seq=200)
    assert board["target"] == 151
    assert board["runsNeeded"] == 51
    assert board["ballsRemaining"] == 60
    assert board["requiredRate"] == 5.1
    assert board["status"] == "in_progress" and board["result"] is None


def test_second_innings_placeholder_appears_when_the_first_is_done():
    board = build_scoreboard("m", 5, 1, [agg(1, 40, 10, 22, complete=True)], seq=23)
    assert len(board["innings"]) == 2
    assert board["innings"][1]["runs"] == 0 and board["innings"][1]["innings"] == 2
    assert board["target"] == 41


def test_results():
    chased = build_scoreboard("m", 5, 1, [agg(1, 40, 10, 22, complete=True), agg(2, 41, 7, 25, complete=True)], 60)
    assert chased["result"] == "Pune Panthers won by 3 wickets" and chased["status"] == "complete"

    defended = build_scoreboard("m", 5, 1, [agg(1, 40, 5, 30, complete=True), agg(2, 33, 10, 28, complete=True)], 60)
    assert defended["result"] == "Jaipur Jaguars won by 7 runs"

    tied = build_scoreboard("m", 5, 1, [agg(1, 40, 5, 30, complete=True), agg(2, 40, 10, 28, complete=True)], 60)
    assert tied["result"] == "Match tied"

    one_wicket = build_scoreboard("m", 5, 1, [agg(1, 40, 5, 30, complete=True), agg(2, 41, 9, 30, complete=True)], 60)
    assert one_wicket["result"] == "Pune Panthers won by 1 wicket"


def test_empty_match_has_a_zero_scoreboard():
    board = build_scoreboard("m", 5, 1, [], 0)
    assert board["innings"] == [] and board["seq"] == 0


def test_scoreboard_endpoint_matches_a_brute_force_count_of_the_stored_balls(client, admin_token):
    # 150 balls on the 5-over practice match crosses several innings and games.
    for _ in range(3):
        client.post("/api/matches/practice/simulate", headers=bearer(admin_token), json={"balls": 50})

    board = client.get("/api/matches/practice/scoreboard").json()
    data = client.get("/api/matches/practice/balls", params={"since": 0}).json()
    latest_game = data["balls"][-1]["game"]
    assert board["game"] == latest_game and board["seq"] == data["balls"][-1]["seq"]

    for inn in board["innings"]:
        rows = [b for b in data["balls"] if b["game"] == latest_game and b["innings"] == inn["innings"]]
        if not rows:
            continue
        assert inn["runs"] == sum(b["runsBat"] + b["extras"] for b in rows)
        assert inn["wickets"] == sum(1 for b in rows if b["wicket"])
        legal = sum(1 for b in rows if b["legal"])
        assert inn["legalBalls"] == legal
        assert inn["overs"] == f"{legal // 6}.{legal % 6}"
        assert inn["extras"] == sum(b["extras"] for b in rows)
        assert inn["complete"] == any(b["inningsEnd"] for b in rows)


def test_scoreboard_unknown_match_is_404(client):
    assert client.get("/api/matches/nope/scoreboard").status_code == 404
