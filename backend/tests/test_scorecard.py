"""The scorecard's cricket rules on hand-made deliveries, and its agreement with the scoreboard."""
from app.engine import TEAMS
from app.scorecard import _innings_card, ball_token

A = TEAMS["A"]["players"]          # game 1, innings 1: Jaipur Jaguars bat
B = TEAMS["B"]["players"]


def ball(n, over, legal_no, batter, bowler, runs_bat=0, extras=0, typ=None, wicket=False, kind=None, dismissed=None,
         legal=True, end=False):
    return {"seq": n, "game": 1, "innings": 1, "over": over, "ball": legal_no, "legal": legal, "batter": batter,
            "bowler": bowler, "runs_bat": runs_bat, "extras": extras, "extra_type": typ, "runs": runs_bat + extras,
            "wicket": wicket, "wicket_kind": kind, "dismissed": dismissed, "innings_end": end}


def card(*balls):
    return _innings_card(1, 1, list(balls))


def batter(c, name):
    return next(b for b in c["batting"] if b["name"] == name)


def bowler(c, name):
    return next(b for b in c["bowling"] if b["name"] == name)


def test_a_wide_is_not_faced_but_a_no_ball_and_byes_are():
    c = card(ball(1, 0, 0, A[0], B[6], extras=1, typ="wide", legal=False),
             ball(2, 0, 1, A[0], B[6], runs_bat=4, extras=1, typ="noball", legal=False),
             ball(3, 0, 1, A[0], B[6], extras=2, typ="bye"),
             ball(4, 0, 2, A[0], B[6], runs_bat=1))
    v = batter(c, A[0])
    assert (v["runs"], v["balls"], v["fours"]) == (5, 3, 1)            # wide not faced; no-ball, bye, single are
    assert c["runs"] == 1 + 5 + 2 + 1 and c["legalBalls"] == 2
    assert c["extras"] == {"total": 4, "wides": 1, "noBalls": 1, "byes": 2, "legByes": 0}


def test_the_bowler_is_charged_for_wides_and_no_balls_but_not_byes():
    c = card(ball(1, 0, 0, A[0], B[6], extras=1, typ="wide", legal=False),
             ball(2, 0, 1, A[0], B[6], extras=2, typ="legbye"),
             ball(3, 0, 2, A[0], B[6], runs_bat=6))
    b = bowler(c, B[6])
    assert (b["runs"], b["overs"], b["wides"]) == (7, "0.2", 1)         # 1 wide + 6 off the bat, byes excluded
    assert b["economy"] == 21.0


def test_a_maiden_needs_six_legal_balls_and_nothing_conceded():
    six_dots = [ball(i, 0, i, A[0], B[6]) for i in range(1, 7)]
    c = card(*six_dots, *[ball(10 + i, 1, i, A[0], B[7]) for i in range(1, 6)], ball(20, 1, 6, A[0], B[7], runs_bat=1))
    assert bowler(c, B[6])["maidens"] == 1 and bowler(c, B[7])["maidens"] == 0
    wide_over = card(*[ball(i, 0, i, A[0], B[6]) for i in range(1, 6)], ball(8, 0, 5, A[0], B[6], extras=1, typ="wide", legal=False),
                     ball(9, 0, 6, A[0], B[6]))
    assert bowler(wide_over, B[6])["maidens"] == 0                       # a wide spoils a maiden


def test_wickets_dismissals_fall_of_wickets_and_run_outs():
    c = card(ball(1, 0, 1, A[0], B[6], runs_bat=2),
             ball(2, 0, 2, A[0], B[6], wicket=True, kind="bowled", dismissed=A[0]),
             ball(3, 0, 3, A[2], B[6], runs_bat=1),
             ball(4, 0, 4, A[1], B[6], wicket=True, kind="run out", dismissed=A[1]))
    assert batter(c, A[0])["out"] == f"b {B[6]}" and batter(c, A[1])["out"] == "run out"
    from app.scorecard import _how_out
    assert _how_out("caught", "D. Iyer") == "caught, b D. Iyer" and _how_out("lbw", "D. Iyer") == "lbw b D. Iyer"
    assert _how_out("stumped", "D. Iyer") == "stumped, b D. Iyer"
    assert bowler(c, B[6])["wickets"] == 1                                # the run out is not the bowler's
    assert c["fallOfWickets"] == [{"score": 2, "wicket": 1, "name": A[0], "over": "0.2"},
                                  {"score": 3, "wicket": 2, "name": A[1], "over": "0.4"}]
    assert [b["name"] for b in c["batting"]] == A[:4]                    # two openers + two replacements
    assert c["yetToBat"] == A[4:]


def test_who_is_at_the_crease_and_on_strike():
    c = card(ball(1, 0, 1, A[0], B[6], runs_bat=1))                      # single: the other opener is now on strike
    assert (batter(c, A[1])["onStrike"], batter(c, A[0])["onStrike"]) == (True, False)
    assert {b["name"] for b in c["batting"] if b["atCrease"]} == {A[0], A[1]}
    c = card(*[ball(i, 0, i, A[0], B[6]) for i in range(1, 7)])          # end of an over: strike changes
    assert batter(c, A[1])["onStrike"] is True
    c = card(ball(1, 0, 1, A[0], B[6], wicket=True, kind="caught", dismissed=A[0]))
    assert batter(c, A[2])["onStrike"] is True and batter(c, A[0])["atCrease"] is False


