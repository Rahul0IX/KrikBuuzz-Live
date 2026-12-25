"""Stores generated balls with a gapless per-match seq and drives the always-live demo match."""
import asyncio
import logging
import random

from psycopg.types.json import Json

from .config import settings
from .db import execute, fetch_all, transaction
from .engine import TEAMS, ball_label, new_game_state, next_delivery
from .predictions import over_just_ended, score_over

log = logging.getLogger("krikbuzz.simulator")


class Bus:
    """In-process publish/subscribe.

    Topics: "ball", "leaderboard" (an over was scored), "chat", "commentary", "summary".
    A subscriber is either local-only (it does work that must happen once, such as asking the model for
    commentary) or remote-aware (the WebSocket hub, which must also hear what other server instances
    publish). With a relay attached, every published message is also sent to the other instances,
    where it reaches only the remote-aware subscribers."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list] = {}
        self.relay = None

    def subscribe(self, callback, topic: str = "ball", remote: bool = False):
        entry = (callback, remote)
        self._subscribers.setdefault(topic, []).append(entry)
        return lambda: self._subscribers[topic].remove(entry)

    async def _deliver(self, topic: str, message: dict, remote_only: bool) -> None:
        for callback, remote in list(self._subscribers.get(topic, ())):
            if remote_only and not remote:
                continue
            try:
                await callback(message)
            except Exception:  # one bad subscriber must not stop the others
                log.exception("%s subscriber failed", topic)

    async def publish(self, message: dict, topic: str = "ball") -> None:
        """A message made on this instance: every local subscriber, then the other instances."""
        await self._deliver(topic, message, remote_only=False)
        if self.relay is not None:
            await self.relay.publish(topic, message)

    async def deliver_remote(self, message: dict, topic: str) -> None:
        """A message made on another instance: only the remote-aware subscribers."""
        await self._deliver(topic, message, remote_only=True)


bus = Bus()

BALL_COLUMNS = """seq, game, innings, over, ball, legal, batter, bowler, runs_bat, extras,
  extra_type, runs, wicket, wicket_kind, dismissed, innings_end, game_end, commentary, commentary_source, created_at"""


def to_ball_json(match_id: str, r: dict) -> dict:
    """DB row -> public JSON. This is the shape sent over REST and WebSocket."""
    return {
        "type": "ball",
        "matchId": match_id,
        "seq": r["seq"],
        "game": r["game"],
        "innings": r["innings"],
        "over": r["over"],
        "ball": r["ball"],
        "label": ball_label(r),
        "legal": r["legal"],
        "batter": r["batter"],
        "bowler": r["bowler"],
        "runsBat": r["runs_bat"],
        "extras": r["extras"],
        "extraType": r["extra_type"],
        "runs": r["runs"],
        "wicket": r["wicket"],
        "wicketKind": r["wicket_kind"],
        "dismissed": r["dismissed"],
        "inningsEnd": r["innings_end"],
        "gameEnd": r["game_end"],
        "commentary": r["commentary"],
        "commentarySource": r.get("commentary_source"),
        "ts": r["created_at"].isoformat(),
    }


def _seed_matches() -> list[dict]:
    return [
        {"id": "demo", "title": "Jaipur Jaguars v Pune Panthers (T20, live demo)",
         "overs": settings.demo_overs, "auto_sim": True},
        {"id": "practice", "title": "Practice match (admin driven)", "overs": 5, "auto_sim": False},
    ]


async def seed_matches() -> None:
    """Create the demo matches if missing; keep their config in sync otherwise.

    If a match's length changed (for example the demo went from 10 to 20 overs), the game in
    progress cannot continue under the new rules, so a fresh game starts. Earlier balls and their
    seq numbers are kept; only the next game is new."""
    for m in _seed_matches():
        async with transaction() as conn:
            cur = await conn.execute(
                "SELECT overs, current_game, last_seq FROM matches WHERE id = %s FOR UPDATE", (m["id"],))
            old = await cur.fetchone()
            if old is None:
                await conn.execute(
                    """INSERT INTO matches (id, title, team_a, team_b, overs, auto_sim, sim_state)
                       VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                    (m["id"], m["title"], TEAMS["A"]["name"], TEAMS["B"]["name"], m["overs"],
                     m["auto_sim"], Json(new_game_state(1))))
                continue
            await conn.execute(
                "UPDATE matches SET title = %s, overs = %s, auto_sim = %s WHERE id = %s",
                (m["title"], m["overs"], m["auto_sim"], m["id"]))
            if old["overs"] != m["overs"] and old["last_seq"] > 0:
                game = old["current_game"] + 1
                await conn.execute(
                    "UPDATE matches SET sim_state = %s, current_game = %s WHERE id = %s",
                    (Json(new_game_state(game)), game, m["id"]))


