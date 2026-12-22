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
| POST | `/api/matches/:id/simulate` | Bearer, admin | `{balls?: 1..60}` bowls that many deliveries now |

Reading the scoreboard needs no login. Anything that writes (predictions, chat) will need a Bearer token. Errors are JSON: `{ "error": "..." }`.

## Feature status

| Feature | Status |
|---------|--------|
| M1 Auth and roles | Done |
| M2 Live feed, sequenced balls | Done; scoreboard maths next |
| M3 WebSocket fan-out and reconnect replay | Next |
| M4 Predictions and leaderboard | Planned |
| M5 Fan chat, rate limit, moderation | Planned |
| M6 Per-ball commentary and Ask the match | Planned |
| M7 Responsive UI and accessibility | Started (feed and login, mobile-first) |
| G1 Two hubs with Redis pub/sub | Planned |
| G2 Innings summary | Planned |

## Design notes

- `seq` is per match, gapless and strictly increasing. It is assigned inside the same transaction that stores the ball, while the match row is locked `FOR UPDATE`, so concurrent writers cannot skip or duplicate a number.
- The simulator can run on several server instances at once. Before bowling, each tick checks (using the database clock) that the last ball is old enough, so two instances do not double the pace.
- Old games are pruned (`KEEP_GAMES`, default 5) so the demo match can loop forever without the table growing without bound. `seq` keeps increasing across games.
- Passwords are hashed with bcrypt. Tokens are HS256 JWTs, but the role is always re-read from the database (cached for 10 s), so a token cannot carry a stale or forged role.
- The client polls `/balls?since=<seq>` for now. This is replaced by a WebSocket with the same `since` replay.
