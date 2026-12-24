"""Innings summary: three highlights, written when an innings ends.

Same approach as the ball commentary. The facts are computed from the stored balls with fixed
queries (top batters, best bowler, most expensive over, boundaries, the result), the model is asked
to turn them into three short highlights using nothing else, and each highlight is checked against
the facts in code. A highlight that fails the check, or a model that is down, is replaced by a
template line built from the same facts, so an innings always gets three correct highlights."""
import asyncio
import json
import logging
import re

from fastapi import APIRouter, HTTPException
from psycopg.types.json import Json

from . import grounding
from .db import fetch_all, fetch_one
from .llm import LLMError, llm
from .scoreboard import batting_team_name, get_scoreboard, overs_text, run_rate
from .simulator import bus

log = logging.getLogger("krikbuzz.summary")

MAX_HIGHLIGHT = 180

SYSTEM_PROMPT = (
    "You summarise one innings of a cricket match for fans. The user message is JSON with the only "
    "facts you may use. Write exactly three highlights, each one short sentence of at most 25 words: "
    "the top batting performance, the bowling, and a turning point or the result. "
    "Use only names and numbers that appear in the JSON. Do not add players, records, statistics or "
    "anything else that is not in the JSON. "
    'Reply with JSON only: {"highlights": ["...", "...", "..."]}'
)

router = APIRouter(prefix="/api/matches", tags=["summary"])
_pending: set[asyncio.Task] = set()
_locks: dict[tuple, asyncio.Lock] = {}


async def build_facts(match_id: str, game: int, innings: int, end_seq: int) -> dict:
    """Everything the highlights may mention, from the stored balls of one innings."""
    where = "match_id = %s AND game = %s AND innings = %s AND seq <= %s"
    args = (match_id, game, innings, end_seq)
    total = await fetch_one(
        f"""SELECT SUM(runs)::int AS runs, (COUNT(*) FILTER (WHERE wicket))::int AS wickets,
                   (COUNT(*) FILTER (WHERE legal))::int AS legal_balls, SUM(extras)::int AS extras,
                   (COUNT(*) FILTER (WHERE runs_bat = 4))::int AS fours,
                   (COUNT(*) FILTER (WHERE runs_bat = 6))::int AS sixes
              FROM balls WHERE {where}""", args)
    batters = await fetch_all(
        f"""SELECT batter, SUM(runs_bat)::int AS runs,
                   (COUNT(*) FILTER (WHERE extra_type IS DISTINCT FROM 'wide'))::int AS balls,
                   (COUNT(*) FILTER (WHERE runs_bat = 4))::int AS fours,
                   (COUNT(*) FILTER (WHERE runs_bat = 6))::int AS sixes
              FROM balls WHERE {where} GROUP BY batter ORDER BY runs DESC, balls, batter LIMIT 2""", args)
    bowler = await fetch_one(
        f"""SELECT bowler, (COUNT(*) FILTER (WHERE legal))::int AS legal_balls,
                   SUM(CASE WHEN extra_type IN ('bye', 'legbye') THEN 0 ELSE runs END)::int AS conceded,
                   (COUNT(*) FILTER (WHERE wicket AND wicket_kind <> 'run out'))::int AS wickets
              FROM balls WHERE {where} GROUP BY bowler ORDER BY wickets DESC, conceded, bowler LIMIT 1""", args)
    over = await fetch_one(
        f"""SELECT over, SUM(runs)::int AS runs FROM balls WHERE {where}
             GROUP BY over ORDER BY runs DESC, over LIMIT 1""", args)

    facts = {
        "team": batting_team_name(game, innings), "innings": innings,
        "runs": total["runs"], "wickets": total["wickets"], "overs": overs_text(total["legal_balls"]),
        "runRate": run_rate(total["runs"], total["legal_balls"]), "extras": total["extras"],
        "fours": total["fours"], "sixes": total["sixes"],
        "topBatters": [{"name": b["batter"], "runs": b["runs"], "ballsFaced": b["balls"],
                        "fours": b["fours"], "sixes": b["sixes"]} for b in batters],
    }
    if bowler:
        facts["bestBowler"] = {"name": bowler["bowler"], "wickets": bowler["wickets"],
                               "runsConceded": bowler["conceded"], "overs": overs_text(bowler["legal_balls"])}
    if over:
        facts["biggestOver"] = {"overNumber": over["over"] + 1, "runs": over["runs"]}
    board = await get_scoreboard(match_id, upto_seq=end_seq)
    if board:
        if innings == 2 and board.get("target") is not None:
            facts["target"] = board["target"]
        if board.get("result"):
            facts["result"] = board["result"]
    return facts


