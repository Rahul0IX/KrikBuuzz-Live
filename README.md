# Krikbuzz Live

A real-time cricket match centre: live scoreboard, ball-by-ball feed, over predictions, fan chat and per-ball commentary.

An always-live demo match (id `demo`) is a T20: 20 overs an innings, at most 4 overs per bowler, a chase in the second innings, then a new game starts. A built-in ball simulator drives it, so there is always something happening. The length is the `DEMO_OVERS` setting (default 20).

**Live link:** https://krikbuuzz-live.onrender.com (note the double "u"). It runs on a free hosting tier that sleeps when idle, so the first visit after a quiet period can take about a minute to wake; reload once if the page shows a loading screen. The demo match carries on from where it was.

**Stack:** React (Vite) client, Python FastAPI backend, PostgreSQL, optional Redis. How it fits together, the data model, the trade-offs and what breaks first at 100,000 fans are in [ARCHITECTURE.md](ARCHITECTURE.md).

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

## Run it as one service (Docker)

The API serves the built client too, so one container is the whole product (`Dockerfile`: builds the client, then runs the API with `CLIENT_DIR` pointing at it).

```bash
cp .env.example .env        # set JWT_SECRET at least; add LLM_API_KEY for the model features
docker compose up --build   # Postgres, Redis, two API instances behind nginx
# open http://localhost:8080
```

`docker-compose.yml` runs two API instances against one Postgres and one Redis, with nginx passing WebSocket upgrades through and spreading fans across both. To run a single container, build the image and give it `DATABASE_URL`, `JWT_SECRET` and optionally `REDIS_URL`, `LLM_*`; it listens on `$PORT` (default 8000) and `/api/health` is its health check.

Deploying to a host: use any platform that runs a Docker image and offers Postgres (Render, Railway, Fly.io and similar). Set the environment variables from `.env.example` in its dashboard (never commit them), point `DATABASE_URL` at the managed database, and the service migrates and seeds itself on start. Add `REDIS_URL` if you run more than one instance. The Dockerfile builds and runs on Render (single instance). The compose file with two instances and nginx was not run in the development sandbox, which has no Docker; the same two-instance behaviour is covered by the Redis relay tests and a two-process load test.

## Test logins

Seeded on every start from the `ADMIN_*` and `FAN_*` variables in `.env.example`. These are demo accounts for the test deployment.

| Role  | Email               | Password    |
|-------|---------------------|-------------|
| admin | admin@krikbuzz.test | Admin#12345 |
| fan   | fan@krikbuzz.test   | Fan#12345   |

## Signing up

Registration is open to anyone. On the site choose **New here? Create an account** under the login form, then press **Sign up**, enter a name, an email and a password (8 to 72 characters), and you are signed in straight away. The same works over the API: `POST /api/auth/signup {email, password, name}` returns `{token, user}`. An email can be registered once (a second attempt gets 409), emails are stored lowercased, passwords are hashed with bcrypt, and repeated failed logins are throttled per client address (8 wrong passwords for one email, or 40 in all, from one address in 5 minutes), so guessing at someone's email from elsewhere cannot lock them out. Sign-ups are limited per client address (`SIGNUP_PER_10MIN`, default 100, answered with 429 and `Retry-After`), so one address cannot create accounts in bulk while a shared address such as a classroom still works. The address comes from `X-Forwarded-For`, but only the entry the proxy itself appended is trusted (`TRUSTED_PROXY_HOPS`, default 1; use 0 when nothing sits in front of the app), so a forged header cannot dodge the limits. There is no email confirmation step.

Everyone who signs up is a `fan`: they can predict, chat and ask questions. The role is never read from the request, so nobody can sign up as an admin. Admin accounts exist only through the `ADMIN_*` settings on the server, and only an admin can use `POST /api/matches/:id/simulate`.

## Matches

| id         | What it is                                                           |
|------------|----------------------------------------------------------------------|
| `demo`     | Always live. One ball every `SIM_TICK_MS` (2.5 s; capped at 3 s), loops forever. |
| `practice` | Silent until an admin calls `POST /api/matches/practice/simulate`.    |

