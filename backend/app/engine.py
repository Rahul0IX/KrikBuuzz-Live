"""Pure ball generator. No I/O: given a match state and a random source it returns the
next delivery and the next state. The simulator stores both together."""
import random
from typing import Callable

TEAMS = {
    "A": {
        "name": "Jaipur Jaguars",
        "players": ["R. Verma", "S. Kulkarni", "A. Nair", "V. Bhatt", "K. Rao", "M. Joshi",
                    "P. Desai", "T. Menon", "D. Iyer", "N. Chopra", "H. Saxena"],
    },
    "B": {
        "name": "Pune Panthers",
        "players": ["I. Patil", "G. Reddy", "L. Sinha", "O. Malik", "B. Pillai", "C. Gill",
                    "E. Thakur", "F. Bose", "J. Kapoor", "U. Shetty", "Y. Agarwal"],
    },
}

WICKET_KINDS = ["bowled", "caught", "caught", "lbw", "run out", "stumped"]

# (outcome, weight). Weights are normalised, so they need not sum to 1.
OUTCOMES = [
    ("dot", 0.34), ("1", 0.27), ("2", 0.08), ("3", 0.008), ("4", 0.115), ("6", 0.06),
    ("wicket", 0.045), ("wide", 0.04), ("noball", 0.012), ("bye", 0.01), ("legbye", 0.01),
]

Rng = Callable[[], float]


def _pick_weighted(rng: Rng, table) -> object:
    total = sum(w for _, w in table)
    x = rng() * total
    for value, weight in table:
        x -= weight
        if x < 0:
            return value
    return table[-1][0]


def new_game_state(game: int = 1) -> dict:
    """State at the first ball of a game. Teams alternate who bats first."""
    return {
        "game": game,
        "innings": 1,
        "over": 0,
        "legal": 0,          # legal balls bowled so far in the current over
        "runs": 0,
        "wickets": 0,
        "striker": 0,
        "non_striker": 1,
        "next_batter": 2,
        "batting_team": "A" if game % 2 == 1 else "B",
        "target": None,      # set for innings 2
    }


def bowling_team_of(batting_team: str) -> str:
    return "B" if batting_team == "A" else "A"


def next_delivery(state: dict, overs_per_innings: int, rng: Rng = random.random):
    """Return (ball, next_state).

    next_state is ready for the following delivery: when this ball ends an innings it already
    points at the start of the next innings (or the next game)."""
    batting = TEAMS[state["batting_team"]]["players"]
    bowling = TEAMS[bowling_team_of(state["batting_team"])]["players"]
    batter = batting[state["striker"]]
    bowler = bowling[6 + (state["over"] % 5)]

    kind = _pick_weighted(rng, OUTCOMES)
    runs_bat = 0
    extras = 0
    extra_type = None
    legal = True
    wicket = False
    wicket_kind = None
    dismissed = None
    running = 0  # runs the batters physically ran, for strike rotation

    if kind == "dot":
        pass
    elif kind in ("1", "2", "3", "4", "6"):
        runs_bat = int(kind)
        running = runs_bat
    elif kind == "wicket":
        wicket = True
        wicket_kind = WICKET_KINDS[int(rng() * len(WICKET_KINDS))]
        dismissed = batter
    elif kind == "wide":
        legal, extras, extra_type = False, 1, "wide"
    elif kind == "noball":
        legal, extras, extra_type = False, 1, "noball"
        runs_bat = _pick_weighted(rng, [(0, 0.5), (1, 0.2), (4, 0.2), (6, 0.1)])
        running = runs_bat
    elif kind in ("bye", "legbye"):
        extras = _pick_weighted(rng, [(1, 0.7), (2, 0.3)])
        extra_type = kind
        running = extras
    else:  # pragma: no cover - the table above is closed
        raise ValueError(f"unknown outcome {kind}")

    runs = runs_bat + extras
    legal_after = state["legal"] + (1 if legal else 0)
    nxt = dict(state)
    nxt["runs"] = state["runs"] + runs
    nxt["legal"] = legal_after

    if wicket:
        nxt["wickets"] += 1
        if nxt["wickets"] < 10:
            nxt["striker"] = nxt["next_batter"]
            nxt["next_batter"] += 1
    elif running % 2 == 1:
        nxt["striker"], nxt["non_striker"] = nxt["non_striker"], nxt["striker"]

    over_complete = False
    if legal_after == 6:
        over_complete = True
        nxt["over"] += 1
        nxt["legal"] = 0
        nxt["striker"], nxt["non_striker"] = nxt["non_striker"], nxt["striker"]

    all_out = nxt["wickets"] >= 10
    overs_done = over_complete and nxt["over"] >= overs_per_innings
    chased = state["innings"] == 2 and nxt["runs"] >= state["target"]
    innings_end = all_out or overs_done or chased
    game_end = innings_end and state["innings"] == 2

    ball = {
        "game": state["game"],
        "innings": state["innings"],
        "over": state["over"],
        "ball": legal_after,
        "legal": legal,
        "batter": batter,
        "bowler": bowler,
        "runs_bat": runs_bat,
        "extras": extras,
        "extra_type": extra_type,
        "runs": runs,
        "wicket": wicket,
        "wicket_kind": wicket_kind,
        "dismissed": dismissed,
        "innings_end": innings_end,
        "game_end": game_end,
    }

    following = nxt
    if innings_end and state["innings"] == 1:
        following = {
            **new_game_state(state["game"]),
            "innings": 2,
            "batting_team": bowling_team_of(state["batting_team"]),
            "target": nxt["runs"] + 1,
        }
    elif game_end:
        following = new_game_state(state["game"] + 1)

    return ball, following


def ball_label(ball: dict) -> str:
    """Cricket notation, e.g. "3.2" for the second legal ball of the fourth over."""
    return f"{ball['over']}.{ball['ball']}"
