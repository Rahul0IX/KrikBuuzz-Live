import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mergeChat } from './chatMerge.js';

const m = (id) => ({ id, text: `m${id}`, user: { id: 1, name: 'A' } });
const ids = (list) => list.map((x) => x.id);

test('messages merge by id, oldest first, without duplicates', () => {
  assert.deepEqual(ids(mergeChat([m(1), m(3)], [m(2), m(3)])), [1, 2, 3]);
});

test('a history snapshot drops a message that was removed while we were away', () => {
  // We hold 1..4; the server now has 1, 2, 4 (3 was deleted).
  assert.deepEqual(ids(mergeChat([m(1), m(2), m(3), m(4)], [m(1), m(2), m(4)], true)), [1, 2, 4]);
});

test('a snapshot keeps older and newer messages outside its range', () => {
  assert.deepEqual(ids(mergeChat([m(1), m(5), m(9)], [m(4), m(5), m(6)], true)), [1, 4, 5, 6, 9]);
});

test('an empty snapshot means the chat is empty', () => {
  assert.deepEqual(mergeChat([m(1), m(2)], [], true), []);
});

test('an ordinary live message never removes anything', () => {
  assert.deepEqual(ids(mergeChat([m(1), m(2)], [m(5)])), [1, 2, 5]);
});
