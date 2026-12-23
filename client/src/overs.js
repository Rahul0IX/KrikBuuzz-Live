/**
 * The next over a fan can still predict, given the balls seen so far.
 *
 * The server locks an over when its first delivery is stored, so the earliest open over is always
 * the one after the newest ball's over: if that ball finished its over, the next one has not
 * started; if it is mid-over (a wide after the sixth legal ball counts), the current one is locked.
 */
export function nextOpenOver(balls, oversPerInnings) {
  const last = balls[balls.length - 1];
  if (!last || last.gameEnd) return { innings: 1, over: 0 };   // nothing bowled, or a new game
  if (last.inningsEnd) return { innings: 2, over: 0 };
  const over = last.over + 1;
  if (over < oversPerInnings) return { innings: last.innings, over };
  // The innings is in its last over: the first innings leads on to the second; the chase has no more.
  return last.innings === 1 ? { innings: 2, over: 0 } : null;
}

export const BUCKETS = ['0-5', '6-10', '11+'];
