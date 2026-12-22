"""Leaderboard: top fans by points for a match.

Reads come from the `scores` table (kept up to date when an over is scored) through a small
in-process cache. The cache is dropped the moment an over is settled here, and expires after a
couple of seconds so that a settle on another server instance shows up too. Concurrent misses share
one query, so a burst of fans reconnecting after an over does not become a burst of queries."""
import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException, Query

from .auth import optional_user
from .db import fetch_all, fetch_one

CACHE_ROWS = 100
CACHE_TTL_S = 2.0
LIVE_TOP = 20  # how many rows the live WebSocket message carries

router = APIRouter(prefix="/api/matches", tags=["leaderboard"])

_cache: dict[str, tuple[float, list[dict]]] = {}
_locks: dict[str, asyncio.Lock] = {}


def invalidate(match_id: str) -> None:
    _cache.pop(match_id, None)


def clear_cache() -> None:
    _cache.clear()


def rank_rows(rows: list[dict]) -> list[dict]:
    """Rows arrive sorted by points (then exact hits). Equal points share a rank: 1, 2, 2, 4."""
    out, rank, prev = [], 0, None
    for index, row in enumerate(rows, start=1):
        if row["points"] != prev:
            rank, prev = index, row["points"]
        out.append({"rank": rank, "userId": row["user_id"], "name": row["name"],
                    "points": row["points"], "exact": row["exact"], "scored": row["scored"]})
    return out


async def _query_top(match_id: str, limit: int) -> list[dict]:
    rows = await fetch_all(
        """SELECT s.user_id, u.name, s.points, s.exact, s.scored
             FROM scores s JOIN users u ON u.id = s.user_id
            WHERE s.match_id = %s
            ORDER BY s.points DESC, s.exact DESC, s.user_id
            LIMIT %s""",
        (match_id, limit),
    )
    return rank_rows(rows)


async def top(match_id: str, limit: int = LIVE_TOP) -> list[dict]:
    """The top `limit` fans (at most CACHE_ROWS), served from the cache when it is fresh."""
    hit = _cache.get(match_id)
    if hit is None or hit[0] < time.monotonic():
        lock = _locks.setdefault(match_id, asyncio.Lock())
        async with lock:
            hit = _cache.get(match_id)
            if hit is None or hit[0] < time.monotonic():
                if len(_cache) > 500:
                    _cache.clear()
                hit = (time.monotonic() + CACHE_TTL_S, await _query_top(match_id, CACHE_ROWS))
                _cache[match_id] = hit
        if len(_locks) > 500:
            _locks.clear()
    return hit[1][:limit]


async def rank_of(match_id: str, user_id: int) -> dict | None:
    """One fan's own line, wherever they are on the board (None if they have no scored over)."""
    mine = await fetch_one(
        """SELECT s.user_id, u.name, s.points, s.exact, s.scored
             FROM scores s JOIN users u ON u.id = s.user_id
            WHERE s.match_id = %s AND s.user_id = %s""",
        (match_id, user_id),
    )
    if mine is None:
        return None
    ahead = await fetch_one(
        "SELECT count(*)::int AS n FROM scores WHERE match_id = %s AND points > %s",
        (match_id, mine["points"]),
    )
    return {"rank": ahead["n"] + 1, "userId": mine["user_id"], "name": mine["name"],
            "points": mine["points"], "exact": mine["exact"], "scored": mine["scored"]}


def message(match_id: str, rows: list[dict], settled: dict | None = None) -> dict:
    """The WebSocket form. `settled` describes the over that just moved the board, if any."""
    return {"type": "leaderboard", "matchId": match_id, "top": rows, "settled": settled}


@router.get("/{match_id}/leaderboard")
async def leaderboard(match_id: str, limit: int = Query(LIVE_TOP, ge=1, le=CACHE_ROWS),
                      user: dict | None = Depends(optional_user)):
    if await fetch_one("SELECT 1 FROM matches WHERE id = %s", (match_id,)) is None:
        raise HTTPException(404, "Match not found")
    body = {"matchId": match_id, "leaderboard": await top(match_id, limit), "me": None}
    if user is not None:
        body["me"] = await rank_of(match_id, user["id"])
    return body
