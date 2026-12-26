import { useEffect, useState } from 'react';
import { api, loadToken, saveToken } from './api.js';
import Ask from './components/Ask.jsx';
import Burst, { useBurst } from './components/Burst.jsx';
import Crease from './components/Crease.jsx';
import Notify from './components/Notify.jsx';
import OversView from './components/OversView.jsx';
import ScorecardView from './components/ScorecardView.jsx';
import Tabs from './components/Tabs.jsx';
import Chat from './components/Chat.jsx';
import Leaderboard from './components/Leaderboard.jsx';
import Predict from './components/Predict.jsx';
import { catchUpText, currentInnings } from './cricket.js';
import { speak, speechSupported, stopSpeaking } from './voice.js';
import { useMatchFeed } from './useMatchFeed.js';
import { useScorecard } from './useScorecard.js';

const MATCH_ID = 'demo';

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

function ConnectionBadge({ status }) {
  const label = { live: 'Live', connecting: 'Connecting', reconnecting: 'Reconnecting', error: 'Offline' }[status];
  return <span className={`live ${status === 'live' ? '' : 'off'}`}>{label}</span>;
}

function Scoreboard({ board, status, burst }) {
  const active = board && board.innings.length ? board.innings[board.innings.length - 1] : null;
  const earlier = board ? board.innings.slice(0, -1) : [];
  const total = board ? board.oversPerInnings * 6 : 0;
  const chasing = board && !board.result && board.runsNeeded != null;
  const chasePct = chasing ? Math.min(100, Math.round(((board.target - board.runsNeeded) / board.target) * 100)) : 0;
  const oversPct = active && total ? Math.min(100, Math.round((active.legalBalls / total) * 100)) : 0;
  return (
    <section aria-labelledby="board-title" className={`card board ${burst ? `flash-${burst.kind}` : ''}`}>
      <div className="card-head">
        <h2 id="board-title">Scoreboard</h2>
        <ConnectionBadge status={status} />
      </div>
      <Burst burst={burst} />
      {!board && status !== 'error' && <p className="muted">Loading the scoreboard&hellip;</p>}
      {status === 'error' && <p className="notice" role="alert">This match could not be found.</p>}
      {board && board.innings.length === 0 && <p className="muted">Waiting for the first ball.</p>}
      {earlier.map((inn) => (
        <p className="line" key={inn.innings}>
          <span className="team">{inn.team}</span>
          <span className="score small-score">{inn.runs}/{inn.wickets}</span>
          <span className="muted">{inn.overs} ov &middot; RR {inn.runRate.toFixed(2)}</span>
        </p>
      ))}
      {active && (
        <div className="hero">
          <p className="team">{active.team}{active.complete ? ' (innings over)' : ''}</p>
          <p className="big-score" aria-label={`${active.runs} for ${active.wickets}, ${active.overs} overs`}>
            <span key={active.runs} className="tick">{active.runs}</span>
            <span aria-hidden="true">-</span>
            <span key={`w${active.wickets}`} className="tick">{active.wickets}</span>
            <span className="overs">({active.overs})</span>
          </p>
          <p className="chips">
            <span className="chip">CRR <strong>{active.runRate.toFixed(2)}</strong></span>
            {chasing && board.requiredRate != null && <span className="chip warn">RRR <strong>{board.requiredRate.toFixed(2)}</strong></span>}
            {board.target != null && !board.result && <span className="chip">Target <strong>{board.target}</strong></span>}
          </p>
          {!active.complete && (
            <div className="meter" role="progressbar" aria-valuemin={0} aria-valuemax={100}
                 aria-valuenow={chasing ? chasePct : oversPct}
                 aria-label={chasing ? 'Runs scored towards the target' : 'Overs bowled in this innings'}>
              <span style={{ width: `${chasing ? chasePct : oversPct}%` }} />
            </div>
          )}
        </div>
      )}
      {board && board.result && <p className="result">{board.result}</p>}
      {chasing && (
        <p className="need">Need {board.runsNeeded} from {board.ballsRemaining} balls</p>
      )}
      {board && !board.result && board.target != null && board.runsNeeded == null && (
        <p className="need">Target {board.target}</p>
      )}
    </section>
  );
}

function InningsSummary({ summaries, game }) {
  const mine = summaries.filter((x) => x.game === game);
  if (mine.length === 0) return null;
  return (
    <section aria-labelledby="summary-title" className="card">
      <div className="card-head"><h2 id="summary-title">Innings summary</h2></div>
      {mine.map((x) => (
        <div key={x.innings} className="summary">
          <h3>{x.team} {x.runs}/{x.wickets} <span className="muted">({x.overs} ov)</span></h3>
          <ul>{x.highlights.map((h, i) => <li key={i}>{h}</li>)}</ul>
        </div>
      ))}
    </section>
  );
}

