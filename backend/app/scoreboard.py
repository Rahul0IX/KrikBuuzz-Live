"""Scoreboard maths. Always computed from the stored balls, never from a running counter,
so it is correct to the ball: overs count legal balls only, wides and no-balls add runs but
do not advance the over."""
from .db import fetch_all, fetch_one
from .engine import TEAMS

WICKETS_IN_INNINGS = 10


def overs_text(legal_balls: int) -> str:
    return f"{legal_balls // 6}.{legal_balls % 6}"


def run_rate(runs: int, legal_balls: int) -> float:
    return round(runs * 6 / legal_balls, 2) if legal_balls else 0.0


def batting_team_name(game: int, innings: int) -> str:
    first = "A" if game % 2 == 1 else "B"
    team = first if innings == 1 else ("B" if first == "A" else "A")
    return TEAMS[team]["name"]


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _innings_json(game: int, agg: dict) -> dict:
    return {
        "innings": agg["innings"],
        "team": batting_team_name(game, agg["innings"]),
        "runs": agg["runs"],
        "wickets": agg["wickets"],
        "legalBalls": agg["legal_balls"],
        "overs": overs_text(agg["legal_balls"]),
        "runRate": run_rate(agg["runs"], agg["legal_balls"]),
        "extras": agg["extras"],
        "complete": bool(agg["complete"]),
    }


def build_scoreboard(match_id: str, overs_per_innings: int, game: int, aggs: list[dict], seq: int) -> dict:
    """Pure function: per-innings aggregates in, scoreboard out."""
    by_innings = {a["innings"]: a for a in aggs}
    innings = [_innings_json(game, by_innings[i]) for i in sorted(by_innings)]

    first = by_innings.get(1)
    second = by_innings.get(2)
    target = None
    runs_needed = balls_remaining = required_rate = None
    result = None

    if first and first["complete"]:
        target = first["runs"] + 1
        if second is None:
            # Innings 2 has not started: show an empty line so the target has a home.
            innings.append(_innings_json(game, {
                "innings": 2, "runs": 0, "wickets": 0, "legal_balls": 0, "extras": 0, "complete": False}))
        elif not second["complete"]:
            runs_needed = target - second["runs"]
            balls_remaining = overs_per_innings * 6 - second["legal_balls"]
            required_rate = round(runs_needed * 6 / balls_remaining, 2) if balls_remaining > 0 else None
        else:
            chasing = batting_team_name(game, 2)
            setting = batting_team_name(game, 1)
            if second["runs"] >= target:
                result = f"{chasing} won by {_plural(WICKETS_IN_INNINGS - second['wickets'], 'wicket')}"
            elif second["runs"] == target - 1:
                result = "Match tied"
            else:
                result = f"{setting} won by {_plural(target - 1 - second['runs'], 'run')}"

    return {
        "type": "scoreboard",
        "matchId": match_id,
        "seq": seq,
        "game": game,
        "oversPerInnings": overs_per_innings,
        "innings": innings,
        "target": target,
        "runsNeeded": runs_needed,
        "ballsRemaining": balls_remaining,
        "requiredRate": required_rate,
        "status": "complete" if result else "in_progress",
        "result": result,
    }


async def get_scoreboard(match_id: str, upto_seq: int | None = None) -> dict | None:
    """Scoreboard for the game of the latest ball (so a finished game's result stays visible until
    the next game's first ball), counting only balls up to `upto_seq` when given.
    Returns None if the match does not exist."""
    match = await fetch_one("SELECT overs, last_seq FROM matches WHERE id = %s", (match_id,))
    if match is None:
        return None
    cap = match["last_seq"] if upto_seq is None else min(upto_seq, match["last_seq"])

    latest = await fetch_one(
        "SELECT seq, game FROM balls WHERE match_id = %s AND seq <= %s ORDER BY seq DESC LIMIT 1",
        (match_id, cap),
    )
    if latest is None:
        return build_scoreboard(match_id, match["overs"], 1, [], 0)

    aggs = await fetch_all(
        """SELECT innings,
                  SUM(runs)::int                       AS runs,
                  (COUNT(*) FILTER (WHERE wicket))::int AS wickets,
                  (COUNT(*) FILTER (WHERE legal))::int  AS legal_balls,
                  SUM(extras)::int                     AS extras,
                  BOOL_OR(innings_end)                 AS complete
             FROM balls
            WHERE match_id = %s AND game = %s AND seq <= %s
            GROUP BY innings ORDER BY innings""",
        (match_id, latest["game"], cap),
    )
    return build_scoreboard(match_id, match["overs"], latest["game"], aggs, latest["seq"])
