# Architecture

Krikbuzz Live is one FastAPI service (REST and WebSocket) in front of PostgreSQL, with an optional Redis for running several instances. The React client is built to static files and served by the same service.

## Diagram

```mermaid
flowchart LR
  subgraph Fans
    B1[Browser]
    B2[Browser]
  end
  LB[nginx / platform load balancer]
  subgraph A1[API instance 1]
    R1[REST routes]
    H1[Hub: rooms, sequencer, client queues]
    S1[Simulator tick]
    L1[Commentary, summary, moderation, Ask]
  end
  subgraph A2[API instance 2]
    R2[REST routes]
    H2[Hub]
    S2[Simulator tick]
  end
  PG[(PostgreSQL: source of truth)]
  RD[(Redis pub/sub)]
  LLM[OpenAI-compatible LLM API]

  B1 & B2 --> LB
  LB -->|HTTP and WebSocket| A1 & A2
  R1 -->|ball, seq, prediction, chat in one transaction| PG
  S1 -->|ball in one transaction| PG
  R1 -->|after commit| H1
  H1 <-->|kb:m:matchId| RD
  RD <--> H2
  H1 -.->|catch-up poll for balls newer than last delivered| PG
  L1 -->|never on the ball path| LLM
```

A ball travels like this: written to Postgres in one transaction (which also scores the over if it just ended) → after commit, published on the in-process bus → the hub's per-room sequencer puts it in `seq` order and serialises it once → each connected fan's bounded queue → their socket. The same bus event is relayed through Redis, and the other instance's hub does the same for its own fans. Commentary, innings summaries and moderation run beside this path and never delay it.

## Data model

| Table | Purpose | Key |
|-------|---------|-----|
| `users` | email, bcrypt hash, role `fan` or `admin` | `id`, unique `email` |
| `matches` | one row per match: overs, current game, `last_seq`, simulator state | `id` |
| `balls` | one row per delivery, with `seq`, legal flag, runs, extras, wicket, `commentary` and where it came from | `(match_id, seq)` |
| `predictions` | one bucket per fan per over, `points` null until scored | unique `(user_id, match_id, game, innings, over)` |
| `scores` | running points per fan per match, updated by the statement that scores the over | `(match_id, user_id)` |
| `chat_messages` | accepted chat messages only (refused ones are never stored) | `id` |
| `innings_summaries` | three highlights per finished innings, and whether the model or a template wrote them | `(match_id, game, innings)` |

The scoreboard is never stored. It is computed from `balls`, so it cannot drift from the feed.

## Decisions and trade-offs

**`seq` is gapless and per match.** It is assigned inside the transaction that stores the ball, while the `matches` row is locked `FOR UPDATE`. Two writers (two instances, or the ticker and an admin `/simulate`) queue on that lock, so numbers are never skipped or reused. Cost: all writes for one match are serialised. That is the point, and at one ball every few seconds it is no limit.

**A reconnecting fan gets every missed ball.** The client remembers the last `seq` it saw and connects with `?since=<seq>`. The server subscribes the socket to the room first, then replays `seq > since` from the database, then drops any live ball whose `seq` was already sent. Subscribing before replaying is what closes the gap: a ball that lands during the replay is either in the replay or in the live queue, and the `seq` check removes the overlap. If `since` is ahead of the server (its database was reset) the socket closes with 4409 and the client starts clean. `GET /api/matches/:id/balls?since=` gives the same data over HTTP.

**Predictions lock when the over starts, enforced by the database.** A ball holds the match row `FOR UPDATE`; a prediction holds it `FOR SHARE`. So a prediction either commits before the over's first delivery exists or sees it and is refused (409). There is no window where a fan can predict after seeing a ball. A unique key gives one prediction per fan per over, and the over is scored in the same transaction as the ball that ends it, so points can never be applied twice or missed.

