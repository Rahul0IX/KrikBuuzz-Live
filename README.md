# Krikbuzz Live

A real-time cricket match centre: live scoreboard, ball-by-ball feed, over predictions, fan chat and per-ball commentary.

An always-live demo match (id `demo`) is driven by a built-in ball simulator, so there is always something happening.

**Stack:** React (Vite) client, Python FastAPI backend, PostgreSQL.

```
client/    React app (Vite)
backend/   FastAPI app, ball engine, schema, tests
```

## Setup

Requirements: Python 3.11+, Node 20+, PostgreSQL 14+.

```bash
# 1. Database: two empty databases, one for the app and one for tests
createdb krikbuzz
createdb krikbuzz_test

# 2. Configuration
cp .env.example .env     # set DATABASE_URL, TEST_DATABASE_URL and JWT_SECRET (see the comments)

# 3. Backend
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m uvicorn app.main:app --port 8000     # migrates, seeds users and matches, starts the simulator

# 4. Client (new terminal)
cd client
npm install
npm run dev                                    # http://localhost:5173, proxies /api to :8000
```

Run the backend tests with `cd backend && python -m pytest`. They need `TEST_DATABASE_URL`, and they wipe that database. Client logic tests: `cd client && npm test`.

Nothing secret is committed: `.env` is git-ignored and `.env.example` holds placeholders only.

## Test logins

Seeded on every start from the `ADMIN_*` and `FAN_*` variables in `.env.example`. These are demo accounts for the test deployment.

| Role  | Email               | Password    |
|-------|---------------------|-------------|
| admin | admin@krikbuzz.test | Admin#12345 |
| fan   | fan@krikbuzz.test   | Fan#12345   |

Anyone who signs up through the API is a `fan`. The role is never read from the request.

## Matches

| id         | What it is                                                           |
|------------|----------------------------------------------------------------------|
| `demo`     | Always live. One ball every `SIM_TICK_MS` (2.5 s), loops forever.     |
| `practice` | Silent until an admin calls `POST /api/matches/practice/simulate`.    |

Overs are numbered like cricket ball notation: ball `3.2` is the second legal ball of over index 3 (the fourth over), and `over` in the API is that 0-based index. Wides and no-balls are stored and score runs, but they are not legal balls and do not advance the over.

## API

| Method | Path | Auth | Notes |
|--------|------|------|-------|
| GET  | `/api/health` | none | `{ "status": "ok" }` |
| POST | `/api/auth/signup` | none | `{email, password, name}` returns `{token, user}` (201) |
| POST | `/api/auth/login` | none | `{email, password}` returns `{token, user}` |
| GET  | `/api/auth/me` | Bearer | current user |
| GET  | `/api/matches` | none | list matches |
| GET  | `/api/matches/:id/balls?since=<seq>` | none | `{balls: [...]}`, every ball after `seq`, ascending |
| GET  | `/api/matches/:id/scoreboard` | none | innings totals, overs (legal balls only), run rate, target, required rate, result |
| POST | `/api/matches/:id/predictions` | Bearer | `{innings: 1\|2, over, bucket: "0-5"\|"6-10"\|"11+"}`; 409 once the over has started |
| GET  | `/api/matches/:id/predictions` | Bearer | your predictions for the current game, and your total points |
| GET  | `/api/matches/:id/leaderboard?limit=` | none | ranked fans; with a Bearer token it also returns your own line as `me` |
| POST | `/api/matches/:id/chat` | Bearer | `{text}`; 429 over the rate limit, 422 if moderation refuses it |
| GET  | `/api/matches/:id/chat?since=<id>` | none | chat messages after `id` (or the latest ones), oldest first |
| POST | `/api/matches/:id/simulate` | Bearer, admin | `{balls?: 1..60}` bowls that many deliveries now |

Reading the scoreboard, leaderboard and chat needs no login. Anything that writes (predictions, chat) needs a Bearer token. Errors are JSON: `{ "error": "..." }`.

## Realtime: WebSocket `/ws`

`ws://host/ws?matchId=<id>&since=<seq>`

- `since` is the last `seq` the client has. Omit it (or send `0`) for a full replay.
- Server messages:
  - `{"type":"ball","seq":N,...}` for each delivery, and `{"type":"scoreboard",...}` after every ball.
  - `{"type":"leaderboard","top":[...],"settled":{...}}` whenever an over's predictions are scored (`settled` says which over and how many runs it made).
  - `{"type":"chat",...}` for each new chat message.
  - `{"type":"pong","ts":...}` in answer to a ping.
  - After the replay, every connection gets a snapshot: the scoreboard, the current leaderboard (`settled` is null) and `{"type":"chat_history","messages":[...]}` with the last 30 messages. The client merges chat by `id`, so repeats are harmless.
- The client may send `{"type":"ping"}` at any time.
- Close codes: `4400` bad request, `4404` unknown match, `4409` `since` is ahead of the server (the client should resync from 0), `1013` client too slow.

