"""The full scorecard of the current game, computed from the stored balls.

Like the scoreboard it is never kept as a running counter: batting and bowling figures, extras, fall
of wickets, the partnership and the over-by-over balls all come from the ball rows, so they are right to
the ball and agree with the scoreboard by construction.

Cricket rules used (the same ones the simulator bowls by):
  - a batter faces every ball except a wide; no-balls count as faced, byes and leg byes too;
  - byes and leg byes are not charged to the bowler, wides and no-balls are;
  - a run out is not credited to the bowler;
  - an over is a maiden when the bowler bowled all six legal balls and conceded nothing."""
from collections import defaultdict

from .db import fetch_all, fetch_one
from .engine import TEAMS
from .scoreboard import batting_team_name, overs_text, run_rate

BALL_FIELDS = """seq, game, innings, over, ball, legal, batter, bowler, runs_bat, extras, extra_type,
  runs, wicket, wicket_kind, dismissed, innings_end"""


def _team_key(game: int, innings: int) -> str:
    first = "A" if game % 2 == 1 else "B"
    return first if innings == 1 else ("B" if first == "A" else "A")


def ball_token(b: dict) -> dict:
    """How one delivery looks in a list of balls: a short text and a kind for colouring."""
    if b["wicket"]:
        return {"text": "W", "kind": "wicket", "runs": b["runs"]}
    if b["extra_type"] == "wide":
        return {"text": "Wd" if b["extras"] == 1 else f"{b['extras']}Wd", "kind": "wide", "runs": b["runs"]}
    if b["extra_type"] == "noball":
        return {"text": "Nb" if b["runs_bat"] == 0 else f"Nb+{b['runs_bat']}", "kind": "noball", "runs": b["runs"]}
    if b["extra_type"] in ("bye", "legbye"):
        tag = "B" if b["extra_type"] == "bye" else "Lb"
        return {"text": f"{b['extras']}{tag}", "kind": b["extra_type"], "runs": b["runs"]}
    n = b["runs_bat"]
    kind = {0: "dot", 4: "four", 6: "six"}.get(n, "run")
    return {"text": str(n), "kind": kind, "runs": n}


def _how_out(kind: str | None, bowler: str) -> str:
    return {"bowled": f"b {bowler}", "lbw": f"lbw b {bowler}", "caught": f"caught, b {bowler}",
            "stumped": f"stumped, b {bowler}", "run out": "run out"}.get(kind or "", kind or "out")


