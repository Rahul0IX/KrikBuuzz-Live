"""WebSocket hub: one room per match, one bounded queue per client.

Reconnect protocol (subscribe first, then replay):
  1. The client joins the room. From this moment every new ball is queued for it.
  2. The server replays every stored ball with seq > since, in order, straight from the database.
  3. A writer task then drains the queue, skipping any ball whose seq was already sent.

A ball is published only after its transaction commits, so a ball is either in the replay (it
committed before the replay query) or in the queue (it was published after the join), or both.
Never neither, so no gap; the seq check removes the "both" case, so no duplicate.

Ordering: two writers can commit seq 1-5 and seq 6-10 and then publish in either order. Each room
therefore has a sequencer. It publishes strictly in seq order, drops anything it has already
published, and fills a gap from the database before publishing the ball that revealed it. The same
code will sit behind Redis when the hub runs on two instances.

A client too slow to keep up is disconnected instead of stalling everyone else. When it
reconnects with its last seq, the replay catches it up."""
import asyncio
import json
import logging
import re
import time

from fastapi import WebSocket

from . import chat, leaderboard
from .db import fetch_all, fetch_one
from .scoreboard import get_scoreboard
from .simulator import BALL_COLUMNS, to_ball_json

log = logging.getLogger("krikbuzz.hub")

QUEUE_LIMIT = 512
REPLAY_PAGE = 1000

# Close codes (4000-4999 are free for applications).
CLOSE_BAD_REQUEST = 4400
CLOSE_NOT_FOUND = 4404
CLOSE_SINCE_AHEAD = 4409   # client's seq is newer than the server's: resync from 0
CLOSE_TOO_SLOW = 1013      # "try again later"


def dumps(obj) -> str:
    return json.dumps(obj, separators=(",", ":"))


class Client:
    __slots__ = ("ws", "queue", "overflowed")

    def __init__(self, ws: WebSocket | None) -> None:
        self.ws = ws
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_LIMIT)
        self.overflowed = False

    def offer(self, item, droppable: bool = False) -> None:
        """Queue an item. A droppable one (chat) is skipped once the queue is half full, so a burst
        of chat can never push a slow fan over the limit and get them disconnected: balls come first."""
        if droppable and self.queue.qsize() >= QUEUE_LIMIT // 2:
            return
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull:
            self.overflowed = True


class Room:
    """Clients watching one match, plus the highest seq already published to them."""
    __slots__ = ("clients", "lock", "upto")

    def __init__(self, upto: int) -> None:
        self.clients: set[Client] = set()
        self.lock = asyncio.Lock()
        self.upto = upto


