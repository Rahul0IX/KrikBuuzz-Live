"""Match list, ball feed (with ?since= replay) and the admin simulate endpoint."""
import re

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from .auth import require_role
from .db import fetch_all, fetch_one
from .scorecard import get_scorecard
from .scoreboard import get_scoreboard
from .simulator import BALL_COLUMNS, append_balls, to_ball_json

router = APIRouter(prefix="/api/matches", tags=["matches"])

MAX_BALLS_PER_RESPONSE = 5000
MAX_SIMULATE = 60


def match_json(m: dict) -> dict:
    return {
        "id": m["id"],
        "title": m["title"],
        "teamA": m["team_a"],
        "teamB": m["team_b"],
        "overs": m["overs"],
        "status": m["status"],
        "live": m["auto_sim"],
        "game": m["current_game"],
        "lastSeq": m["last_seq"],
    }


async def get_match(match_id: str) -> dict:
    match = await fetch_one("SELECT * FROM matches WHERE id = %s", (match_id,))
    if match is None:
        raise HTTPException(404, "Match not found")
    return match


# Reading the scoreboard needs no login; writing (predictions, chat) will.
@router.get("")
async def list_matches():
    rows = await fetch_all("SELECT * FROM matches ORDER BY auto_sim DESC, id")
    return {"matches": [match_json(m) for m in rows]}


@router.get("/{match_id}")
async def get_one(match_id: str):
    return {"match": match_json(await get_match(match_id))}


@router.get("/{match_id}/scoreboard")
async def scoreboard(match_id: str):
    board = await get_scoreboard(match_id)
    if board is None:
        raise HTTPException(404, "Match not found")
    return board


@router.get("/{match_id}/scorecard")
async def scorecard(match_id: str):
    """Full batting and bowling cards, extras, fall of wickets, partnership and every over's balls."""
    card = await get_scorecard(match_id)
    if card is None:
        raise HTTPException(404, "Match not found")
    return card


@router.get("/{match_id}/balls")
async def balls_since(match_id: str, since: str = Query("0")):
    """Every ball after `since`, ascending. This is also the reconnect catch-up."""
    if not re.fullmatch(r"\d+", since):
        raise HTTPException(400, "since must be a non-negative integer")
    match = await get_match(match_id)
    rows = await fetch_all(
        f"SELECT {BALL_COLUMNS} FROM balls WHERE match_id = %s AND seq > %s ORDER BY seq LIMIT %s",
        (match_id, int(since), MAX_BALLS_PER_RESPONSE + 1),
    )
    has_more = len(rows) > MAX_BALLS_PER_RESPONSE
    page = rows[:MAX_BALLS_PER_RESPONSE]
    return {
        "balls": [to_ball_json(match_id, r) for r in page],
        "lastSeq": match["last_seq"],
        "hasMore": has_more,
    }


@router.post("/{match_id}/simulate")
async def simulate(match_id: str, payload: dict | None = Body(default=None),
                   _admin: dict = Depends(require_role("admin"))):
    """Admin only: bowl the next `balls` deliveries right now."""
    raw = (payload or {}).get("balls", 1)
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= MAX_SIMULATE:
        raise HTTPException(400, f"balls must be an integer from 1 to {MAX_SIMULATE}")
    balls = await append_balls(match_id, raw)
    if balls is None:
        raise HTTPException(404, "Match not found")
    return {"balls": balls}
