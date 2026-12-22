import { useCallback, useEffect, useRef, useState } from 'react';
import { api, loadToken, saveToken } from './api.js';

const MATCH_ID = 'demo';
const POLL_MS = 1500;
const KEEP = 40;

function describe(b) {
  if (b.wicket) return `Wicket, ${b.wicketKind}: ${b.dismissed} out`;
  if (b.extraType === 'wide') return 'Wide';
  if (b.extraType === 'noball') return b.runsBat ? `No ball, ${b.runsBat} off the bat` : 'No ball';
  if (b.extraType === 'bye') return `${b.extras} bye${b.extras > 1 ? 's' : ''}`;
  if (b.extraType === 'legbye') return `${b.extras} leg bye${b.extras > 1 ? 's' : ''}`;
  if (b.runs === 0) return 'Dot ball';
  if (b.runs === 4) return 'Four';
  if (b.runs === 6) return 'Six';
  return `${b.runs} run${b.runs > 1 ? 's' : ''}`;
}

function badge(b) {
  if (b.wicket) return 'W';
  if (b.extraType === 'wide') return 'Wd';
  if (b.extraType === 'noball') return 'Nb';
  return String(b.runs);
}

function Feed() {
  const [balls, setBalls] = useState([]);
  const [status, setStatus] = useState('loading'); // loading | ready | error
  const lastSeq = useRef(0);

  const poll = useCallback(async () => {
    try {
      const data = await api(`/matches/${MATCH_ID}/balls?since=${lastSeq.current}`);
      if (data.balls.length) {
        lastSeq.current = data.balls[data.balls.length - 1].seq;
        setBalls((prev) => [...prev, ...data.balls].slice(-KEEP));
      }
      setStatus('ready');
    } catch {
      setStatus('error');
    }
  }, []);

  useEffect(() => {
    poll();
    const id = setInterval(poll, POLL_MS);
    return () => clearInterval(id);
  }, [poll]);

  const newestFirst = [...balls].reverse();

  return (
    <section aria-labelledby="feed-title" className="card">
      <div className="card-head">
        <h2 id="feed-title">Ball by ball</h2>
        <span className={`live ${status === 'error' ? 'off' : ''}`}>
          {status === 'error' ? 'Reconnecting' : 'Live'}
        </span>
      </div>
      {status === 'error' && (
        <p className="notice" role="status">Can&apos;t reach the server. Trying again&hellip;</p>
      )}
      {status === 'loading' && <p className="muted">Loading the match&hellip;</p>}
      {status === 'ready' && balls.length === 0 && (
        <p className="muted">No balls bowled yet. The first delivery is on its way.</p>
      )}
      <ol className="feed" aria-live="polite" aria-relevant="additions">
        {newestFirst.map((b) => (
          <li key={b.seq} className={`ball ${b.wicket ? 'is-wicket' : ''} ${b.runs >= 4 ? 'is-boundary' : ''}`}>
            <span className="over">{b.label}</span>
            <span className="runs" aria-hidden="true">{badge(b)}</span>
            <span className="text">
              <strong>{describe(b)}</strong>
              <span className="muted"> {b.bowler} to {b.batter}</span>
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function AuthPanel({ onAuth }) {
  const [mode, setMode] = useState('login');
  const [form, setForm] = useState({ name: '', email: '', password: '' });
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const set = (key) => (e) => { setForm({ ...form, [key]: e.target.value }); setError(''); };

  async function submit(e) {
    e.preventDefault();
    if (!form.email || !form.password || (mode === 'signup' && !form.name)) {
      setError('Fill in every field.');
      return;
    }
    setBusy(true);
    try {
      const body = mode === 'signup' ? form : { email: form.email, password: form.password };
      const data = await api(`/auth/${mode}`, { method: 'POST', body });
      onAuth(data);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card auth" onSubmit={submit} noValidate>
      <h2>{mode === 'login' ? 'Log in' : 'Create an account'}</h2>
      {mode === 'signup' && (
        <label>Name
          <input value={form.name} onChange={set('name')} autoComplete="name" maxLength={60} />
        </label>
      )}
      <label>Email
        <input type="email" value={form.email} onChange={set('email')} autoComplete="email" />
      </label>
      <label>Password
        <input type="password" value={form.password} onChange={set('password')}
               autoComplete={mode === 'login' ? 'current-password' : 'new-password'} />
      </label>
      {error && <p className="error" role="alert">{error}</p>}
      <button type="submit" disabled={busy}>
        {busy ? 'Please wait…' : mode === 'login' ? 'Log in' : 'Sign up'}
      </button>
      <button type="button" className="link"
              onClick={() => { setMode(mode === 'login' ? 'signup' : 'login'); setError(''); }}>
        {mode === 'login' ? 'New here? Create an account' : 'Have an account? Log in'}
      </button>
    </form>
  );
}

export default function App() {
  const [session, setSession] = useState(null); // { token, user }
  const [booting, setBooting] = useState(true);

  useEffect(() => {
    const token = loadToken();
    if (!token) { setBooting(false); return; }
    api('/auth/me', { token })
      .then(({ user }) => setSession({ token, user }))
      .catch(() => saveToken(null))
      .finally(() => setBooting(false));
  }, []);

  function onAuth({ token, user }) {
    saveToken(token);
    setSession({ token, user });
  }
  function logout() {
    saveToken(null);
    setSession(null);
  }

  return (
    <>
      <a className="skip" href="#main">Skip to the live feed</a>
      <header className="top">
        <h1>Krikbuzz <span>Live</span></h1>
        {session && (
          <div className="who">
            <span>{session.user.name}{session.user.role === 'admin' ? ' (admin)' : ''}</span>
            <button type="button" className="link" onClick={logout}>Log out</button>
          </div>
        )}
      </header>
      <main id="main">
        <Feed />
        {!booting && !session && <AuthPanel onAuth={onAuth} />}
      </main>
    </>
  );
}