def test_partnership_resets_at_a_wicket_and_ignores_wides_in_balls_faced():
    c = card(ball(1, 0, 1, A[0], B[6], runs_bat=4),
             ball(2, 0, 2, A[0], B[6], wicket=True, kind="lbw", dismissed=A[0]),
             ball(3, 0, 3, A[2], B[6], runs_bat=1),
             ball(4, 0, 3, A[1], B[6], extras=1, typ="wide", legal=False),
             ball(5, 0, 4, A[1], B[6], runs_bat=2))
    assert (c["partnership"]["runs"], c["partnership"]["balls"]) == (4, 2)     # the wide is runs, not a ball faced
    assert sorted(c["partnership"]["batters"]) == sorted([A[1], A[2]])


def test_a_finished_innings_has_nobody_at_the_crease():
    c = card(ball(1, 0, 1, A[0], B[6], runs_bat=1, end=True))
    assert c["complete"] and c["partnership"] is None and c["yetToBat"] == [] and c["currentBowler"] is None
    assert all(not b["atCrease"] for b in c["batting"])


def test_over_by_over_balls_and_tokens():
    c = card(ball(1, 0, 1, A[0], B[6], runs_bat=4), ball(2, 0, 1, A[0], B[6], extras=1, typ="wide", legal=False),
             ball(3, 0, 2, A[0], B[6], wicket=True, kind="bowled", dismissed=A[0]))
    over = c["overByOver"][0]
    assert [t["text"] for t in over["balls"]] == ["4", "Wd", "W"] and over["runs"] == 5 and over["wickets"] == 1
    assert ball_token(ball(9, 0, 1, A[0], B[6], runs_bat=6))["kind"] == "six"
    assert ball_token(ball(9, 0, 1, A[0], B[6], runs_bat=4, extras=1, typ="noball", legal=False))["text"] == "Nb+4"
    assert ball_token(ball(9, 0, 1, A[0], B[6], extras=2, typ="legbye"))["text"] == "2Lb"


def test_batters_shots_list_matches_balls_faced():
    c = card(ball(1, 0, 1, A[0], B[6], runs_bat=1), ball(2, 0, 1, A[1], B[6], extras=1, typ="wide", legal=False),
             ball(3, 0, 2, A[1], B[6], runs_bat=6))
    assert [s["text"] for s in batter(c, A[0])["shots"]] == ["1"] and [s["text"] for s in batter(c, A[1])["shots"]] == ["6"]


# ---- through the API ------------------------------------------------------------------------------------

def test_unknown_match_is_404_and_an_empty_match_has_no_innings(client, new_match):
    assert client.get("/api/matches/no-such/scorecard").status_code == 404
    assert client.get(f"/api/matches/{new_match()}/scorecard").json()["innings"] == []


def test_the_scorecard_always_agrees_with_the_scoreboard(client, new_match, admin_token):
    from .conftest import bearer
    m = new_match(overs=5)
    client.post(f"/api/matches/{m}/simulate", headers=bearer(admin_token), json={"balls": 36})
    client.post(f"/api/matches/{m}/simulate", headers=bearer(admin_token), json={"balls": 36})
    for _ in range(3):
        client.post(f"/api/matches/{m}/simulate", headers=bearer(admin_token), json={"balls": 26})
        board = client.get(f"/api/matches/{m}/scoreboard").json()
        card = client.get(f"/api/matches/{m}/scorecard").json()
        assert card["seq"] == board["seq"] and len(card["innings"]) == len([i for i in board["innings"] if i["runs"] or i["legalBalls"]])
        for b_inn, c_inn in zip(board["innings"], card["innings"]):
            assert (c_inn["runs"], c_inn["wickets"], c_inn["overs"], c_inn["runRate"]) == (
                b_inn["runs"], b_inn["wickets"], b_inn["overs"], b_inn["runRate"])
            assert c_inn["extras"]["total"] == b_inn["extras"]
            assert sum(b["runs"] for b in c_inn["batting"]) + c_inn["extras"]["total"] == c_inn["runs"]
            assert sum(o["runs"] for o in c_inn["overByOver"]) == c_inn["runs"]
            assert len(c_inn["fallOfWickets"]) == c_inn["wickets"]
            byes = c_inn["extras"]["byes"] + c_inn["extras"]["legByes"]
            assert sum(w["runs"] for w in c_inn["bowling"]) + byes == c_inn["runs"]
            run_outs = sum(1 for f in c_inn["fallOfWickets"] if next(
                b for b in c_inn["batting"] if b["name"] == f["name"])["out"] == "run out")
            assert sum(w["wickets"] for w in c_inn["bowling"]) + run_outs == c_inn["wickets"]
            if not c_inn["complete"] and c_inn["runs"]:
                assert len([b for b in c_inn["batting"] if b["atCrease"]]) == 2
                assert sum(1 for b in c_inn["batting"] if b["onStrike"]) == 1
                assert len(c_inn["batting"]) + len(c_inn["yetToBat"]) == 11