def _plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


def template_highlights(facts: dict) -> list[str]:
    """Three plain, correct highlights from the same facts the model gets."""
    top = facts["topBatters"][0] if facts["topBatters"] else None
    if top:
        line = f"{top['name']} top-scored for {facts['team']} with {top['runs']} off {top['ballsFaced']} balls"
        extra = [_plural(top[k], w, m) for k, w, m in (("fours", "four", "fours"), ("sixes", "six", "sixes")) if top[k]]
        first = line + (f", including {' and '.join(extra)}." if extra else ".")
    else:
        first = f"{facts['team']} finished on {facts['runs']}/{facts['wickets']}."
    bowler = facts.get("bestBowler")
    if bowler and bowler["wickets"]:
        second = (f"{bowler['name']} was the pick of the bowlers with {_plural(bowler['wickets'], 'wicket')} "
                  f"for {_plural(bowler['runsConceded'], 'run')} in {bowler['overs']} overs.")
    elif bowler:
        second = f"{bowler['name']} was the most economical, giving away {_plural(bowler['runsConceded'], 'run')} in {bowler['overs']} overs."
    else:
        second = f"{facts['team']} scored at {facts['runRate']} runs an over."
    if facts.get("result"):
        third = f"{facts['result']}."
    elif facts.get("biggestOver"):
        third = f"The most expensive over was over {facts['biggestOver']['overNumber']}, which went for {_plural(facts['biggestOver']['runs'], 'run')}."
    else:
        third = f"{facts['team']} finished on {facts['runs']}/{facts['wickets']} after {facts['overs']} overs."
    return [first, second, third]


def parse_highlights(content: str) -> list[str] | None:
    text = (content or "").strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    try:
        data = json.loads(text)
    except ValueError:
        return None
    items = data.get("highlights") if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) != 3 or not all(isinstance(i, str) for i in items):
        return None
    return [re.sub(r"\s+", " ", i).strip() for i in items]


def check_highlight(text: str, facts: dict) -> str | None:
    """None if one highlight is acceptable, otherwise why not."""
    if not text or len(text) > MAX_HIGHLIGHT or "\n" in text:
        return "empty or too long"
    return grounding.check(text, json.dumps(facts, ensure_ascii=False))


async def write_highlights(facts: dict) -> tuple[list[str], str]:
    """(three highlights, source). A highlight the model got wrong is replaced by its template twin."""
    fallback = template_highlights(facts)
    if not llm.available:
        return fallback, "template"
    try:
        message = await llm.complete(
            [{"role": "system", "content": SYSTEM_PROMPT},
             {"role": "user", "content": json.dumps(facts, ensure_ascii=False)}],
            max_tokens=260, temperature=0.5)
    except LLMError as exc:
        log.warning("innings summary fell back to templates: %s", exc)
        return fallback, "template"
    written = parse_highlights(message.get("content") or "")
    if written is None:
        log.info("innings summary rejected: not three highlights in JSON")
        return fallback, "template"
    final, replaced = [], 0
    for mine, plain in zip(written, fallback):
        reason = check_highlight(mine, facts)
        if reason:
            log.info("highlight rejected (%s): %r", reason, mine)
            final.append(plain)
            replaced += 1
        else:
            final.append(mine)
    return final, "llm" if replaced == 0 else "template" if replaced == 3 else "mixed"


