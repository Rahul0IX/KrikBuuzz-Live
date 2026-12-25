import { useEffect, useRef, useState } from 'react';
import { api } from '../api.js';

export default function Chat({ matchId, session, chat, addChat, removeChat }) {
  const [text, setText] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const logRef = useRef(null);
  const stickToBottom = useRef(true);

  // Keep the newest message in view, unless the fan has scrolled up to read.
  useEffect(() => {
    const el = logRef.current;
    if (el && stickToBottom.current) el.scrollTop = el.scrollHeight;
  }, [chat]);

  function onScroll() {
    const el = logRef.current;
    stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
  }

  const isAdmin = session?.user?.role === 'admin';
  const [notice, setNotice] = useState('');

  async function moderate(action, m) {
    setError('');
    setNotice('');
    try {
      if (action === 'delete') {
        await api(`/matches/${matchId}/chat/${m.id}`, { token: session.token, method: 'DELETE' });
        removeChat(m.id);
        setNotice('Message removed.');
      } else {
        await api(`/matches/${matchId}/chat/mute`, {
          token: session.token, method: 'POST', body: { userId: m.user.id, minutes: 10 },
        });
        setNotice(`${m.user.name} is muted for 10 minutes.`);
      }
    } catch (err) {
      setError(err.message);
    }
  }

  async function send(e) {
    e.preventDefault();
    const value = text.trim();
    if (!value || busy) return;
    setBusy(true);
    setError('');
    try {
      const { message } = await api(`/matches/${matchId}/chat`, { token: session.token, method: 'POST', body: { text: value } });
      addChat(message);
      stickToBottom.current = true;
      setText('');
    } catch (err) {
      setError(err.status === 422 ? 'That message was blocked. Keep it friendly and link-free.'
        : err.status === 403 ? 'You are muted in the chat for now. You can still read it.' : err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="chat-title" className="card">
      <div className="card-head"><h2 id="chat-title">Fan chat</h2></div>
      <div className="chat" ref={logRef} onScroll={onScroll} role="log" aria-live="polite"
           aria-label="Chat messages" tabIndex={0}>
        <ul role="list">
          {chat.length === 0 && <li className="muted">No messages yet. Say something about the match.</li>}
          {chat.map((m) => (
            <li key={m.id}>
              <strong>{m.user.name}</strong> <span>{m.text}</span>
              {isAdmin && m.user.id !== session.user.id && (
                <span className="mod">
                  <button type="button" className="link" onClick={() => moderate('delete', m)}
                          aria-label={`Delete message from ${m.user.name}`}>Delete</button>
                  <button type="button" className="link" onClick={() => moderate('mute', m)}
                          aria-label={`Mute ${m.user.name} for 10 minutes`}>Mute</button>
                </span>
              )}
            </li>
          ))}
        </ul>
      </div>
      {session ? (
        <form onSubmit={send} className="chat-form">
          <label className="sr-only" htmlFor="chat-input">Message</label>
          <input id="chat-input" value={text} maxLength={280} autoComplete="off"
                 placeholder="Say something" onChange={(e) => { setText(e.target.value); setError(''); }} />
          <button type="submit" disabled={busy || !text.trim()}>Send</button>
        </form>
      ) : (
        <p className="muted">Log in to join the chat.</p>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="muted small" role="status">{notice}</p>}
    </section>
  );
}
