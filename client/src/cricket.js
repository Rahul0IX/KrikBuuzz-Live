// Small pure helpers for the match page. Everything here only rearranges figures the server sent.

/** What to celebrate for a ball, or null. The text is shown on screen and announced to screen readers. */
export function celebrationFor(ball) {
  if (!ball) return null;
  if (ball.wicket) return { kind: 'wicket', text: `WICKET! ${ball.dismissed} is out` };
  if (ball.runsBat === 6) return { kind: 'six', text: `SIX! ${ball.batter}` };
  if (ball.runsBat === 4) return { kind: 'four', text: `FOUR! ${ball.batter}` };
  return null;
}

/** The innings being played now (the last one), or null before the first ball. */
export function currentInnings(card) {
  return card && card.innings.length ? card.innings[card.innings.length - 1] : null;
}

/** Overs are counted from 0 on the wire and from 1 for people. */
export const overName = (over) => `Over ${over + 1}`;

/** Cumulative runs after each over of an innings, for the progress lines. */
export function cumulativeRuns(inn) {
  let total = 0;
  return inn.overByOver.map((o) => { total += o.runs; return { over: o.over + 1, runs: total, wickets: o.wickets }; });
}

/** Bar heights (0 to 1) for the runs in each over of an innings. */
export function overBars(inn) {
  const peak = Math.max(1, ...inn.overByOver.map((o) => o.runs));
  return inn.overByOver.map((o) => ({ ...o, height: o.runs / peak }));
}

/** Points for a line chart of both innings: x = over (1..N), y = runs, scaled into a width x height box. */
export function wormLines(card, oversPerInnings, width = 300, height = 120) {
  const maxRuns = Math.max(1, ...card.innings.map((i) => i.runs));
  const x = (over) => (over / Math.max(1, oversPerInnings)) * width;
  const y = (runs) => height - (runs / maxRuns) * height;
  return card.innings.map((inn) => {
    const pts = [{ x: x(0), y: y(0) }, ...cumulativeRuns(inn).map((c) => ({ x: x(c.over), y: y(c.runs), wicket: c.wickets > 0 }))];
    return { innings: inn.innings, team: inn.team, points: pts, path: pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ') };
  });
}

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** A short recap in plain sentences, built only from the scoreboard and scorecard figures. */
export function catchUpText(board, card, recent = []) {
  const inn = currentInnings(card);
  if (!board || !inn || inn.legalBalls === 0) return 'The match has not started yet.';
  const parts = [`${inn.team} are ${inn.runs} for ${inn.wickets} after ${inn.overs} overs, run rate ${inn.runRate.toFixed(2)}.`];
  if (board.result) {
    parts.push(`${board.result}.`);
  } else if (board.runsNeeded != null) {
    parts.push(`They need ${plural(board.runsNeeded, 'run')} from ${plural(board.ballsRemaining, 'ball')} to win.`);
  } else if (board.target != null) {
    parts.push(`The target is ${board.target}.`);
  }
  const at = inn.batting.filter((b) => b.atCrease);
  if (at.length) parts.push(`${at.map((b) => `${b.name} is on ${b.runs} off ${b.balls}`).join(', ')}.`);
  const lastWicket = inn.fallOfWickets[inn.fallOfWickets.length - 1];
  if (lastWicket) parts.push(`The last wicket was ${lastWicket.name}, out at ${lastWicket.score} for ${lastWicket.wicket}.`);
  const lines = recent.filter((b) => b.commentary).slice(-2).map((b) => b.commentary);
  if (lines.length) parts.push(`Just now: ${lines.join(' ')}`);
  return parts.join(' ');
}

/** A short spoken/readable label for an over bar. */
export function overLabel(o) {
  return `Over ${o.over + 1}: ${plural(o.runs, 'run')}${o.wickets ? `, ${plural(o.wickets, 'wicket')}` : ''}`;
}