**The AI never blocks the feed, and cannot invent a statistic.**
- Commentary is generated after the ball is committed and broadcast. If the model is slow, down or wrong, the fan sees a template line instead. The model is skipped entirely if more than 100 lines are waiting.
- A model line is accepted only if every number in it appears in that delivery's facts and every capitalised word mid-sentence is a name from them. Otherwise the template line is used.
- "Ask the match" has no database access of its own. It can call seven fixed, read-only functions that return exact figures. An answer is accepted only if it followed a tool call and every number and name in it appears in the tool results (a number typed in the question is not evidence; spelled-out numbers and milestone words such as "century" are checked too). One rewrite is allowed, then a refusal. The worst case is "I can't answer that from this match's data", never an unchecked answer.
- Known gap: the checks prove an answer adds no number or name the data lacks, not that every sentence is true.
- Chat moderation runs a blocklist first, then the model. If the model is unavailable it fails open to the blocklist alone, so chat stays up.

**Postgres is the source of truth; Redis only speeds things up.** Every instance also polls the database every `CATCH_UP_S` seconds for balls newer than the last one it delivered. If Redis is down or a message is lost, fans still receive every ball in order, up to two seconds late. Publishing to Redis has a one-second timeout and never raises into the ball path. Trade-off: every instance does a small query every two seconds per active room.

**Slow clients cannot hurt fast ones.** Each socket has a bounded queue (512). Chat and commentary are skipped once a queue is half full; a socket whose queue fills anyway is closed with 1013 and reconnects with its `seq`, which repairs it. Trade-off: a very slow fan reconnects instead of buffering without limit.

**One ball is serialised once per room**, not once per fan, and the ordering logic is per room, so adding fans adds socket writes but no extra encoding or queries per fan.

**Not shared between instances:** the rate limiters (chat 5 per 10 s, Ask 6 per minute) and the short caches (leaderboard 2 s, recent chat). A fan who alternates between instances could exceed the limits. Moving the limiter into Redis is the fix and is not done.

## What breaks first at 100,000 fans

This is reasoning from the code, not a measurement. The only load test run is 50 clients on one machine (and 25 per instance on two instances), all passing with a median latency of a few milliseconds. In the order I expect trouble:

1. **A connect or reconnect storm hits Postgres.** Every new socket runs a scoreboard query and a replay query. After a deploy, a Redis blip or a bad mobile network, 100,000 fans reconnect together against a pool of 20 connections per instance. Fixes: compute the scoreboard once per `seq` per room and hand every joiner the cached copy; cache the replay of the latest balls in memory; cap how many joins an instance admits per second and let the rest retry; raise the client's reconnect backoff ceiling (10 s now) and keep the jitter it already has.
2. **Predictions at the start of an over contend with the ball insert.** Thousands of fans predicting at once each take `FOR SHARE` on the match row, and the next ball's `FOR UPDATE` has to wait for all of them. Under load that delays the ball itself. Fixes: lock predictions a few seconds before the over starts instead of at the first ball, or record them without touching the match row and check the lock by comparing against the over number at insert time.
3. **Chat fan-out.** The rate limit allows each fan 5 messages per 10 s, so in theory the room can produce tens of thousands of messages a second, each copied to every socket. Chat is skippable under pressure, but the writes and the copies still cost. Fixes: a per-room message budget with sampling (a "slow mode"), batching chat into one frame every few hundred milliseconds, and splitting chat across rooms.
4. **One Python process per ~tens of thousands of sockets.** Socket writes, file descriptors and memory per connection cap each instance. The design already scales sideways: add instances behind the load balancer and they share Redis and Postgres. Raise the file-descriptor limit and size the load balancer's connection limits and timeouts.
5. **Redis and the catch-up poll.** Every instance subscribes to every match through one pattern and polls every active match. That is fine for a few matches and wasteful for hundreds. Fix: subscribe only to the matches an instance has fans in.
6. **Model cost and rate limits.** Commentary is one call per ball regardless of fans, so it does not scale with them. "Ask the match" does: at 6 questions a minute per fan, a small share of 100,000 fans exceeds any provider limit. The concurrency cap (4) and the 15 s deadline mean the overflow falls back to the fixed-pattern answers (no model call) or a 503, not a hang. Fixes: cache answers by question and match state, and cap Ask per match, not only per fan.
7. **Reads that do not break:** the leaderboard is cached for two seconds and shared by concurrent requests, so 100,000 refreshes become a handful of queries.

## What is not built

Wicket push notifications and voice questions (bonus items) are built; the offline-capable PWA is not. Push sends from the instance that stored the ball, in-process with a bounded number in flight; at 100,000 subscribers it would move to a queue with workers. There is no shared rate limiter, no per-match Redis channels, and no dedicated read replica.