**How a reconnecting fan gets the balls it missed.** The server subscribes the socket to the match room first, then reads every ball with `seq > since` from the database and sends them in order, then lets live balls flow. A ball is published only after its transaction commits, so every ball is in the replay, in the live queue, or both, never in neither. Anything seen twice is dropped on `seq <= last_sent`. Each room has a sequencer that publishes strictly in `seq` order and fills any gap from the database, so concurrent writers cannot reorder balls on the wire.

Each client has a bounded send queue (512 messages). A client that cannot keep up is closed with `1013` instead of holding memory for everyone else, and catches up by reconnecting with its last `seq`. Chat is shed first: once a client's queue is half full, new chat messages are skipped for that client, so a burst of chat can never get a fan disconnected and cost them balls.

The React client (`client/src/useMatchFeed.js`) keeps its last `seq`, reconnects with exponential backoff and jitter (1 s to 10 s), pings every 15 s and reconnects after 35 s of silence. It also reconnects straight away when the browser comes back online or the tab becomes visible.

## Predictions, leaderboard and chat

**Predictions.** A fan predicts the runs in one over as a bucket (`0-5`, `6-10`, `11+`). An over locks when its first delivery is stored (a wide counts), and a prediction can be changed until then. The lock and the ball insert exclude each other through the match row (a ball holds it `FOR UPDATE`, a prediction `FOR SHARE`), so a prediction either commits before the over's first ball or is refused with 409. A test hammers the endpoint with eight fans while a ball is bowled and checks that every accepted prediction was stored before that ball. When the over ends (sixth legal ball, or the innings ending), its predictions are scored in the same transaction as that ball: 10 points for the exact bucket, 3 for the adjacent one, 0 otherwise. The over total counts every run off its deliveries, extras included. If an innings ends early (all out), predictions for overs that never happened stay unscored.

**Leaderboard.** Running totals per fan live in a `scores` table, updated by the same statement that scores the over, so a read is an index scan of the top N, not an aggregate over every prediction. Equal points share a rank (1, 2, 2, 4). Totals are per match and carry across the demo's looping games. Reads go through a 2 s cache that is dropped as soon as an over is settled, and concurrent misses share one query.

**Chat.** At most 5 messages per 10 seconds per fan (429 with `Retry-After`; refused and blocked attempts count too). Messages are at most 280 characters, trimmed and stripped of control and zero-width characters. Moderation is a rule-based blocklist that sees through leetspeak, stretched letters and `f.u.c.k` / `f u c k`, and also refuses links and repeated-character or repeated-word spam; a refused message gets 422 and is not stored. It is a short readable list, so it will not catch everything. The rate limiter is in memory per server process, so with several instances the effective limit is the limit times the number of instances.

## Load test

```bash
cd backend
python scripts/load_test.py --url http://localhost:8000 --match demo --clients 50 --balls 20 --drop 10 --offline 6
```

It opens the clients, drops some of them part-way through, reconnects them with their last `seq`, and checks that every client received every ball exactly once and in order, and that fan-out latency stays under `--max-ms` (default 1000). With `--drive` it bowls balls itself as an admin on a match that is not running, which makes the run fast and repeatable.

Measured on one machine (server and 50 clients together, so treat it as a correctness check rather than a capacity figure): 50 of 50 clients complete with no gaps or duplicates, latency p50 4 ms, p95 7 ms, max 7 ms, with 10 clients dropped and reconnected.

## Feature status

| Feature | Status |
|---------|--------|
| M1 Auth and roles | Done |
| M2 Live feed and scoreboard (legal-ball overs, run rate) | Done |
| M3 WebSocket fan-out and reconnect replay | Done |
| M4 Predictions and leaderboard | Done |
| M5 Fan chat, rate limit, moderation | Done |
| M6 Per-ball commentary and Ask the match | Planned |
| M7 Responsive UI and accessibility | In progress (mobile-first layout, two columns on desktop, live regions, keyboard and screen-reader labels; final pass to come) |
| G1 Two hubs with Redis pub/sub | Planned |
| G2 Innings summary | Planned |

## Design notes

- `seq` is per match, gapless and strictly increasing. It is assigned inside the same transaction that stores the ball, while the match row is locked `FOR UPDATE`, so concurrent writers cannot skip or duplicate a number.
- The simulator can run on several server instances at once. Before bowling, each tick checks (using the database clock) that the last ball is old enough, so two instances do not double the pace.
- Old games are pruned (`KEEP_GAMES`, default 5) so the demo match can loop forever without the table growing without bound. `seq` keeps increasing across games.
- Passwords are hashed with bcrypt. Tokens are HS256 JWTs, but the role is always re-read from the database (cached for 10 s), so a token cannot carry a stale or forged role.
- The scoreboard is always computed from the stored balls, never kept as a running counter, so it cannot drift from the feed. Overs count legal balls only and the run rate is `runs * 6 / legal_balls`.
- Single server process for now: the hub is in memory and fed by the in-process ball bus. A second hub fed through Redis pub/sub is planned (G1).
