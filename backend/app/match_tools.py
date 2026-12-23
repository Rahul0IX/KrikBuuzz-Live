"""The fixed set of questions "Ask the match" can put to the database.

The model never writes SQL and never sees a table. It can only pick one of these tools and fill in
its few typed arguments; each tool runs a fixed, parameterised query for one match and returns plain
numbers and names. Everything the model says in an answer must come from what these return.

Tool names are constants in TOOLS below, so they can be renamed in one place."""
from .db import fetch_all, fetch_one
from .scoreboard import batting_team_name, get_scoreboard, overs_text, run_rate

MAX_LIST = 5


async def _current_game(match_id: str) -> int | None:
    row = await fetch_one("SELECT game FROM balls WHERE match_id = %s ORDER BY seq DESC LIMIT 1", (match_id,))
    return row["game"] if row else None


def _innings_arg(args: dict) -> int | None:
    value = args.get("innings")
    if value is None:
        return None
    if isinstance(value, bool) or value not in (1, 2):
        raise ValueError("innings must be 1 or 2")
    return value


def _limit_arg(args: dict, default: int = 3, maximum: int = MAX_LIST) -> int:
    value = args.get("limit", default)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"limit must be an integer from 1 to {maximum}")
    return value


async def scoreboard(match_id: str, args: dict) -> dict:
    board = await get_scoreboard(match_id)
    if board is None or not board["innings"] or board["innings"][0]["legalBalls"] == 0:
        return {"note": "No balls have been bowled yet."}
    keep = ("team", "runs", "wickets", "overs", "runRate", "extras", "complete")
    return {
        "innings": [{"innings": i["innings"], **{k: i[k] for k in keep}} for i in board["innings"]],
        "target": board["target"], "runsNeeded": board["runsNeeded"],
        "ballsRemaining": board["ballsRemaining"], "requiredRate": board["requiredRate"],
        "result": board["result"],
    }


async def run_rate_tool(match_id: str, args: dict) -> dict:
    innings = _innings_arg(args)
    board = await scoreboard(match_id, {})
    if "note" in board:
        return board
    lines = [{"innings": i["innings"], "team": i["team"], "runRate": i["runRate"], "overs": i["overs"]}
             for i in board["innings"] if innings in (None, i["innings"])]
    return {"runRates": lines, "requiredRate": board["requiredRate"]}


async def top_scorers(match_id: str, args: dict) -> dict:
    innings, limit = _innings_arg(args), _limit_arg(args)
    game = await _current_game(match_id)
    if game is None:
        return {"note": "No balls have been bowled yet."}
    rows = await fetch_all(
        """SELECT innings, batter,
                  SUM(runs_bat)::int AS runs,
                  (COUNT(*) FILTER (WHERE extra_type IS DISTINCT FROM 'wide'))::int AS balls,
                  (COUNT(*) FILTER (WHERE runs_bat = 4))::int AS fours,
                  (COUNT(*) FILTER (WHERE runs_bat = 6))::int AS sixes
             FROM balls
            WHERE match_id = %s AND game = %s AND (%s::int IS NULL OR innings = %s)
            GROUP BY innings, batter
            ORDER BY runs DESC, balls, batter
            LIMIT %s""",
        (match_id, game, innings, innings, limit),
    )
    return {"batters": [{
        "name": r["batter"], "team": batting_team_name(game, r["innings"]), "innings": r["innings"],
        "runs": r["runs"], "ballsFaced": r["balls"], "fours": r["fours"], "sixes": r["sixes"],
        "strikeRate": round(r["runs"] * 100 / r["balls"], 1) if r["balls"] else 0.0,
    } for r in rows]}


async def wickets(match_id: str, args: dict) -> dict:
    innings = _innings_arg(args)
    game = await _current_game(match_id)
    if game is None:
        return {"note": "No balls have been bowled yet."}
    rows = await fetch_all(
        """SELECT innings, over, ball, dismissed, wicket_kind, bowler
             FROM balls
            WHERE match_id = %s AND game = %s AND wicket AND (%s::int IS NULL OR innings = %s)
            ORDER BY seq""",
        (match_id, game, innings, innings),
    )
    return {"totalWickets": len(rows), "wickets": [{
        "innings": r["innings"], "over": f"{r['over']}.{r['ball']}", "batter": r["dismissed"],
        "how": r["wicket_kind"],
        # A run out is not credited to the bowler.
        "bowler": None if r["wicket_kind"] == "run out" else r["bowler"],
    } for r in rows[-10:]]}


