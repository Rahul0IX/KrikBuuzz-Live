import assert from 'node:assert/strict';
import { test } from 'node:test';
import { nextOpenOver } from './overs.js';

const ball = (o) => ({ innings: 1, over: 0, ball: 1, legal: true, inningsEnd: false, gameEnd: false, ...o });

test('before any ball, over 0 of the first innings is open', () => {
  assert.deepEqual(nextOpenOver([], 5), { innings: 1, over: 0 });
});

test('mid-over, the current over is locked so the next one is open', () => {
  assert.deepEqual(nextOpenOver([ball({ over: 2, ball: 3 })], 5), { innings: 1, over: 3 });
});

test('a wide that opens a new over locks that over', () => {
  assert.deepEqual(nextOpenOver([ball({ over: 3, ball: 0, legal: false })], 5), { innings: 1, over: 4 });
});

test('right after an over ends the next one has not started', () => {
  assert.deepEqual(nextOpenOver([ball({ over: 2, ball: 6 })], 5), { innings: 1, over: 3 });
});

test('in the last over of the first innings the second innings opens up', () => {
  assert.deepEqual(nextOpenOver([ball({ over: 4, ball: 2 })], 5), { innings: 2, over: 0 });
});

test('after the first innings ends, the second innings starts at over 0', () => {
  assert.deepEqual(nextOpenOver([ball({ over: 4, ball: 6, inningsEnd: true })], 5), { innings: 2, over: 0 });
});

test('in the last over of the chase there is nothing left to predict', () => {
  assert.equal(nextOpenOver([ball({ innings: 2, over: 4, ball: 2 })], 5), null);
});

test('after the game ends a new game starts at over 0', () => {
  assert.deepEqual(
    nextOpenOver([ball({ innings: 2, over: 4, ball: 6, inningsEnd: true, gameEnd: true })], 5),
    { innings: 1, over: 0 });
});