class Hub:
    def __init__(self) -> None:
        self.rooms: dict[str, Room] = {}

    def join(self, match_id: str, client: Client, last_seq: int) -> None:
        room = self.rooms.get(match_id)
        if room is None:
            room = self.rooms[match_id] = Room(last_seq)
        room.clients.add(client)

    def leave(self, match_id: str, client: Client) -> None:
        room = self.rooms.get(match_id)
        if room:
            room.clients.discard(client)
            if not room.clients:
                del self.rooms[match_id]

    def count(self, match_id: str | None = None) -> int:
        if match_id is not None:
            room = self.rooms.get(match_id)
            return len(room.clients) if room else 0
        return sum(len(r.clients) for r in self.rooms.values())

    async def run_catch_up(self, stop: asyncio.Event, interval_s: float) -> None:
        """Safety net: every few seconds, publish any ball that is in the database but that this
        instance has not heard about (it was stored by another instance and the Redis message was
        lost, or there is no Redis). Cheap: one query for all rooms with fans on this instance."""
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval_s)
                return
            except asyncio.TimeoutError:
                pass
            try:
                await self.catch_up()
            except Exception:
                log.exception("catch-up failed")

    async def catch_up(self) -> None:
        ids = list(self.rooms)
        if not ids:
            return
        rows = await fetch_all("SELECT id, last_seq FROM matches WHERE id = ANY(%s)", (ids,))
        for row in rows:
            room = self.rooms.get(row["id"])
            if room is None or row["last_seq"] <= room.upto:
                continue
            async with room.lock:
                while room.upto < row["last_seq"]:
                    balls = await fetch_all(
                        f"""SELECT {BALL_COLUMNS} FROM balls WHERE match_id = %s AND seq > %s AND seq <= %s
                             ORDER BY seq LIMIT 200""",
                        (row["id"], room.upto, row["last_seq"]),
                    )
                    if not balls:
                        room.upto = row["last_seq"]   # those balls were pruned: nothing to send
                        break
                    for ball in balls:
                        await self._publish(room, to_ball_json(row["id"], ball))

    async def on_ball(self, ball: dict) -> None:
        """Bus subscriber: called once per committed ball, possibly out of order or twice."""
        room = self.rooms.get(ball["matchId"])
        if not room:
            return
        async with room.lock:
            seq = ball["seq"]
            if seq <= room.upto:
                return  # already published (it arrived late, or twice)
            if seq > room.upto + 1:
                rows = await fetch_all(
                    f"""SELECT {BALL_COLUMNS} FROM balls
                         WHERE match_id = %s AND seq > %s AND seq < %s ORDER BY seq""",
                    (ball["matchId"], room.upto, seq),
                )
                for row in rows:
                    await self._publish(room, to_ball_json(ball["matchId"], row))
            await self._publish(room, ball)

    async def on_settled(self, event: dict) -> None:
        """Bus subscriber: an over's predictions were just scored, so the leaderboard moved."""
        match_id = event["matchId"]
        leaderboard.invalidate(match_id)  # even with nobody connected here, the next read must be fresh
        room = self.rooms.get(match_id)
        if not room:
            return
        rows = await leaderboard.top(match_id)
        text = dumps(leaderboard.message(match_id, rows, event["settled"]))
        async with room.lock:  # not in the middle of a ball's publish
            for client in list(room.clients):
                client.offer((None, text, None))

    async def on_chat(self, message: dict) -> None:
        """Bus subscriber: a fan posted a chat message."""
        match_id = message["matchId"]
        chat.invalidate_recent(match_id)
        room = self.rooms.get(match_id)
        if not room:
            return
        text = dumps(message)
        for client in list(room.clients):
            client.offer((None, text, None), droppable=True)

    async def on_commentary(self, line: dict) -> None:
        """Bus subscriber: the commentary line for a ball is ready. Like chat, it is shed first."""
        room = self.rooms.get(line["matchId"])
        if not room:
            return
        text = dumps(line)
        for client in list(room.clients):
            client.offer((None, text, None), droppable=True)

    async def on_summary(self, summary: dict) -> None:
        """Bus subscriber: the highlights for a finished innings are ready."""
        room = self.rooms.get(summary["matchId"])
        if not room:
            return
        text = dumps(summary)
        for client in list(room.clients):
            client.offer((None, text, None))

    async def _publish(self, room: Room, ball: dict) -> None:
        """Serialise once, then offer to every client in the room."""
        # The ball goes out first. The scoreboard (three database queries) follows straight after, so a
        # slow query can delay the scoreboard a little but never the ball that fans are waiting for.
        seq = ball["seq"]
        room.upto = seq
        item = (seq, dumps(ball), None)
        for client in list(room.clients):
            client.offer(item)
        score = await get_scoreboard(ball["matchId"], upto_seq=seq)
        item = (seq, None, dumps(score))
        for client in list(room.clients):
            client.offer(item)

    async def serve(self, ws: WebSocket) -> None:
        await ws.accept()
        match_id = ws.query_params.get("matchId")
        since_raw = ws.query_params.get("since", "0")
        if not match_id:
            return await ws.close(code=CLOSE_BAD_REQUEST, reason="matchId is required")
        if not re.fullmatch(r"\d+", since_raw):
            return await ws.close(code=CLOSE_BAD_REQUEST, reason="since must be a non-negative integer")
        since = int(since_raw)
        match = await fetch_one("SELECT last_seq FROM matches WHERE id = %s", (match_id,))
        if match is None:
            return await ws.close(code=CLOSE_NOT_FOUND, reason="Match not found")
        if since > match["last_seq"]:
            return await ws.close(code=CLOSE_SINCE_AHEAD, reason="since is ahead of the server; resync from 0")

        client = Client(ws)
        self.join(match_id, client, match["last_seq"])  # 1. subscribe first
        try:
            last_sent = await self._replay(ws, match_id, since)  # 2. then replay from the database
            await ws.send_text(dumps(await get_scoreboard(match_id, upto_seq=last_sent)))
            await ws.send_text(dumps(leaderboard.message(match_id, await leaderboard.top(match_id))))
            await ws.send_text(dumps({"type": "chat_history", "matchId": match_id,
                                      "messages": await chat.recent(match_id)}))

            writer = asyncio.create_task(self._writer(client, last_sent))  # 3. then go live
            reader = asyncio.create_task(self._reader(client))
            done, pending = await asyncio.wait({writer, reader}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                if task.exception() is not None:
                    log.debug("websocket ended: %r", task.exception())
        except Exception as exc:  # client went away mid-replay, or the socket closed under us
            log.debug("websocket error: %r", exc)
        finally:
            self.leave(match_id, client)
            try:
                await ws.close()
            except Exception:
                pass

    async def _replay(self, ws: WebSocket, match_id: str, since: int) -> int:
        last = since
        while True:
            rows = await fetch_all(
                f"SELECT {BALL_COLUMNS} FROM balls WHERE match_id = %s AND seq > %s ORDER BY seq LIMIT %s",
                (match_id, last, REPLAY_PAGE),
            )
            for row in rows:
                await ws.send_text(dumps(to_ball_json(match_id, row)))
            if rows:
                last = rows[-1]["seq"]
            if len(rows) < REPLAY_PAGE:
                return last

    async def _writer(self, client: Client, last_sent: int) -> None:
        ws = client.ws
        last_score = last_sent           # the join snapshot already carried the scoreboard up to here
        while True:
            seq, text, score_text = await client.queue.get()
            if client.overflowed:
                await ws.close(code=CLOSE_TOO_SLOW, reason="Too slow; reconnect with your last seq")
                return
            if seq is None:              # control message (pong, leaderboard)
                await ws.send_text(text)
                continue
            if text is None:             # the scoreboard that follows a ball
                if seq > last_score:
                    await ws.send_text(score_text)
                    last_score = seq
                continue
            if seq <= last_sent:         # already delivered by the replay
                continue
            await ws.send_text(text)
            last_sent = seq
            if score_text is not None:   # ball and scoreboard queued together
                await ws.send_text(score_text)
                last_score = seq

    async def _reader(self, client: Client) -> None:
        while True:
            message = await client.ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            try:
                data = json.loads(message.get("text") or "")
            except ValueError:
                continue
            if isinstance(data, dict) and data.get("type") == "ping":
                client.offer((None, dumps({"type": "pong", "ts": int(time.time() * 1000)}), None))


hub = Hub()