function Feed({ balls, status }) {
  const newestFirst = [...balls].reverse();
  return (
    <section aria-labelledby="feed-title" className="card">
      <div className="card-head">
        <h2 id="feed-title">Ball by ball</h2>
      </div>
      {status === 'reconnecting' && (
        <p className="notice" role="status">Connection lost. Reconnecting and catching up&hellip;</p>
      )}
      {status === 'connecting' && balls.length === 0 && <p className="muted">Loading the match&hellip;</p>}
      {status === 'live' && balls.length === 0 && (
        <p className="muted">No balls bowled yet. The first delivery is on its way.</p>
      )}
      <ol className="feed" role="list" tabIndex={0} aria-labelledby="feed-title" aria-live="polite" aria-relevant="additions">
        {newestFirst.map((b) => (
          <li key={b.seq} data-seq={b.seq}
              className={`ball ${b.wicket ? 'is-wicket' : ''} ${b.runs >= 4 ? 'is-boundary' : ''}`}>
            <span className="over">{b.label}</span>
            <span className="runs" aria-hidden="true">{badge(b)}</span>
            <span className="text">
              {b.commentary && b.commentarySource === 'template' ? (
                // A plain line already says what happened and who bowled to whom, so it replaces the headline.
                <strong>{b.commentary}</strong>
              ) : (
                <>
                  <strong>{describe(b)}</strong>
                  <span className="muted"> {b.bowler} to {b.batter}</span>
                  {b.commentary && <span className="comment">{b.commentary}</span>}
                </>
              )}
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function CatchUp({ board, card, balls }) {
  const [text, setText] = useState('');
  const [speaking, setSpeaking] = useState(false);
  const canSpeak = speechSupported();
  useEffect(() => () => stopSpeaking(), []);
  function show() {
    const recap = catchUpText(board, card, balls.slice(-6));
    setText(recap);
    if (canSpeak) { setSpeaking(true); speak(recap, undefined, () => setSpeaking(false)); }
  }
  function stop() { stopSpeaking(); setSpeaking(false); }
  return (
    <div className="catchup">
      <button type="button" onClick={speaking ? stop : show} disabled={!board || !card}>
        {speaking ? '■ Stop' : canSpeak ? '🔊 Catch me up' : 'Catch me up'}
      </button>
      {text && (
        <p role="status" className="recap">
          {text} <button type="button" className="link" onClick={() => { stop(); setText(''); }}>Dismiss</button>
        </p>
      )}
    </div>
  );
}

function Match({ session, authPanel }) {
  const { balls, board, status, leaderboard, chat, addChat, removeChat, summaries } = useMatchFeed(MATCH_ID);
  const { card, error: cardError, reload } = useScorecard(MATCH_ID, board ? board.seq : null);
  const burst = useBurst(balls);
  const [tab, setTab] = useState('live');
  const settled = leaderboard.settled;
  const settledKey = settled ? `${settled.game}-${settled.innings}-${settled.over}` : '';
  const tabs = [{ id: 'live', label: 'Live' }, { id: 'scorecard', label: 'Scorecard' }, { id: 'overs', label: 'Overs' }];
  const innings = currentInnings(card);
  return (
    <div className="layout">
      <div className="col">
        <Scoreboard board={board} status={status} burst={burst} />
        <Notify matchId={MATCH_ID} session={session} />
        <Tabs label="Match views" tabs={tabs} active={tab} onChange={setTab} idPrefix="mv" />
        <div role="tabpanel" id="mv-panel-live" aria-labelledby="mv-tab-live" hidden={tab !== 'live'} className="panel">
          <CatchUp board={board} card={card} balls={balls} />
          <Crease innings={innings} />
          {board && <InningsSummary summaries={summaries} game={board.game} />}
          <Feed balls={balls} status={status} />
        </div>
        <div role="tabpanel" id="mv-panel-scorecard" aria-labelledby="mv-tab-scorecard" hidden={tab !== 'scorecard'} className="panel">
          <section className="card" aria-labelledby="sc-title">
            <h2 id="sc-title">Scorecard</h2>
            <ScorecardView card={card} error={cardError} reload={reload} />
          </section>
        </div>
        <div role="tabpanel" id="mv-panel-overs" aria-labelledby="mv-tab-overs" hidden={tab !== 'overs'} className="panel">
          <section className="card" aria-labelledby="ov-title">
            <h2 id="ov-title">Overs</h2>
            <OversView card={card} oversPerInnings={board ? board.oversPerInnings : 20} error={cardError} reload={reload} />
          </section>
        </div>
      </div>
      <div className="col">
        {authPanel}
        <Predict matchId={MATCH_ID} session={session} balls={balls} board={board} settledKey={settledKey} />
        <Leaderboard leaderboard={leaderboard} me={session && session.user} />
        <Ask matchId={MATCH_ID} session={session} />
        <Chat matchId={MATCH_ID} session={session} chat={chat} addChat={addChat} removeChat={removeChat} />
      </div>
    </div>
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
        <Match session={session} authPanel={!booting && !session ? <AuthPanel onAuth={onAuth} /> : null} />
      </main>
    </>
  );
}