def _innings_card(game: int, innings: int, balls: list[dict]) -> dict:
    squad = TEAMS[_team_key(game, innings)]["players"]

    batters = {name: {"name": name, "runs": 0, "balls": 0, "fours": 0, "sixes": 0, "out": None, "shots": []}
               for name in squad}
    bowlers: dict[str, dict] = {}
    per_over_bowler: dict[tuple[str, int], dict] = defaultdict(lambda: {"legal": 0, "conceded": 0})
    extras = {"wides": 0, "noBalls": 0, "byes": 0, "legByes": 0}
    overs: dict[int, dict] = {}
    fall = []
    runs = wickets = legal_balls = 0
    # Who is at the crease, replayed with the same rotation rules the simulator uses.
    striker, non_striker, next_batter = 0, 1, 2
    part_runs = part_balls = 0

    for b in balls:
        runs += b["runs"]
        if b["legal"]:
            legal_balls += 1
        typ = b["extra_type"]

        bat = batters[b["batter"]]
        if typ != "wide":
            bat["balls"] += 1
        bat["runs"] += b["runs_bat"]
        bat["fours"] += b["runs_bat"] == 4
        bat["sixes"] += b["runs_bat"] == 6
        token = ball_token(b)
        if typ != "wide":
            bat["shots"].append(token)

        bw = bowlers.setdefault(b["bowler"], {"name": b["bowler"], "legal": 0, "runs": 0, "wickets": 0,
                                              "wides": 0, "noBalls": 0})
        conceded = b["runs"] - (b["extras"] if typ in ("bye", "legbye") else 0)
        bw["legal"] += b["legal"]
        bw["runs"] += conceded
        bw["wides"] += b["extras"] if typ == "wide" else 0
        bw["noBalls"] += 1 if typ == "noball" else 0
        spell = per_over_bowler[(b["bowler"], b["over"])]
        spell["legal"] += b["legal"]
        spell["conceded"] += conceded

        if typ == "wide":
            extras["wides"] += b["extras"]
        elif typ == "noball":
            extras["noBalls"] += b["extras"]
        elif typ == "bye":
            extras["byes"] += b["extras"]
        elif typ == "legbye":
            extras["legByes"] += b["extras"]

        over = overs.setdefault(b["over"], {"over": b["over"], "bowler": b["bowler"], "runs": 0, "wickets": 0, "balls": []})
        over["runs"] += b["runs"]
        over["wickets"] += 1 if b["wicket"] else 0
        over["balls"].append({**token, "label": f"{b['over']}.{b['ball']}", "seq": b["seq"]})

        part_runs += b["runs"]
        part_balls += 1 if typ != "wide" else 0
        if b["wicket"]:
            wickets += 1
            if b["wicket_kind"] != "run out":
                bw["wickets"] += 1
            victim = batters[b["dismissed"]]
            victim["out"] = _how_out(b["wicket_kind"], b["bowler"])
            fall.append({"score": runs, "wicket": wickets, "name": b["dismissed"], "over": overs_text(legal_balls)})
            part_runs = part_balls = 0
            if wickets < 10:
                striker, next_batter = next_batter, next_batter + 1
        else:
            running = b["extras"] if typ in ("bye", "legbye") else (b["runs_bat"] if typ != "wide" else 0)
            if running % 2 == 1:
                striker, non_striker = non_striker, striker
        if b["legal"] and legal_balls % 6 == 0:
            striker, non_striker = non_striker, striker

    complete = bool(balls and balls[-1]["innings_end"])
    started = [n for n in squad[:min(next_batter, 11)]]
    crease_idx = [] if complete or not balls else [i for i in (striker, non_striker) if i < 11]
    batting = []
    for name in started:
        row = dict(batters[name])
        row["strikeRate"] = round(row["runs"] * 100 / row["balls"], 2) if row["balls"] else 0.0
        row["atCrease"] = squad.index(name) in crease_idx
        row["onStrike"] = bool(crease_idx) and squad.index(name) == striker
        batting.append(row)
    if not balls:                      # nothing bowled yet: the openers are about to come out
        batting = []

    bowling = []
    for bw in bowlers.values():
        maidens = sum(1 for (name, _), s in per_over_bowler.items()
                      if name == bw["name"] and s["legal"] == 6 and s["conceded"] == 0)
        bowling.append({
            "name": bw["name"], "overs": overs_text(bw["legal"]), "maidens": maidens, "runs": bw["runs"],
            "wickets": bw["wickets"], "economy": run_rate(bw["runs"], bw["legal"]),
            "wides": bw["wides"], "noBalls": bw["noBalls"],
        })

    crease = [squad[i] for i in crease_idx]
    last = balls[-1] if balls else None
    return {
        "innings": innings,
        "team": batting_team_name(game, innings),
        "runs": runs, "wickets": wickets, "legalBalls": legal_balls, "overs": overs_text(legal_balls),
        "runRate": run_rate(runs, legal_balls), "complete": complete,
        "extras": {"total": sum(extras.values()), **extras},
        "batting": batting,
        "yetToBat": [] if complete or not balls else squad[next_batter:] if wickets < 10 else [],
        "fallOfWickets": fall,
        "bowling": bowling,
        "overByOver": [overs[k] for k in sorted(overs)],
        "partnership": {"runs": part_runs, "balls": part_balls, "batters": crease} if crease else None,
        "currentBowler": last["bowler"] if last and not complete else None,
    }


_cache: dict[str, tuple[int, dict]] = {}     # match id -> (last_seq it was built for, scorecard)


async def get_scorecard(match_id: str) -> dict | None:
    """Scorecard of the game of the latest ball. Cached per match until the next ball, so a crowd all
    refreshing after the same ball costs one calculation, not thousands."""
    match = await fetch_one("SELECT last_seq FROM matches WHERE id = %s", (match_id,))
    if match is None:
        return None
    hit = _cache.get(match_id)
    if hit and hit[0] == match["last_seq"]:
        return hit[1]
    latest = await fetch_one("SELECT game FROM balls WHERE match_id = %s ORDER BY seq DESC LIMIT 1", (match_id,))
    if latest is None:
        return {"matchId": match_id, "seq": 0, "game": 1, "innings": []}
    rows = await fetch_all(
        f"SELECT {BALL_FIELDS} FROM balls WHERE match_id = %s AND game = %s ORDER BY seq", (match_id, latest["game"]))
    by_innings: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        by_innings[r["innings"]].append(r)
    card = {"matchId": match_id, "seq": rows[-1]["seq"], "game": latest["game"],
            "innings": [_innings_card(latest["game"], i, by_innings[i]) for i in sorted(by_innings)]}
    _cache[match_id] = (match["last_seq"], card)
    return card
