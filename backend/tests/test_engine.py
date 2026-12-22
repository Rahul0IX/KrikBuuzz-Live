import random

from app.engine import ball_label, new_game_state, next_delivery


def play(games: int, overs: int, seed: int) -> list[dict]:
    rng = random.Random(seed).random
    state = new_game_state(1)
    balls = []
    while state["game"] <= games:
        ball, state = next_delivery(state, overs, rng)
        balls.append(ball)
    return balls


def test_same_seed_gives_same_deliveries():
    assert play(2, 5, 42) == play(2, 5, 42)


def test_runs_are_bat_plus_extras_and_only_wides_and_noballs_are_illegal():
    for b in play(5, 5, 7):
        assert b["runs"] == b["runs_bat"] + b["extras"]
        assert b["legal"] == (b["extra_type"] not in ("wide", "noball"))
        if b["extra_type"] == "wide":
            assert b["runs_bat"] == 0
        if b["wicket"]:
            assert b["runs_bat"] == 0
            assert b["wicket_kind"] and b["dismissed"]


def test_an_over_has_at_most_six_legal_balls_and_ball_counts_0_to_6():
    per_over: dict[tuple, int] = {}
    for b in play(10, 5, 99):
        assert 0 <= b["ball"] <= 6
        key = (b["game"], b["innings"], b["over"])
        per_over[key] = per_over.get(key, 0) + (1 if b["legal"] else 0)
    assert all(n <= 6 for n in per_over.values())


def test_innings_end_on_ten_wickets_last_over_or_completed_chase_then_games_roll_over():
    overs = 4
    innings: dict[tuple, list[dict]] = {}
    for b in play(30, overs, 2024):
        innings.setdefault((b["game"], b["innings"]), []).append(b)

    for (game, inn), balls in innings.items():
        assert sum(1 for b in balls if b["innings_end"]) == 1, f"{game}-{inn} must end exactly once"
        assert balls[-1]["innings_end"], f"{game}-{inn} ends on its last ball"
        wickets = sum(1 for b in balls if b["wicket"])
        legal_balls = sum(1 for b in balls if b["legal"])
        assert wickets <= 10 and legal_balls <= overs * 6
        if inn == 1:
            assert wickets == 10 or legal_balls == overs * 6
        assert balls[-1]["game_end"] == (inn == 2)

    # a successful chase stops on the winning ball
    for game in range(1, 31):
        first, second = innings.get((game, 1)), innings.get((game, 2))
        if not first or not second:
            continue
        target = sum(b["runs"] for b in first) + 1
        total = sum(b["runs"] for b in second)
        if total >= target:
            assert total - second[-1]["runs"] < target


def test_ball_label_uses_cricket_notation():
    assert ball_label({"over": 3, "ball": 2}) == "3.2"
