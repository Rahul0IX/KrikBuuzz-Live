import assert from 'node:assert/strict';
import { test } from 'node:test';
import { catchUpText, celebrationFor, cumulativeRuns, overBars, overLabel, wormLines } from './cricket.js';

const inn = (over = [], extra = {}) => ({
  innings: 1, team: 'Jaipur Jaguars', runs: 23, wickets: 1, overs: '2.3', legalBalls: 15, runRate: 9.2,
  batting: [{ name: 'S. Kulkarni', runs: 14, balls: 9, atCrease: true }, { name: 'A. Nair', runs: 4, balls: 5, atCrease: true }],
  fallOfWickets: [{ name: 'R. Verma', score: 5, wicket: 1 }], overByOver: over, ...extra,
});
const overs = [{ over: 0, runs: 5, wickets: 1 }, { over: 1, runs: 12, wickets: 0 }, { over: 2, runs: 6, wickets: 0 }];

test('only fours, sixes and wickets are celebrated', () => {
  assert.deepEqual(celebrationFor({ wicket: true, dismissed: 'R. Verma' }), { kind: 'wicket', text: 'WICKET! R. Verma is out' });
  assert.equal(celebrationFor({ runsBat: 6, batter: 'A. Nair' }).kind, 'six');
  assert.equal(celebrationFor({ runsBat: 4, batter: 'A. Nair' }).kind, 'four');
  assert.equal(celebrationFor({ runsBat: 1 }), null);
  assert.equal(celebrationFor({ runsBat: 0, extraType: 'wide' }), null);
  assert.equal(celebrationFor(undefined), null);
});

test('overs accumulate and bars scale to the biggest over', () => {
  assert.deepEqual(cumulativeRuns(inn(overs)).map((c) => c.runs), [5, 17, 23]);
  assert.deepEqual(overBars(inn(overs)).map((b) => b.height), [5 / 12, 1, 0.5]);
  assert.deepEqual(overBars(inn([])), []);
});

test('over labels are counted from one and mention wickets only when there are some', () => {
  assert.equal(overLabel(overs[0]), 'Over 1: 5 runs, 1 wicket');
  assert.equal(overLabel(overs[1]), 'Over 2: 12 runs');
});

test('the progress lines start at zero and stay inside the box', () => {
  const lines = wormLines({ innings: [inn(overs), inn([], { innings: 2, runs: 0, overByOver: [] })] }, 20, 200, 100);
  assert.deepEqual(lines[0].points[0], { x: 0, y: 100 });
  const last = lines[0].points.at(-1);
  assert.equal(last.x, 30);
  assert.equal(last.y, 0);
  assert.ok(lines.every((l) => l.points.every((p) => p.x >= 0 && p.x <= 200 && p.y >= 0 && p.y <= 100)));
});

test('the recap uses only the figures it is given', () => {
  const text = catchUpText({ runsNeeded: null, target: null }, { innings: [inn(overs)] },
    [{ commentary: 'Four! Lovely.' }, { commentary: null }, { commentary: 'Dot ball.' }]);
  assert.match(text, /Jaipur Jaguars are 23 for 1 after 2.3 overs, run rate 9.20\./);
  assert.match(text, /S\. Kulkarni is on 14 off 9, A\. Nair is on 4 off 5\./);
  assert.match(text, /The last wicket was R\. Verma, out at 5 for 1\./);
  assert.match(text, /Just now: Four! Lovely\. Dot ball\./);
  assert.match(catchUpText({ runsNeeded: 31, ballsRemaining: 24 }, { innings: [inn(overs)] }), /need 31 runs from 24 balls/);
  assert.match(catchUpText({ runsNeeded: 1, ballsRemaining: 1 }, { innings: [inn(overs)] }), /need 1 run from 1 ball/);
  assert.match(catchUpText({ result: 'Pune Panthers won by 4 wickets' }, { innings: [inn(overs)] }), /won by 4 wickets\./);
  assert.equal(catchUpText(null, null), 'The match has not started yet.');
});