def summary_json(row: dict) -> dict:
    return {"type": "innings_summary", "matchId": row["match_id"], "game": row["game"],
            "innings": row["innings"], "team": row["team"], "runs": row["runs"],
            "wickets": row["wickets"], "overs": row["overs"], "highlights": row["highlights"],
            "source": row["source"]}


async def generate(match_id: str, game: int, innings: int, end_seq: int) -> dict | None:
    """Write and store the summary for one finished innings (once). Returns the stored row, or None
    if one already existed."""
    facts = await build_facts(match_id, game, innings, end_seq)
    highlights, source = await write_highlights(facts)
    row = await fetch_one(
        """INSERT INTO innings_summaries (match_id, game, innings, team, runs, wickets, overs, highlights, source)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (match_id, game, innings) DO NOTHING RETURNING *""",
        (match_id, game, innings, facts["team"], facts["runs"], facts["wickets"], facts["overs"],
         Json(highlights), source))
    if row:
        await bus.publish(summary_json(row), topic="summary")
    return row


async def _guarded(match_id: str, game: int, innings: int, end_seq: int) -> None:
    lock = _locks.setdefault((match_id, game, innings), asyncio.Lock())
    try:
        async with lock:
            exists = await fetch_one(
                "SELECT 1 FROM innings_summaries WHERE match_id = %s AND game = %s AND innings = %s",
                (match_id, game, innings))
            if not exists:
                await generate(match_id, game, innings, end_seq)
    except Exception:
        log.exception("innings summary failed for %s game %s innings %s", match_id, game, innings)
    finally:
        if len(_locks) > 500:
            _locks.clear()


_only_when_watched = False
_watchers = None   # callable(match_id) -> number of fans connected here


def configure(only_when_watched: bool = False, watchers=None) -> None:
    global _only_when_watched, _watchers
    _only_when_watched = only_when_watched
    _watchers = watchers


def nobody_watching(match_id: str) -> bool:
    return _only_when_watched and _watchers is not None and _watchers(match_id) == 0


async def on_ball(ball: dict) -> None:
    """Bus subscriber (this instance's own balls only). Returns at once.

    With nobody watching no model call is spent: the summary is written the first time someone asks
    for it (GET /summary, which the client does on joining), so a fan never misses it."""
    if not ball["inningsEnd"] or nobody_watching(ball["matchId"]):
        return
    task = asyncio.create_task(_guarded(ball["matchId"], ball["game"], ball["innings"], ball["seq"]))
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def shutdown() -> None:
    for task in list(_pending):
        task.cancel()
    await asyncio.gather(*_pending, return_exceptions=True)


@router.get("/{match_id}/summary")
async def summaries(match_id: str):
    """Highlights for each finished innings of the current game. Any that is missing (the server
    restarted before it was written) is written now."""
    if await fetch_one("SELECT 1 FROM matches WHERE id = %s", (match_id,)) is None:
        raise HTTPException(404, "Match not found")
    latest = await fetch_one("SELECT game FROM balls WHERE match_id = %s ORDER BY seq DESC LIMIT 1", (match_id,))
    if latest is None:
        return {"summaries": []}
    game = latest["game"]
    ended = await fetch_all(
        "SELECT innings, seq FROM balls WHERE match_id = %s AND game = %s AND innings_end ORDER BY innings",
        (match_id, game))
    for e in ended:
        await _guarded(match_id, game, e["innings"], e["seq"])
    rows = await fetch_all(
        "SELECT * FROM innings_summaries WHERE match_id = %s AND game = %s ORDER BY innings", (match_id, game))
    return {"summaries": [summary_json(r) for r in rows]}
