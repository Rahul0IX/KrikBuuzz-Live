// Wicket notifications: ask the browser for a push subscription and give it to the server.
import { api } from './api.js';

export function pushSupported(win = globalThis.window) {
  return Boolean(win && 'serviceWorker' in win.navigator && 'PushManager' in win && 'Notification' in win);
}

/** The server key is URL-safe base64; the browser wants raw bytes. */
export function keyToBytes(key) {
  const padded = key + '='.repeat((4 - (key.length % 4)) % 4);
  const raw = atob(padded.replaceAll('-', '+').replaceAll('_', '/'));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

export function subscriptionBody(matchId, subscription) {
  const json = subscription.toJSON();
  return { matchId, endpoint: json.endpoint, keys: { p256dh: json.keys.p256dh, auth: json.keys.auth } };
}

const registration = () => navigator.serviceWorker.register('/sw.js').then(() => navigator.serviceWorker.ready);

/** Whether the server has notifications set up (it needs its own keys). */
export async function serverKey() {
  const { enabled, publicKey } = await api('/push/key');
  return enabled ? publicKey : null;
}

/** Is this browser already subscribed? */
export async function currentSubscription() {
  if (!pushSupported()) return null;
  const reg = await navigator.serviceWorker.getRegistration('/sw.js');
  return reg ? reg.pushManager.getSubscription() : null;
}

export async function enablePush({ token, matchId, publicKey }) {
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') {
    const err = new Error('Notifications are blocked for this site. Allow them in the browser settings to get wicket alerts.');
    err.code = 'denied';
    throw err;
  }
  const reg = await registration();
  const existing = await reg.pushManager.getSubscription();
  const subscription = existing || await reg.pushManager.subscribe({
    userVisibleOnly: true, applicationServerKey: keyToBytes(publicKey),
  });
  await api('/push/subscribe', { token, method: 'POST', body: subscriptionBody(matchId, subscription) });
}

export async function disablePush({ token }) {
  const subscription = await currentSubscription();
  if (!subscription) return;
  await api('/push/unsubscribe', { token, method: 'POST', body: { endpoint: subscription.endpoint } });
  await subscription.unsubscribe();
}
