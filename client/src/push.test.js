import assert from 'node:assert/strict';
import { test } from 'node:test';
import { keyToBytes, pushSupported, subscriptionBody } from './push.js';

test('the server key is turned into the bytes the browser wants', () => {
  // 65-byte uncompressed P-256 point, url-safe base64 without padding (87 characters).
  const key = 'BA2QUE6tUviA6VAfNtjUeUxcatk5c8QcqQShk1an9KzCE5475cY5ZqlqCAZVc2uMgrJEKOMV_2mUe1fXvyFXJWk';
  const bytes = keyToBytes(key);
  assert.equal(bytes.length, 65);
  assert.equal(bytes[0], 4);                       // the "uncompressed point" marker
});

test('support needs a service worker, push and notifications', () => {
  assert.equal(pushSupported({ navigator: {} }), false);
  assert.equal(pushSupported({ navigator: { serviceWorker: {} }, PushManager: {}, Notification: {} }), true);
  assert.equal(pushSupported({ navigator: { serviceWorker: {} }, Notification: {} }), false);
});

test('the subscription is sent to the server in the shape it expects', () => {
  const sub = { toJSON: () => ({ endpoint: 'https://fcm.googleapis.com/x', keys: { p256dh: 'P', auth: 'A', extra: 'no' } }) };
  assert.deepEqual(subscriptionBody('demo', sub), {
    matchId: 'demo', endpoint: 'https://fcm.googleapis.com/x', keys: { p256dh: 'P', auth: 'A' } });
});
