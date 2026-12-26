import { useEffect, useState } from 'react';
import { currentSubscription, disablePush, enablePush, pushSupported, serverKey } from '../push.js';

/** A switch for wicket notifications. Not shown where the browser or the server cannot do them. */
export default function Notify({ matchId, session }) {
  const [publicKey, setPublicKey] = useState(null);
  const [on, setOn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const supported = pushSupported();

  useEffect(() => {
    if (!supported || !session) return undefined;
    let live = true;
    (async () => {
      try {
        const key = await serverKey();
        if (!live || !key) return;
        const sub = await currentSubscription();
        if (live) { setPublicKey(key); setOn(Boolean(sub) && Notification.permission === 'granted'); }
      } catch { /* not available: the switch stays hidden */ }
    })();
    return () => { live = false; };
  }, [supported, session]);

  if (!supported || !session || !publicKey) return null;

  async function toggle() {
    setBusy(true);
    setMessage('');
    try {
      if (on) {
        await disablePush({ token: session.token });
        setOn(false);
        setMessage('Wicket alerts are off.');
      } else {
        await enablePush({ token: session.token, matchId, publicKey });
        setOn(true);
        setMessage('You will get an alert when a wicket falls, even if this tab is closed.');
      }
    } catch (err) {
      setMessage(err.message || 'Could not change notifications.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="notify">
      <button type="button" onClick={toggle} disabled={busy} aria-pressed={on}>
        {on ? '🔔 Wicket alerts on' : '🔕 Alert me when a wicket falls'}
      </button>
      <p className="muted small" role="status">{message}</p>
    </div>
  );
}
