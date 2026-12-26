"""Wicket notifications to browsers that asked for them (Web Push).

A fan turns notifications on for a match; the browser gives us a subscription (an address at its own
push service plus two keys). When a wicket falls, one notification is sent to every subscription for
that match, with the same grounded line the commentary uses ("WICKET! A is out, bowled by B. Team 23/1.").

Off unless VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY are set (make a pair with scripts/gen_vapid.py; they
belong in the environment, never in the repository).

Safety: we POST to an address a user supplies, so only the push services the major browsers use are
accepted, and only over https. Sending runs in the background with a bounded number in flight and never
delays the live feed. A subscription the push service reports as gone (404 or 410) is deleted."""
import asyncio
import json
import logging
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from .auth import current_user
from .commentary import build_facts, template_line
from .config import settings
from .db import execute, fetch_all, fetch_one
from .scoreboard import get_scoreboard

log = logging.getLogger("krikbuzz.push")

router = APIRouter(prefix="/api/push", tags=["push"])

# Hosts of the push services behind Chrome/Edge/Opera, Firefox, Safari and Windows. A subscription from
# anywhere else is refused, so this cannot be used to make the server call arbitrary addresses.
ALLOWED_HOST_SUFFIXES = (
    "fcm.googleapis.com", "updates.push.services.mozilla.com", "push.services.mozilla.com",
    "push.apple.com", "notify.windows.com", "web.push.apple.com",
)
MAX_PER_USER = 5          # browsers/devices per account
MAX_IN_FLIGHT = 10        # pushes being sent at once from one instance
TTL_S = 120               # a wicket alert older than two minutes is not worth delivering

enabled = bool(settings.vapid_public_key and settings.vapid_private_key)
_slots = asyncio.Semaphore(MAX_IN_FLIGHT)
_pending: set[asyncio.Task] = set()


def endpoint_allowed(endpoint: str) -> bool:
    try:
        parts = urlsplit(endpoint)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (parts.scheme == "https" and not parts.username and parts.port in (None, 443)
            and any(host == s or host.endswith("." + s) for s in ALLOWED_HOST_SUFFIXES))


class Keys(BaseModel):
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=8, max_length=100)


class SubscribeIn(BaseModel):
    matchId: str = Field(max_length=100)
    endpoint: str = Field(max_length=2000)
    keys: Keys


class UnsubscribeIn(BaseModel):
    endpoint: str = Field(max_length=2000)


@router.get("/key")
async def public_key():
    """Whether notifications are available here, and the public key the browser needs to subscribe."""
    return {"enabled": enabled, "publicKey": settings.vapid_public_key if enabled else None}


@router.post("/subscribe", status_code=201)
async def subscribe(body: SubscribeIn, user: dict = Depends(current_user)):
    if not enabled:
        raise HTTPException(503, "Notifications are not set up on this server")
    if not endpoint_allowed(body.endpoint):
        raise HTTPException(400, "Unsupported push service")
    if not await fetch_one("SELECT 1 FROM matches WHERE id = %s", (body.matchId,)):
        raise HTTPException(404, "Match not found")
    owned = await fetch_one("SELECT user_id FROM push_subscriptions WHERE endpoint = %s", (body.endpoint,))
    if not owned:
        count = await fetch_one("SELECT count(*) AS n FROM push_subscriptions WHERE user_id = %s", (user["id"],))
        if count["n"] >= MAX_PER_USER:
            raise HTTPException(409, f"You can have notifications on in {MAX_PER_USER} browsers at most")
    # The same browser can switch account or match: the latest request wins.
    await execute(
        """INSERT INTO push_subscriptions (endpoint, user_id, match_id, p256dh, auth)
           VALUES (%s, %s, %s, %s, %s)
           ON CONFLICT (endpoint) DO UPDATE
             SET user_id = EXCLUDED.user_id, match_id = EXCLUDED.match_id,
                 p256dh = EXCLUDED.p256dh, auth = EXCLUDED.auth""",
        (body.endpoint, user["id"], body.matchId, body.keys.p256dh, body.keys.auth))
    return {"subscribed": True}


@router.post("/unsubscribe")
async def unsubscribe(body: UnsubscribeIn, user: dict = Depends(current_user)):
    await execute("DELETE FROM push_subscriptions WHERE endpoint = %s AND user_id = %s", (body.endpoint, user["id"]))
    return Response(status_code=204)


def _send_sync(sub: dict, payload: str) -> None:
    """One push, blocking. Raises pywebpush.WebPushException on a refused push."""
    from pywebpush import webpush
    webpush(
        subscription_info={"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
        data=payload,
        vapid_private_key=settings.vapid_private_key,
        vapid_claims={"sub": settings.vapid_subject},
        ttl=TTL_S,
        headers={"Urgency": "high"},
        timeout=10,
    )


async def send_one(sub: dict, payload: str) -> None:
    async with _slots:
        try:
            await asyncio.to_thread(_send_sync, sub, payload)
        except Exception as exc:                      # noqa: BLE001 - one bad subscription must not stop the rest
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                await execute("DELETE FROM push_subscriptions WHERE endpoint = %s", (sub["endpoint"],))
                log.info("push: removed a subscription the push service no longer knows")
            else:
                log.warning("push: send failed (%s): %s", status, exc)


async def notify_wicket(ball: dict) -> None:
    subs = await fetch_all("SELECT endpoint, p256dh, auth FROM push_subscriptions WHERE match_id = %s",
                           (ball["matchId"],))
    if not subs:
        return
    board = await get_scoreboard(ball["matchId"], upto_seq=ball["seq"])
    body = template_line(build_facts(ball, board))
    payload = json.dumps({"title": "Wicket!", "body": body, "matchId": ball["matchId"], "seq": ball["seq"],
                          "url": "/"}, ensure_ascii=False)
    await asyncio.gather(*(send_one(s, payload) for s in subs))


async def on_ball(ball: dict) -> None:
    """Bus subscriber (local only, so with two instances exactly one sends). Returns at once."""
    if not enabled or not ball.get("wicket"):
        return
    task = asyncio.create_task(_guarded(ball))
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def _guarded(ball: dict) -> None:
    try:
        await notify_wicket(ball)
    except Exception:
        log.exception("push for seq %s failed", ball.get("seq"))


async def shutdown() -> None:
    for task in list(_pending):
        task.cancel()
    await asyncio.gather(*_pending, return_exceptions=True)
