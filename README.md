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

Run the tests with `cd backend && python -m pytest`. They need `TEST_DATABASE_URL`, and they wipe that database.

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
| POST | `/api/matches/:id/simulate` | Bearer, admin | `{balls?: 1..60}` bowls that many deliveries now |

Reading the scoreboard needs no login. Anything that writes (predictions, chat) will need a Bearer token. Errors are JSON: `{ "error": "..." }`.

## Realtime: WebSocket `/ws`

`ws://host/ws?matchId=<id>&since=<seq>`

- `since` is the last `seq` the client has. Omit it (or send `0`) for a full replay.
- Server messages: `{"type":"ball","seq":N,...}` for each delivery, a `{"type":"scoreboard",...}` after every ball and once after a replay, and `{"type":"pong","ts":...}`.
- The client may send `{"type":"ping"}` at any time.
- Close codes: `4400` bad request, `4404` unknown match, `4409` `since` is ahead of the server (the client should resync from 0), `1013` client too slow.

**How a reconnecting fan gets the balls it missed.** The server subscribes the socket to the match room first, then reads every ball with `seq > since` from the database and sends them in order, then lets live balls flow. A ball is published only after its transaction commits, so every ball is in the replay, in the live queue, or both, never in neither. Anything seen twice is dropped on `seq <= last_sent`. Each room has a sequencer that publishes strictly in `seq` order and fills any gap from the database, so concurrent writers cannot reorder balls on the wire.

Each client has a bounded send queue (512 messages). A client that cannot keep up is closed with `1013` instead of holding memory for everyone else, and catches up by reconnecting with its last `seq`.

The React client (`client/src/useMatchFeed.js`) keeps its last `seq`, reconnects with exponential backoff and jitter (1 s to 10 s), pings every 15 s and reconnects after 35 s of silence. It also reconnects straight away when the browser comes back online or the tab becomes visible.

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
| M4 Predictions and leaderboard | Planned |
| M5 Fan chat, rate limit, moderation | Planned |
| M6 Per-ball commentary and Ask the match | Planned |
| M7 Responsive UI and accessibility | In progress (mobile-first live view, connection status announced; polish to come) |
| G1 Two hubs with Redis pub/sub | Planned |
| G2 Innings summary | Planned |

## Design notes

- `seq` is per match, gapless and strictly increasing. It is assigned inside the same transaction that stores the ball, while the match row is locked `FOR UPDATE`, so concurrent writers cannot skip or duplicate a number.
- The simulator can run on several server instances at once. Before bowling, each tick checks (using the database clock) that the last ball is old enough, so two instances do not double the pace.
- Old games are pruned (`KEEP_GAMES`, default 5) so the demo match can loop forever without the table growing without bound. `seq` keeps increasing across games.
- Passwords are hashed with bcrypt. Tokens are HS256 JWTs, but the role is always re-read from the database (cached for 10 s), so a token cannot carry a stale or forged role.
- The scoreboard is always computed from the stored balls, never kept as a running counter, so it cannot drift from the feed. Overs count legal balls only and the run rate is `runs * 6 / legal_balls`.
- Single server process for now: the hub is in memory and fed by the in-process ball bus. A second hub fed through Redis pub/sub is planned (G1).
