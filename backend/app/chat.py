"""Fan chat: post a message (rate limited and moderated), read recent messages, and feed the hub."""
import re

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from . import moderation
from .auth import current_user, require_role
from .cache import SingleFlightCache
from .db import fetch_all, fetch_one
from .ratelimit import SlidingWindowLimiter
from .simulator import bus

MAX_LENGTH = 280
RATE_LIMIT = 5          # messages ...
RATE_WINDOW_S = 10.0    # ... per this many seconds, per fan
HISTORY = 30            # sent to a fan when they connect

router = APIRouter(prefix="/api/matches", tags=["chat"])
limiter = SlidingWindowLimiter(RATE_LIMIT, RATE_WINDOW_S)
_recent = SingleFlightCache(2.0)


def message_json(row: dict) -> dict:
    return {
        "type": "chat",
        "id": row["id"],
        "matchId": row["match_id"],
        "user": {"id": row["user_id"], "name": row["name"]},
        "text": row["text"],
        "ts": row["created_at"].isoformat(),
    }


_SELECT = """SELECT c.id, c.match_id, c.user_id, u.name, c.text, c.created_at
               FROM chat_messages c JOIN users u ON u.id = c.user_id"""


async def _load_recent(match_id: str) -> list[dict]:
    rows = await fetch_all(f"{_SELECT} WHERE c.match_id = %s ORDER BY c.id DESC LIMIT %s", (match_id, HISTORY))
    return [message_json(r) for r in reversed(rows)]


async def recent(match_id: str) -> list[dict]:
    """The last HISTORY messages, oldest first. Shared by every fan connecting at the same moment."""
    return await _recent.get(match_id, lambda: _load_recent(match_id))


def invalidate_recent(match_id: str) -> None:
    _recent.invalidate(match_id)


def clean(text: str) -> str:
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u2060\ufeff]", "", text)  # control, invisible
    return re.sub(r"\s+", " ", text).strip()


class ChatIn(BaseModel):
    text: str


@router.post("/{match_id}/chat", status_code=201)
async def post_message(match_id: str, body: ChatIn, response: Response, user: dict = Depends(current_user)):
    # Rate limit first and count every attempt, so a refused message is not a free retry.
    wait = limiter.hit(user["id"])
    if wait:
        retry = max(1, int(wait + 0.999))
        raise HTTPException(429, f"Slow down: at most {RATE_LIMIT} messages per {int(RATE_WINDOW_S)} seconds",
                            headers={"Retry-After": str(retry)})
    muted = await fetch_one(
        "SELECT chat_muted_until FROM users WHERE id = %s AND chat_muted_until > now()", (user["id"],))
    if muted:
        raise HTTPException(403, "You are muted in the chat for now. You can still read it.")
    text = clean(body.text)
    if not text:
        raise HTTPException(400, "Message cannot be empty")
    if len(text) > MAX_LENGTH:
        raise HTTPException(400, f"Message is too long (at most {MAX_LENGTH} characters)")
    reason = await moderation.review(text)
    if reason:
        raise HTTPException(422, f"Message blocked by moderation ({reason})")
    if await fetch_one("SELECT 1 FROM matches WHERE id = %s", (match_id,)) is None:
        raise HTTPException(404, "Match not found")

    row = await fetch_one(
        """INSERT INTO chat_messages (match_id, user_id, text) VALUES (%s, %s, %s)
           RETURNING id, match_id, user_id, %s AS name, text, created_at""",
        (match_id, user["id"], text, user["name"]),
    )
    message = message_json(row)
    await bus.publish(message, topic="chat")
    return {"message": message}


@router.get("/{match_id}/chat")
async def read_messages(match_id: str, since: str = Query("0"), limit: int = Query(HISTORY, ge=1, le=100)):
    """Public. With `since`, every message after that id (oldest first, capped); without it, the latest."""
    if not re.fullmatch(r"\d+", since):
        raise HTTPException(400, "since must be a non-negative integer")
    if await fetch_one("SELECT 1 FROM matches WHERE id = %s", (match_id,)) is None:
        raise HTTPException(404, "Match not found")
    if int(since) == 0:
        return {"messages": (await recent(match_id))[-limit:]}
    rows = await fetch_all(f"{_SELECT} WHERE c.match_id = %s AND c.id > %s ORDER BY c.id LIMIT %s",
                           (match_id, int(since), limit))
    return {"messages": [message_json(r) for r in rows]}


# ---- admin moderation -------------------------------------------------------------------------

MAX_MUTE_MINUTES = 24 * 60


@router.delete("/{match_id}/chat/{message_id}")
async def delete_message(match_id: str, message_id: int, admin: dict = Depends(require_role("admin"))):
    """Remove one message from the chat for everyone, now: stored copy gone, watchers told to drop it."""
    row = await fetch_one("DELETE FROM chat_messages WHERE id = %s AND match_id = %s RETURNING id",
                          (message_id, match_id))
    if row is None:
        raise HTTPException(404, "Message not found")
    await bus.publish({"type": "chat_removed", "matchId": match_id, "id": message_id}, topic="chat")
    return {"removed": message_id}


class MuteIn(BaseModel):
    userId: int
    minutes: int = 10


@router.post("/{match_id}/chat/mute")
async def mute_user(match_id: str, body: MuteIn, admin: dict = Depends(require_role("admin"))):
    """Stop a fan posting for a while (1 minute to 24 hours). They can still read. Admins cannot be muted."""
    if not 1 <= body.minutes <= MAX_MUTE_MINUTES:
        raise HTTPException(400, f"minutes must be from 1 to {MAX_MUTE_MINUTES}")
    row = await fetch_one(
        """UPDATE users SET chat_muted_until = now() + make_interval(mins => %s)
            WHERE id = %s AND role = 'fan' RETURNING id, chat_muted_until""",
        (body.minutes, body.userId))
    if row is None:
        if await fetch_one("SELECT 1 FROM users WHERE id = %s", (body.userId,)):
            raise HTTPException(400, "Admins cannot be muted")
        raise HTTPException(404, "User not found")
    return {"userId": row["id"], "mutedUntil": row["chat_muted_until"].isoformat()}


@router.delete("/{match_id}/chat/mute/{user_id}")
async def unmute_user(match_id: str, user_id: int, admin: dict = Depends(require_role("admin"))):
    row = await fetch_one("UPDATE users SET chat_muted_until = NULL WHERE id = %s RETURNING id", (user_id,))
    if row is None:
        raise HTTPException(404, "User not found")
    return {"userId": user_id, "mutedUntil": None}