async def bowling_figures(match_id: str, args: dict) -> dict:
    innings, limit = _innings_arg(args), _limit_arg(args)
    game = await _current_game(match_id)
    if game is None:
        return {"note": "No balls have been bowled yet."}
    rows = await fetch_all(
        """SELECT innings, bowler,
                  (COUNT(*) FILTER (WHERE legal))::int AS legal_balls,
                  -- byes and leg byes are not charged to the bowler
                  SUM(CASE WHEN extra_type IN ('bye', 'legbye') THEN 0 ELSE runs END)::int AS conceded,
                  (COUNT(*) FILTER (WHERE wicket AND wicket_kind <> 'run out'))::int AS wickets
             FROM balls
            WHERE match_id = %s AND game = %s AND (%s::int IS NULL OR innings = %s)
            GROUP BY innings, bowler
            ORDER BY wickets DESC, conceded, bowler
            LIMIT %s""",
        (match_id, game, innings, innings, limit),
    )
    return {"bowlers": [{
        "name": r["bowler"], "innings": r["innings"], "overs": overs_text(r["legal_balls"]),
        "runsConceded": r["conceded"], "wickets": r["wickets"],
        "economy": run_rate(r["conceded"], r["legal_balls"]),
    } for r in rows]}


async def over_summary(match_id: str, args: dict) -> dict:
    innings, over = args.get("innings"), args.get("over")
    if isinstance(innings, bool) or innings not in (1, 2):
        raise ValueError("innings must be 1 or 2")
    if isinstance(over, bool) or not isinstance(over, int) or over < 1:
        raise ValueError("over must be a whole number from 1 (the first over)")
    game = await _current_game(match_id)
    if game is None:
        return {"note": "No balls have been bowled yet."}
    rows = await fetch_all(
        """SELECT runs, wicket, legal FROM balls
            WHERE match_id = %s AND game = %s AND innings = %s AND over = %s ORDER BY seq""",
        (match_id, game, innings, over - 1),
    )
    if not rows:
        return {"note": f"Over {over} of innings {innings} has not been bowled."}
    return {"innings": innings, "overNumber": over, "runs": sum(r["runs"] for r in rows),
            "wickets": sum(1 for r in rows if r["wicket"]),
            "deliveries": len(rows), "legalBalls": sum(1 for r in rows if r["legal"])}


async def recent_balls(match_id: str, args: dict) -> dict:
    limit = _limit_arg(args, default=6, maximum=10)
    rows = await fetch_all(
        """SELECT innings, over, ball, batter, bowler, runs, extra_type, wicket, wicket_kind
             FROM balls WHERE match_id = %s ORDER BY seq DESC LIMIT %s""",
        (match_id, limit),
    )
    return {"balls": [{
        "innings": r["innings"], "over": f"{r['over']}.{r['ball']}", "bowler": r["bowler"],
        "batter": r["batter"], "runs": r["runs"], "extra": r["extra_type"],
        "wicket": r["wicket_kind"] if r["wicket"] else None,
    } for r in reversed(rows)]}


def _schema(properties: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": properties, "required": required or [],
            "additionalProperties": False}


_INNINGS = {"type": "integer", "enum": [1, 2], "description": "1 or 2; leave out for both innings"}
_LIMIT = {"type": "integer", "minimum": 1, "maximum": MAX_LIST, "description": "how many to return"}

# name -> (description, parameters, function). The first thing the model sees is this list.
TOOLS = {
    "get_scoreboard": ("Current score of each innings: runs, wickets, overs, run rate, target, runs needed, result.",
                       _schema({}), scoreboard),
    "get_run_rate": ("Run rate of each innings, and the required rate when chasing.",
                     _schema({"innings": _INNINGS}), run_rate_tool),
    "get_top_scorers": ("Leading batters by runs, with balls faced, fours, sixes and strike rate.",
                        _schema({"innings": _INNINGS, "limit": _LIMIT}), top_scorers),
    "get_wickets": ("Wickets that have fallen: who was out, how, and the bowler; plus the total.",
                    _schema({"innings": _INNINGS}), wickets),
    "get_bowling_figures": ("Bowlers ranked by wickets: overs, runs conceded, wickets, economy.",
                            _schema({"innings": _INNINGS, "limit": _LIMIT}), bowling_figures),
    "get_over_summary": ("Runs, wickets and deliveries in one over. Over numbers start at 1.",
                         _schema({"innings": {"type": "integer", "enum": [1, 2]},
                                  "over": {"type": "integer", "minimum": 1}}, ["innings", "over"]),
                         over_summary),
    "get_recent_balls": ("The latest deliveries, oldest first.",
                         _schema({"limit": {"type": "integer", "minimum": 1, "maximum": 10}}), recent_balls),
}


def openai_tools() -> list[dict]:
    return [{"type": "function", "function": {"name": name, "description": desc, "parameters": params}}
            for name, (desc, params, _fn) in TOOLS.items()]


async def run_tool(match_id: str, name: str, args: dict) -> dict:
    """Run one tool. Unknown names and bad arguments raise ValueError (the model is told, and may retry)."""
    if name not in TOOLS:
        raise ValueError(f"unknown tool {name!r}")
    if not isinstance(args, dict):
        raise ValueError("arguments must be a JSON object")
    allowed = set(TOOLS[name][1]["properties"])
    if set(args) - allowed:
        raise ValueError(f"unexpected arguments: {sorted(set(args) - allowed)}")
    return await TOOLS[name][2](match_id, args)