Over numbering, in one place: **the API counts overs from 0, text for people counts from 1.** Ball `3.2` is the second legal ball of over index 3, which fans see as "over 4". So the `over` field in balls, the `over` in a prediction body and in `settled` messages are 0-based (a T20 innings has `over` 0 to 19), while the page ("Predict the over", the innings summary's "over 8") and the answers from "Ask the match" (`get_over_summary`) say 1 to 20. Wides and no-balls are stored and score runs, but they are not legal balls and do not advance the over.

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
| GET  | `/api/matches/:id/scorecard` | none | full batting and bowling cards, extras, fall of wickets, who is at the crease, the partnership and every over's balls; computed from the stored balls (cached until the next ball), so it always agrees with the scoreboard |
| POST | `/api/matches/:id/predictions` | Bearer | `{innings: 1\|2, over, bucket: "0-5"\|"6-10"\|"11+"}`; 409 if you already predicted that over or it has started |
| GET  | `/api/matches/:id/predictions` | Bearer | your predictions for the current game, and your total points |
| GET  | `/api/matches/:id/leaderboard?limit=` | none | ranked fans; with a Bearer token it also returns your own line as `me` |
| POST | `/api/matches/:id/chat` | Bearer | `{text}`; 429 over the rate limit, 422 if moderation refuses it, 403 if you are muted |
| DELETE | `/api/matches/:id/chat/:messageId` | Bearer, admin | removes a message for everyone; watchers get `{"type":"chat_removed","id":N}` |
| POST | `/api/matches/:id/chat/mute` | Bearer, admin | `{userId, minutes}` (1 to 1440, default 10): the fan can read but not post until it ends; admins cannot be muted |
| DELETE | `/api/matches/:id/chat/mute/:userId` | Bearer, admin | lifts a mute |
| GET  | `/api/matches/:id/chat?since=<id>` | none | chat messages after `id` (or the latest ones), oldest first |
| POST | `/api/matches/:id/ask` | Bearer | `{question}` returns `{answer, sources}` (plus `mode: "rules"` when no model answered); 6 per minute per fan |
| POST | `/api/matches/:id/simulate` | Bearer, admin | `{balls?: 1..60}` bowls that many deliveries now |

Reading the scoreboard, leaderboard and chat needs no login. Anything that writes (predictions, chat) needs a Bearer token. Errors are JSON: `{ "error": "..." }`.

## Realtime: WebSocket `/ws`

`ws://host/ws?matchId=<id>&since=<seq>`

- `since` is the last `seq` the client has. Omit it (or send `0`) for a full replay.
- Server messages:
  - `{"type":"ball","seq":N,...}` for each delivery, and `{"type":"scoreboard",...}` after every ball.
  - `{"type":"leaderboard","top":[...],"settled":{...}}` whenever an over's predictions are scored (`settled` says which over and how many runs it made).
  - `{"type":"chat",...}` for each new chat message, and `{"type":"chat_removed","id":N}` when an admin deletes one.
  - `{"type":"commentary","seq":N,"text":...,"source":"llm"|"template"}` when the line for ball `N` is ready. It arrives after its ball; balls replayed later already carry their `commentary`.
  - `{"type":"pong","ts":...}` in answer to a ping.
  - After the replay, every connection gets a snapshot: the scoreboard, the current leaderboard (`settled` is null) and `{"type":"chat_history","messages":[...]}` with the last 30 messages. The client merges chat by `id`, so repeats are harmless.
- The client may send `{"type":"ping"}` at any time.
- Close codes: `4400` bad request, `4404` unknown match, `4409` `since` is ahead of the server (the client should resync from 0), `1013` client too slow.

**How a reconnecting fan gets the balls it missed.** The server subscribes the socket to the match room first, then reads every ball with `seq > since` from the database and sends them in order, then lets live balls flow. A ball is published only after its transaction commits, so every ball is in the replay, in the live queue, or both, never in neither. Anything seen twice is dropped on `seq <= last_sent`. Each room has a sequencer that publishes strictly in `seq` order and fills any gap from the database, so concurrent writers cannot reorder balls on the wire. A small watchdog logs `event loop was blocked for N ms` (and how long the host throttled the CPU in the same stretch) whenever the server stalls, so a slow delivery can be traced to the host or to the network. The ball message is queued to every fan first and its scoreboard follows straight after, so a slow scoreboard query can never delay the ball itself.

Each client has a bounded send queue (512 messages). A client that cannot keep up is closed with `1013` instead of holding memory for everyone else, and catches up by reconnecting with its last `seq`. Chat and commentary are shed first: once a client's queue is half full, new ones are skipped for that client, so a burst of chat can never get a fan disconnected and cost them balls.

The React client (`client/src/useMatchFeed.js`) keeps its last `seq`, reconnects with exponential backoff and jitter (1 s to 10 s), pings every 15 s and reconnects after 35 s of silence. It also reconnects straight away when the browser comes back online or the tab becomes visible.

## Predictions, leaderboard and chat

**Predictions.** A fan predicts the runs in one over as a bucket (`0-5`, `6-10`, `11+`). A fan gets one prediction per over; a second attempt for the same over is refused with 409 and the first one stands. An over locks when its first delivery is stored (a wide counts). The lock and the ball insert exclude each other through the match row (a ball holds it `FOR UPDATE`, a prediction `FOR SHARE`), so a prediction either commits before the over's first ball or is refused with 409. A test hammers the endpoint with eight fans while a ball is bowled and checks that every accepted prediction was stored before that ball. When the over ends (sixth legal ball, or the innings ending), its predictions are scored in the same transaction as that ball: 10 points for the exact bucket, 3 for the adjacent one, 0 otherwise. The over total counts every run off its deliveries, extras included. If an innings ends early (all out), predictions for overs that never happened stay unscored.

**Leaderboard.** Running totals per fan live in a `scores` table, updated by the same statement that scores the over, so a read is an index scan of the top N, not an aggregate over every prediction. Equal points share a rank (1, 2, 2, 4). Totals are per match and carry across the demo's looping games. Reads go through a 2 s cache that is dropped as soon as an over is settled, and concurrent misses share one query.

**Chat.** At most 5 messages per 10 seconds per fan (429 with `Retry-After`; refused and blocked attempts count too). Messages are at most 280 characters, trimmed and stripped of control and zero-width characters. Moderation has two layers. A blocklist runs first and is free: it sees through leetspeak, stretched letters and `f.u.c.k` / `f u c k`, and also refuses links and repeated-character or repeated-word spam. What it lets through is judged by the language model (insults without a listed word, threats, scams, personal information). The message goes to the model as data inside JSON with a warning that it is untrusted, the verdict must be exactly `allow` or `block`, and repeated messages are judged once. If the model is not configured, is slow (2 s limit), is tripped or answers oddly, the blocklist alone decides, so the chat never depends on the model. A refused message gets 422 and is not stored. **Moderator tools.** An admin sees Delete and Mute (10 minutes) buttons beside each message on the page. Deleting removes the stored message and tells every connected client (on every instance, through the same relay as chat) to drop it; a client that reconnects gets a history without it. A mute is a timestamp on the user, checked on every post, so it holds across instances and restarts and ends by itself. The rate limiter is in memory per server process, so with several instances the effective limit is the limit times the number of instances.

## Language model features

Per-ball commentary, "Ask the match" and the second layer of chat moderation use a language model through any OpenAI-compatible chat completions API. Set `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL` (see `.env.example`); the key lives only in your environment. `LLM_REASONING_EFFORT` (optional, for example `low`) is passed through for models that think before answering. Without a key everything still works: commentary falls back to templates, chat uses the blocklist only, and "Ask the match" answers the common questions from fixed patterns (see below).

**Small quotas.** Free model tiers can allow only a handful of requests a minute and a few dozen a day, far fewer than one per ball. When the provider answers 429 the app stops calling it at once and waits (twice the breaker pause, or longer if the provider asks). Two optional settings stretch a small quota: `COMMENTARY_PER_MIN` caps commentary calls per minute (the rest get template lines), and `LLM_ONLY_WHEN_WATCHED` (on by default) uses the model for commentary and innings summaries only while a fan has the match open on that instance. With nobody watching, balls get the template line and the summary is written the first time someone asks for it. Chat moderation and "Ask the match" are triggered by fans, so they only spend requests when a fan acts. Pick a model whose limits fit; the status the provider returns is logged in full.

**Keeping the model off the critical path** (`app/llm.py`). Every call has a timeout (`LLM_TIMEOUT_S`), calls in flight are capped (`LLM_CONCURRENCY`), and after five failures in a row a circuit breaker stops calling for 30 seconds so callers go straight to their fallback instead of each waiting out a timeout.

**Commentary** (`app/commentary.py`). A ball is stored and broadcast first; its line is written afterwards in the background, stored against the ball's `seq` and broadcast as a `commentary` message. The model gets only that delivery's facts and the score after it, as JSON, and is told to use nothing else. The reply is then checked in code (`app/grounding.py`): every number must appear in the facts and every mid-sentence proper noun must be a name from the facts. A reply that fails, a timeout, an error or an open breaker all produce a plain template line built from the same facts, so every ball gets a correct line. If more than 100 lines are waiting, the model is skipped. `balls.commentary_source` records whether a line came from the model or a template.

**Ask the match** (`app/ask.py`, `app/match_tools.py`). The model never sees the database and never writes SQL. It can call seven fixed tools, each a parameterised query for one match with typed arguments:

| Tool | Returns |
|------|---------|
| `get_scoreboard` | runs, wickets, overs, run rate, target, runs needed, result |
| `get_run_rate` | run rate per innings and the required rate |
| `get_top_scorers` | leading batters: runs, balls faced, fours, sixes, strike rate |
| `get_wickets` | who was out, how, and the bowler; plus the total |
| `get_bowling_figures` | bowlers ranked by wickets: overs, runs conceded, wickets, economy |
| `get_over_summary` | runs, wickets and deliveries in one over (overs numbered from 1) |
| `get_recent_balls` | the latest deliveries |

An answer is accepted only if it follows a tool call, and every number and name in it must appear in the tool results. What the fan typed is not evidence, so "Did Verma score 100?" cannot be answered "Yes, Verma scored 100" when the data says 12; numbers spelled out ("fifty") are checked like digits, and milestone words ("century", "hat-trick", "duck") are refused unless the data itself says them. If it does not, the model is told what was wrong and gets one rewrite; after that the fan gets "I can't answer that from this match's data." The worst case is a refusal, never an unchecked answer. Bad tool names or arguments are returned to the model as errors and nothing is run. The response includes `sources`, the tools that were used. A whole request is capped at 15 seconds.

**Without a model** (`app/ask_rules.py`). If no model is configured, or it errors, is over quota or is too slow, the question is matched against a short list of patterns (score, run rate or required rate, top scorers, wickets, bowling figures, "over N", the latest balls, with "first innings" or "chase" to pick an innings) and answered from the same seven tools with a fixed sentence for each, for example "Jaipur Jaguars 15/1 after 1.3 overs (run rate 10.0)." Every figure is copied from a tool result and the sentence goes through the same grounding check. The response carries `"mode": "rules"`. Forecasts ("who will win?"), general cricket questions and anything else the patterns do not cover get a plain "I can't answer that right now" line that lists what can be asked; there is no guess. Login and the 6-per-minute limit still apply.

What the checks do not do: they confirm an answer brings no number or name that the data lacks, not that every sentence is true: a correct number attached to the wrong player would still pass. The tools return exact, precomputed figures (strike rate, economy) so the model has no reason to do arithmetic.

## Load test

```bash
cd backend
python scripts/load_test.py --url http://localhost:8000 --match demo --clients 50 --balls 20 --drop 10 --offline 6
```

It opens the clients, drops some of them part-way through, reconnects them with their last `seq`, and checks that every client received every ball exactly once and in order, and that fan-out latency stays under `--max-ms` (default 1000). With `--drive` it bowls balls itself as an admin on a match that is not running, which makes the run fast and repeatable.

Measured on one machine (server and 50 clients together, so treat it as a correctness check rather than a capacity figure): 50 of 50 clients complete with no gaps or duplicates, latency p50 4 ms, p95 7 ms, max 7 ms, with 10 clients dropped and reconnected.

Measured on the live deployment (Render free tier, a small share of one CPU), with 50 clients run from a cloud machine, repeated several times: every run delivered every ball to all 50 clients exactly once and in order, including the 10 clients that dropped and reconnected. The typical delivery took about 75 ms and the gap between the first and last client receiving a ball had a median of 5 to 7 ms. The tail is not steady: some runs stayed under the 1 s limit (worst delivery 861 ms and 970 ms) and others had stalls of 1 to 3.6 s for a few balls. The server's own log shows why: its stall watchdog reports `event loop was blocked for 337 ms (host held the CPU back for 290 ms)`, so the delay comes from the host throttling a free instance, not from the fan-out code. A larger instance is the expected fix; it was not measured.

<details>
<summary>Raw load-test output from the live deployment (10 runs) and the server's stall log</summary>

Command, run from the machine named in each heading: `python scripts/load_test.py --url https://krikbuuzz-live.onrender.com --match demo --clients 50 --balls 20 --drop N --offline 6`. Runs 1 to 3 added `--skip-latency` (a laptop's clock differs from the server's, so only the spread between clients was judged); runs 4 to 10 ran from a cloud machine without it, so the latency limit was judged too. Every run completed 50 of 50 clients with no gaps or duplicates.

**1. Home laptop over home internet, 10 clients dropping**

```text
match=demo start_seq=4832 clients=50 balls=20 dropping=10 offline=6.0s

clients complete in order, no gaps or duplicates: 50/50
clients that dropped and reconnected: 10
latency from server timestamp (ms): p50=105 p95=3163 max=5108
spread between first and last client per ball (ms): median=17 max=1945
FAIL: spread 1945 ms exceeds 1000.0 ms

RESULT: FAIL (1 problems)
```

**2. Home laptop, same test again**

```text
match=demo start_seq=4858 clients=50 balls=20 dropping=10 offline=6.0s

clients complete in order, no gaps or duplicates: 50/50
clients that dropped and reconnected: 10
latency from server timestamp (ms): p50=65 p95=852 max=2380
spread between first and last client per ball (ms): median=17 max=1527
FAIL: spread 1527 ms exceeds 1000.0 ms

RESULT: FAIL (1 problems)
```

**3. Home laptop, nobody dropping**

```text
match=demo start_seq=4939 clients=50 balls=20 dropping=0 offline=6.0s

clients complete in order, no gaps or duplicates: 50/50
clients that dropped and reconnected: 0
latency from server timestamp (ms): p50=44 p95=1374 max=3581
spread between first and last client per ball (ms): median=15 max=3547
FAIL: spread 3547 ms exceeds 1000.0 ms

RESULT: FAIL (1 problems)
```

**4. GitHub Codespaces (a cloud machine), 10 clients dropping**

```text
match=demo start_seq=6457 clients=50 balls=20 dropping=10 offline=6.0s

clients complete in order, no gaps or duplicates: 50/50
clients that dropped and reconnected: 10
latency from server timestamp (ms): p50=96 p95=158 max=1104
spread between first and last client per ball (ms): median=6 max=946
FAIL: slowest delivery 1104 ms exceeds 1000.0 ms

RESULT: FAIL (1 problems)
```

**5. Codespaces, nobody dropping**

```text
match=demo start_seq=6511 clients=50 balls=20 dropping=0 offline=6.0s

clients complete in order, no gaps or duplicates: 50/50
clients that dropped and reconnected: 0
latency from server timestamp (ms): p50=98 p95=396 max=1700
spread between first and last client per ball (ms): median=7 max=1304
FAIL: slowest delivery 1700 ms exceeds 1000.0 ms
FAIL: spread 1304 ms exceeds 1000.0 ms

RESULT: FAIL (2 problems)
```

**6. Codespaces, a later run after the ball-before-scoreboard change was pushed, 10 clients dropping**

```text
match=demo start_seq=10581 clients=50 balls=20 dropping=10 offline=6.0s

clients complete in order, no gaps or duplicates: 50/50
clients that dropped and reconnected: 10
latency from server timestamp (ms): p50=75 p95=1552 max=2342
spread between first and last client per ball (ms): median=6 max=789
FAIL: slowest delivery 2342 ms exceeds 1000.0 ms

RESULT: FAIL (1 problems)
```

**7. Codespaces, nobody dropping**

```text
match=demo start_seq=10604 clients=50 balls=20 dropping=0 offline=6.0s

clients complete in order, no gaps or duplicates: 50/50
clients that dropped and reconnected: 0
latency from server timestamp (ms): p50=75 p95=1443 max=3650
spread between first and last client per ball (ms): median=6 max=2207
FAIL: slowest delivery 3650 ms exceeds 1000.0 ms
FAIL: spread 2207 ms exceeds 1000.0 ms

RESULT: FAIL (2 problems)
```

**8. Codespaces, 10 clients dropping (a pass)**

```text
match=demo start_seq=10624 clients=50 balls=20 dropping=10 offline=6.0s

clients complete in order, no gaps or duplicates: 50/50
clients that dropped and reconnected: 10
latency from server timestamp (ms): p50=76 p95=276 max=970
spread between first and last client per ball (ms): median=5 max=695
RESULT: PASS
```

**9. Codespaces, nobody dropping, once the stall watchdog was in place**

```text
match=demo start_seq=10776 clients=50 balls=20 dropping=0 offline=6.0s

clients complete in order, no gaps or duplicates: 50/50
clients that dropped and reconnected: 0
latency from server timestamp (ms): p50=75 p95=1096 max=2844
spread between first and last client per ball (ms): median=6 max=1748
FAIL: slowest delivery 2844 ms exceeds 1000.0 ms
FAIL: spread 1748 ms exceeds 1000.0 ms

RESULT: FAIL (2 problems)
```

**10. Codespaces, 10 clients dropping (a pass)**

```text
match=demo start_seq=10796 clients=50 balls=20 dropping=10 offline=6.0s

clients complete in order, no gaps or duplicates: 50/50
clients that dropped and reconnected: 10
latency from server timestamp (ms): p50=74 p95=458 max=861
spread between first and last client per ball (ms): median=5 max=403
RESULT: PASS
```

**Server log line from the Render service during these runs**

```text
krikbuzz.lag: event loop was blocked for 337 ms (host held the CPU back for 290 ms)
```

</details>

## Running two instances

Set the same `DATABASE_URL`, `JWT_SECRET` and a shared `REDIS_URL` on each instance and start them on different ports. Fans can connect to either one.

- Whichever instance stores a ball publishes it locally and to Redis. The other instance ignores its own messages and hands everything else to its hub, which orders balls by `seq` and fills any gap from the database.
- Commentary and innings summaries are generated once, on the instance that stored the ball, then relayed.
- Redis is an accelerator, not the source of truth. Every `CATCH_UP_S` seconds (default 2) each hub checks the database for balls newer than the last one it delivered and publishes them. If Redis is down or a message is lost, fans still get every ball in order, a couple of seconds late. Publishing to Redis never blocks or fails a ball.
- Not shared between instances: the chat and "Ask the match" rate limiters and the short-lived leaderboard and chat caches. A fan who alternates between instances could send more than 5 chat messages per 10 s overall. Moving the limiter into Redis is the fix.

Checked with two real server processes: a ball on instance A reaches a fan on instance B well within a second, both instances bowling at once give the same ordered sequence on both, and an instance with no Redis catches up through the database. A load test of 25 fans on each instance (5 on each dropped and reconnected) gave 25 of 25 complete on both, with no gaps or duplicates.

## The match page

The page is built from the same live feed and one extra endpoint, `GET /api/matches/:id/scorecard`, which is recomputed from the stored balls (so it always agrees with the scoreboard) and cached per match until the next ball.

- **Scoreboard.** A large score with run rate, required rate and target, and a progress bar: runs scored towards the target when chasing, otherwise overs bowled. When a four, a six or a wicket is bowled a banner pops up (announced to screen readers) and the card flashes or shakes. Balls already on screen when you open the page are not celebrated, and after a reconnect only the newest of the balls caught up on is. Nothing animates for people who have asked their system for reduced motion.
- **Live tab.** "At the crease" (the two batters with an asterisk for who is on strike, the bowler's figures, the partnership) and the balls of the current over as coloured circles, then the ball-by-ball feed. "Catch me up" writes a short recap from the figures on screen and reads it aloud where the browser can.
- **Scorecard tab.** Full batting and bowling cards for either innings, extras, total, who is yet to bat and the fall of wickets. A batter's row opens to show every ball they faced.
- **Overs tab.** Runs per over as bars (a red bar has a wicket); pick one to see its balls and bowler, plus a progress line for each innings.
- **Quick questions** under "Ask the match": one tap asks the common questions.
- Tabs follow the keyboard pattern (arrow keys, Home and End), bars and rows are real buttons, and every view passes the automated accessibility check in light and dark on phone and desktop widths.

Not included on purpose: a "win probability" bar. Any such number would be our own estimate, and this app only shows figures that come straight from the recorded balls.

## Voice "Ask the match"

On browsers that have speech recognition (Chrome, Edge, Safari) the question box gets a microphone button. Press it, say the question, and it is asked as if typed; the heard text appears in the history so a mis-heard word is visible. "Read answers aloud" speaks each answer with the browser's own speech voice. It uses the browser's built-in speech features, so there is no extra key, service or server code, and the answer still comes from the same grounded `/ask` endpoint (or the fixed-pattern fallback). Firefox has no speech recognition, so there the microphone button and the read-aloud box are not shown and typing works as before. In Chrome the browser sends the recorded audio to its own speech service to turn it into text. The button is a keyboard-operable toggle (`aria-pressed`), listening is announced to screen readers, and a blocked microphone or silence gives a plain message.

## Wicket notifications

A logged-in fan can press "Alert me when a wicket falls". When a wicket is bowled, the browser gets a notification such as "WICKET! O. Malik is out, bowled by D. Iyer. Jaipur Jaguars 23/1." even if the tab is closed, and tapping it opens the match. The text is the same fixed, grounded line the commentary falls back to, so it cannot contain an invented figure.

It is standard Web Push (VAPID): the page registers `sw.js`, the browser creates a subscription at its own push service, and `POST /api/push/subscribe` stores it. It is **off until the server has a key pair**: run `python backend/scripts/gen_vapid.py` and put `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT` in the service environment (the Render dashboard). Do not commit them, and keep the same pair across deploys or every browser has to switch alerts on again. Without keys, `GET /api/push/key` says `enabled: false` and the button is not shown.

| Method | Path | Auth | Notes |
|---|---|---|---|
| GET | `/api/push/key` | none | `{enabled, publicKey}` |
| POST | `/api/push/subscribe` | Bearer | `{matchId, endpoint, keys:{p256dh,auth}}`; 5 browsers per account at most |
| POST | `/api/push/unsubscribe` | Bearer | `{endpoint}`; removes your own subscription |

Because the server calls an address the user supplies, only the push services of the major browsers are accepted (Google, Mozilla, Apple, Windows, https only); anything else is a 400. Sending happens in the background with at most 10 in flight, never delays the feed, and a subscription the push service reports as gone (404 or 410) is deleted. With two instances only the one that stored the ball sends, so a wicket produces one notification.

Limits to know: Chrome does not support push in an incognito window, iPhone and iPad need the site added to the Home Screen first (and it has no web app manifest yet), and a free Render service that is asleep cannot send, so alerts only arrive while the service is awake. Verified here with the real library against a local server (encrypted body, signed request) and by delivering a push into the service worker in Chrome; delivery through Google's, Mozilla's or Apple's real push service was not exercised from this sandbox.

## Browser security headers

Every HTTP response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, a restrictive `Permissions-Policy` and a content security policy that allows only this site's own scripts, styles and connections (`frame-ancestors 'none'`, so the page cannot be framed). HSTS is added on HTTPS requests. The API docs at `/docs` are left out of the content policy because they load their viewer from a CDN. The headers come from one small middleware (`app/security.py`); the page was checked in a real browser under the policy with no console errors.

## Accessibility

Checked in a real browser with axe-core (WCAG 2.0/2.1 A and AA plus best practices) at phone and desktop widths, in light and dark mode, logged out, after a failed login, logged in, after a prediction, after a failed "Ask the match" call and after sending a chat message: no violations. Also checked by keyboard alone: a skip link is the first Tab stop; login, predicting, asking and chatting all work with Tab, Shift+Tab and Enter; focus stays on the button after a prediction; focus outlines are visible; the ball feed and the chat log are focusable so they can be scrolled with the keyboard.

- Loading ("Loading the scoreboard"), empty ("Waiting for the first ball", "No messages yet") and error states (match not found, connection lost and catching up, login errors, blocked or rate-limited chat, "Ask the match" unavailable) all have text, and errors use `role="alert"` or `role="status"`.
- New balls and chat messages are announced through polite live regions. Prediction buckets are a labelled group of buttons with `aria-pressed`.
- Animation is switched off for people who ask for reduced motion.

## Feature status

| Feature | Status |
|---------|--------|
| M1 Auth and roles | Done |
| M2 Live feed and scoreboard (legal-ball overs, run rate) | Done |
| M3 WebSocket fan-out and reconnect replay | Done |
| M4 Predictions and leaderboard | Done |
| M5 Fan chat, rate limit, moderation | Done |
| M6 Per-ball commentary and Ask the match | Done (needs `LLM_API_KEY`; template fallback without it) |
| M7 Responsive UI and accessibility | Done (see "Accessibility" above) |
| G1 Two hubs with Redis pub/sub | Done (set `REDIS_URL`; verified with two instances in tests and a load test) |
| G2 Innings summary with 3 highlights | Done (model with grounding checks, template fallback) |
| Bonus: wicket push notifications | Done (needs `VAPID_*` keys; see "Wicket notifications" for limits) |
| Bonus: voice "Ask the match" | Done (browser speech features; see "Voice") |

## Design notes

- `seq` is per match, gapless and strictly increasing. It is assigned inside the same transaction that stores the ball, while the match row is locked `FOR UPDATE`, so concurrent writers cannot skip or duplicate a number.
- The simulator can run on several server instances at once. Before bowling, each tick checks (using the database clock) that the last ball is old enough, so two instances do not double the pace.
- Old games are pruned (`KEEP_GAMES`, default 5) so the demo match can loop forever without the table growing without bound. `seq` keeps increasing across games.
- Passwords are hashed with bcrypt. Tokens are HS256 JWTs, but the role is always re-read from the database (cached for 10 s), so a token cannot carry a stale or forged role.
- The scoreboard is always computed from the stored balls, never kept as a running counter, so it cannot drift from the feed. Overs count legal balls only and the run rate is `runs * 6 / legal_balls`.
- Commentary, "Ask the match" and moderation go through one client (`app/llm.py`) with a timeout, a concurrency cap and a circuit breaker. Each has a non-model fallback, so a model outage degrades them and breaks nothing else.
- Each server instance keeps its own in-memory hub, fed by the in-process bus. With `REDIS_URL` set, balls, leaderboard updates, chat, commentary and innings summaries are also published to Redis (channel `kb:m:<matchId>`), and every other instance delivers them to its own fans. See "Running two instances".

## AI usage log

### AI usage and contribution

AI tools were used throughout the development of KrikBuuzz Live for planning, coding assistance, debugging, problem-solving and improving implementation quality.

#### 1. AI-assisted development

The following AI tools were used during development:

- **Claude:** assistance with code generation, architecture discussions and debugging.
- **ChatGPT:** assistance with implementation approaches, problem-solving, code explanations and documentation.

AI-generated suggestions were reviewed and adapted to the project's requirements rather than blindly accepted.

#### 2. AI integration in the backend

- **Google Gemini API:** integrated into the backend to power AI-driven application features.
- The backend handles communication with the AI service and processes its responses for application use.
- AI responses are supported by application data and validation logic to reduce unsupported or inaccurate information.

#### 3. AI-powered features

- **Ball-by-ball commentary:** generates contextual cricket commentary from delivery data.
- **Ask the match:** answers match-related questions using stored match statistics and predefined data-retrieval tools.
- **AI chat moderation:** helps identify abusive and inappropriate messages.
- **AI innings summary:** generates three key highlights when an innings ends.
- **Ask the match without a model:** when no model is configured, or it errors, is over quota or is too slow, a fixed-pattern fallback answers the common questions (score, run rate, top scorers, wickets, bowling figures, an over, the latest balls) with a fixed sentence built from the same data tools. Nothing is generated, so it cannot invent a figure.
- **Voice "Ask the match":** the browser's own speech recognition turns a spoken question into text and its speech voice reads answers aloud. The answer still comes from the same grounded endpoint; no extra AI service is involved.
- **Wicket notifications:** the notification text is the fixed, data-built commentary line, not model output.

#### 4. Reliability and validation

- Data-grounding mechanisms to avoid fabricated match statistics.
- Timeouts and fallback mechanisms when AI services are unavailable.
- Concurrency limits and circuit breakers.
- Testing and validation of AI responses and failure scenarios.
- Every model answer is checked in code before it is shown: each number and name must come from the match data, otherwise the fan gets a refusal or the template line.
