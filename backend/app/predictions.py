"""Over-by-over run predictions.

A fan predicts how many runs an over will produce, as a bucket: "0-5", "6-10" or "11+".
  - One prediction per fan per over: a second attempt for the same over is refused (409).
  - It locks when the over starts, meaning the first delivery of that over (a wide counts) has
    been stored, or an earlier over or innings of the game has already moved on.
  - It is scored when the over ends: 10 points for the exact bucket, 3 for the adjacent one, else 0.

The lock check and the ball insert exclude each other through the matches row: a ball is stored
while holding it FOR UPDATE, and a prediction is stored while holding it FOR SHARE. So a
prediction either commits before the over's first ball, or sees that ball and is refused.
Nobody can slip a prediction in after the ball is bowled."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StrictInt, StrictStr

from .auth import current_user
from .db import fetch_all, transaction

BUCKETS = ("0-5", "6-10", "11+")
POINTS_EXACT = 10
POINTS_ADJACENT = 3

router = APIRouter(prefix="/api/matches", tags=["predictions"])


def bucket_for(runs: int) -> str:
    if runs <= 5:
        return "0-5"
    return "6-10" if runs <= 10 else "11+"


def points_for(predicted: str, actual_runs: int) -> int:
    """10 for the exact bucket, 3 for a neighbouring bucket, 0 otherwise."""
    distance = abs(BUCKETS.index(predicted) - BUCKETS.index(bucket_for(actual_runs)))
    return POINTS_EXACT if distance == 0 else POINTS_ADJACENT if distance == 1 else 0


async def score_over(conn, match_id: str, game: int, innings: int, over: int) -> dict:
    """Score every unscored prediction for one finished over and add the points to the running
    totals. Runs inside the ball's transaction, so a ball, the points it settles and the totals all
    commit together. Returns the over's runs, bucket and how many predictions were scored."""
    cur = await conn.execute(
        "SELECT COALESCE(SUM(runs), 0)::int AS runs FROM balls "
        "WHERE match_id = %s AND game = %s AND innings = %s AND over = %s",
        (match_id, game, innings, over),
    )
    runs = (await cur.fetchone())["runs"]
    # One statement: score the predictions and fold the points into `scores`. A fan has at most one
    # prediction per over, so each fan appears once in `scored` and the upsert never repeats a row.
    cur = await conn.execute(
        """WITH scored AS (
               UPDATE predictions
                  SET points = CASE bucket WHEN '0-5' THEN %s WHEN '6-10' THEN %s ELSE %s END,
                      scored_at = now()
                WHERE match_id = %s AND game = %s AND innings = %s AND over = %s AND points IS NULL
            RETURNING user_id, points)
           INSERT INTO scores (match_id, user_id, points, exact, scored)
           SELECT %s, user_id, points, (points = %s)::int, 1 FROM scored
           ON CONFLICT (match_id, user_id) DO UPDATE
              SET points = scores.points + EXCLUDED.points,
                  exact  = scores.exact + EXCLUDED.exact,
                  scored = scores.scored + 1""",
        (*(points_for(b, runs) for b in BUCKETS), match_id, game, innings, over,
         match_id, POINTS_EXACT),
    )
    return {"game": game, "innings": innings, "over": over, "runs": runs,
            "bucket": bucket_for(runs), "scored": cur.rowcount}


def over_just_ended(ball: dict) -> bool:
    """True when this delivery completes its over: the sixth legal ball, or the innings ending."""
    return ball["innings_end"] or (ball["legal"] and ball["ball"] == 6)


class PredictionIn(BaseModel):
    innings: StrictInt
    over: StrictInt
    bucket: StrictStr


def prediction_json(row: dict) -> dict:
    return {
        "innings": row["innings"],
        "over": row["over"],
        "bucket": row["bucket"],
        "points": row["points"],
        "game": row["game"],
    }


@router.post("/{match_id}/predictions")
async def predict(match_id: str, body: PredictionIn, user: dict = Depends(current_user)):
    if body.innings not in (1, 2):
        raise HTTPException(400, "innings must be 1 or 2")
    if body.bucket not in BUCKETS:
        raise HTTPException(400, "bucket must be one of 0-5, 6-10, 11+")

    async with transaction() as conn:
        cur = await conn.execute(
            "SELECT overs, current_game FROM matches WHERE id = %s FOR SHARE", (match_id,))
        match = await cur.fetchone()
        if match is None:
            raise HTTPException(404, "Match not found")
        if not 0 <= body.over < match["overs"]:
            raise HTTPException(400, f"over must be from 0 to {match['overs'] - 1}")
        game = match["current_game"]

        cur = await conn.execute(
            """SELECT 1 FROM balls
                WHERE match_id = %s AND game = %s
                  AND (innings > %s OR (innings = %s AND (over >= %s OR innings_end)))
                LIMIT 1""",
            (match_id, game, body.innings, body.innings, body.over),
        )
        if await cur.fetchone():
            raise HTTPException(409, "Predictions for this over are locked")

        cur = await conn.execute(
            """INSERT INTO predictions (user_id, match_id, game, innings, over, bucket, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, clock_timestamp())
               ON CONFLICT (user_id, match_id, game, innings, over) DO NOTHING
               RETURNING game, innings, over, bucket, points""",
            (user["id"], match_id, game, body.innings, body.over, body.bucket),
        )
        row = await cur.fetchone()
        if row is None:
            raise HTTPException(409, "You have already predicted this over")
    return {"prediction": prediction_json(row)}


@router.get("/{match_id}/predictions")
async def my_predictions(match_id: str, user: dict = Depends(current_user)):
    """The signed-in fan's predictions for the match's current game, plus their total points."""
    rows = await fetch_all(
        """SELECT p.game, p.innings, p.over, p.bucket, p.points
             FROM predictions p JOIN matches m ON m.id = p.match_id
            WHERE p.match_id = %s AND p.user_id = %s AND p.game = m.current_game
            ORDER BY p.innings, p.over""",
        (match_id, user["id"]),
    )
    total = await fetch_all(
        "SELECT COALESCE(SUM(points), 0)::int AS total FROM predictions WHERE match_id = %s AND user_id = %s",
        (match_id, user["id"]),
    )
    return {"predictions": [prediction_json(r) for r in rows], "totalPoints": total[0]["total"]}
