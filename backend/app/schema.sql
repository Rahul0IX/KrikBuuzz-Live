-- Idempotent schema, applied on every start (see app/db.py)

CREATE TABLE IF NOT EXISTS users (
  id            SERIAL PRIMARY KEY,
  email         TEXT NOT NULL UNIQUE,
  name          TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL DEFAULT 'fan' CHECK (role IN ('fan', 'admin')),
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS matches (
  id           TEXT PRIMARY KEY,
  title        TEXT NOT NULL,
  team_a       TEXT NOT NULL,
  team_b       TEXT NOT NULL,
  overs        INTEGER NOT NULL CHECK (overs BETWEEN 1 AND 50),
  auto_sim     BOOLEAN NOT NULL DEFAULT FALSE,
  status       TEXT NOT NULL DEFAULT 'live',
  current_game INTEGER NOT NULL DEFAULT 1,
  last_seq     INTEGER NOT NULL DEFAULT 0,
  last_ball_at TIMESTAMPTZ,
  sim_state    JSONB NOT NULL,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per delivery. seq is per match, gapless, strictly increasing.
CREATE TABLE IF NOT EXISTS balls (
  match_id    TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  seq         INTEGER NOT NULL,
  game        INTEGER NOT NULL,
  innings     INTEGER NOT NULL CHECK (innings IN (1, 2)),
  over        INTEGER NOT NULL,          -- 0-based, cricket notation: ball 3.2 is in over 3
  ball        INTEGER NOT NULL,          -- legal balls completed in the over after this delivery
  legal       BOOLEAN NOT NULL,          -- false for wides and no-balls
  batter      TEXT NOT NULL,
  bowler      TEXT NOT NULL,
  runs_bat    INTEGER NOT NULL DEFAULT 0,
  extras      INTEGER NOT NULL DEFAULT 0,
  extra_type  TEXT CHECK (extra_type IN ('wide', 'noball', 'bye', 'legbye')),
  runs        INTEGER NOT NULL,          -- runs_bat + extras
  wicket      BOOLEAN NOT NULL DEFAULT FALSE,
  wicket_kind TEXT,
  dismissed   TEXT,
  innings_end BOOLEAN NOT NULL DEFAULT FALSE,
  game_end    BOOLEAN NOT NULL DEFAULT FALSE,
  commentary  TEXT,                      -- one line per ball, filled in asynchronously
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (match_id, seq)
);
CREATE INDEX IF NOT EXISTS balls_game_idx ON balls (match_id, game, innings, over);

CREATE TABLE IF NOT EXISTS predictions (
  id         SERIAL PRIMARY KEY,
  user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  match_id   TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  game       INTEGER NOT NULL,
  innings    INTEGER NOT NULL,
  over       INTEGER NOT NULL,
  bucket     TEXT NOT NULL CHECK (bucket IN ('0-5', '6-10', '11+')),
  points     INTEGER,                    -- NULL until the over is scored
  scored_at  TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (user_id, match_id, game, innings, over)
);
CREATE INDEX IF NOT EXISTS predictions_over_idx ON predictions (match_id, game, innings, over);

CREATE TABLE IF NOT EXISTS chat_messages (
  id         SERIAL PRIMARY KEY,
  match_id   TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  text       TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chat_match_idx ON chat_messages (match_id, id);

-- Running totals per fan, maintained in the same transaction that scores an over, so reading the
-- leaderboard is an index scan of the top N instead of an aggregate over every prediction.
CREATE TABLE IF NOT EXISTS scores (
  match_id TEXT    NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  points   INTEGER NOT NULL DEFAULT 0,
  exact    INTEGER NOT NULL DEFAULT 0,     -- overs predicted exactly right
  scored   INTEGER NOT NULL DEFAULT 0,     -- overs scored
  PRIMARY KEY (match_id, user_id)
);
CREATE INDEX IF NOT EXISTS scores_rank_idx ON scores (match_id, points DESC, exact DESC, user_id);

-- Where a ball's commentary line came from: 'llm' (a language model wrote it) or 'template'.
ALTER TABLE balls ADD COLUMN IF NOT EXISTS commentary_source TEXT;

-- Three highlights written when an innings ends (by the model, or from a template if it is unavailable).
CREATE TABLE IF NOT EXISTS innings_summaries (
  match_id   TEXT    NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  game       INTEGER NOT NULL,
  innings    INTEGER NOT NULL CHECK (innings IN (1, 2)),
  team       TEXT    NOT NULL,
  runs       INTEGER NOT NULL,
  wickets    INTEGER NOT NULL,
  overs      TEXT    NOT NULL,
  highlights JSONB   NOT NULL,
  source     TEXT    NOT NULL,          -- 'llm', 'mixed' (some lines replaced) or 'template'
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (match_id, game, innings)
);

-- Chat moderation by an admin: a muted fan can read but not post until this time.
ALTER TABLE users ADD COLUMN IF NOT EXISTS chat_muted_until TIMESTAMPTZ;

-- Browsers that asked for a notification when a wicket falls in a match (Web Push).
CREATE TABLE IF NOT EXISTS push_subscriptions (
  endpoint   TEXT PRIMARY KEY,
  user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  match_id   TEXT    NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  p256dh     TEXT    NOT NULL,
  auth       TEXT    NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS push_subscriptions_match_idx ON push_subscriptions (match_id);
CREATE INDEX IF NOT EXISTS push_subscriptions_user_idx ON push_subscriptions (user_id);