async def append_balls(match_id: str, count: int = 1, rng=random.random, due_every_ms: int | None = None):
    """Generate `count` deliveries for a match inside one transaction.

    The matches row is locked FOR UPDATE, so concurrent callers (two server instances, or a tick
    racing an admin /simulate call) are serialised and seq stays gapless.

    due_every_ms: only generate if the last ball is at least ~that old. The auto ticker uses it so
    that two instances do not double the pace. Returns None if the match does not exist.
    """
    async with transaction() as conn:
        cur = await conn.execute(
            """SELECT *, EXTRACT(EPOCH FROM (clock_timestamp() - last_ball_at)) * 1000 AS age_ms
                 FROM matches WHERE id = %s FOR UPDATE""",
            (match_id,),
        )
        match = await cur.fetchone()
        if match is None:
            return None
        if due_every_ms is not None and match["age_ms"] is not None \
                and float(match["age_ms"]) < due_every_ms * 0.8:
            return []

        state = match["sim_state"]
        seq = match["last_seq"]
        rows = []
        settled = []
        for _ in range(count):
            ball, state = next_delivery(state, match["overs"], rng)
            seq += 1
            cur = await conn.execute(
                f"""INSERT INTO balls (match_id, seq, game, innings, over, ball, legal, batter, bowler,
                      runs_bat, extras, extra_type, runs, wicket, wicket_kind, dismissed,
                      innings_end, game_end, created_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, clock_timestamp())
                    RETURNING {BALL_COLUMNS}""",
                (match_id, seq, ball["game"], ball["innings"], ball["over"], ball["ball"],
                 ball["legal"], ball["batter"], ball["bowler"], ball["runs_bat"], ball["extras"],
                 ball["extra_type"], ball["runs"], ball["wicket"], ball["wicket_kind"],
                 ball["dismissed"], ball["innings_end"], ball["game_end"]),
            )
            row = await cur.fetchone()
            rows.append(row)
            if over_just_ended(row):
                # Settle the over's predictions in the same transaction as the ball that ended it.
                result = await score_over(conn, match_id, row["game"], row["innings"], row["over"])
                if result["scored"]:
                    settled.append(result)

        await conn.execute(
            """UPDATE matches SET last_seq = %s, sim_state = %s, current_game = %s,
                      last_ball_at = clock_timestamp() WHERE id = %s""",
            (seq, Json(state), state["game"], match_id),
        )
        # Keep the table bounded: drop balls from games that are well in the past.
        if state["game"] - settings.keep_games > 0:
            await conn.execute(
                "DELETE FROM balls WHERE match_id = %s AND game <= %s",
                (match_id, state["game"] - settings.keep_games),
            )
            await conn.execute(
                "DELETE FROM innings_summaries WHERE match_id = %s AND game <= %s",
                (match_id, state["game"] - settings.keep_games),
            )

    balls = [to_ball_json(match_id, r) for r in rows]
    for b in balls:
        await bus.publish(b)
    for result in settled:  # after the balls, so a fan sees the over end before its points move
        await bus.publish({"matchId": match_id, "settled": result}, topic="leaderboard")
    return balls


async def run_auto_sim(stop: asyncio.Event) -> None:
    """Drive every auto_sim match with one ball per tick until `stop` is set.

    Safe to run on several instances: append_balls skips a tick if a ball is not yet due."""
    interval = settings.tick_ms / 1000
    loop = asyncio.get_running_loop()
    next_at = loop.time()
    while not stop.is_set():
        try:
            for row in await fetch_all("SELECT id FROM matches WHERE auto_sim = TRUE"):
                await append_balls(row["id"], 1, due_every_ms=settings.tick_ms)
        except Exception:
            log.exception("simulator tick failed")
        next_at += interval
        try:
            await asyncio.wait_for(stop.wait(), timeout=max(0.0, next_at - loop.time()))
        except asyncio.TimeoutError:
            pass
