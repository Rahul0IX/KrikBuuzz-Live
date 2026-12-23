import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import { BUCKETS, nextOpenOver } from '../overs.js';

const overName = (p) => `${p.innings === 1 ? '1st' : '2nd'} innings, over ${p.over + 1}`;

export default function Predict({ matchId, session, balls, board, settledKey }) {
  const [mine, setMine] = useState({ predictions: [], totalPoints: 0 });
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const token = session && session.token;

  const refresh = useCallback(() => {
    if (!token) return;
    api(`/matches/${matchId}/predictions`, { token }).then(setMine).catch(() => {});
  }, [matchId, token]);

  // Load on login, and again whenever an over is settled (points moved).
  useEffect(() => { refresh(); }, [refresh, settledKey]);

  const target = board ? nextOpenOver(balls, board.oversPerInnings) : null;
  const targetKey = target ? `${target.innings}-${target.over}` : '';
  // A "Saved" note belongs to one over: drop it when the open over moves on.
  useEffect(() => { setMessage(''); }, [targetKey]);
  const current = target && mine.predictions.find((p) => p.innings === target.innings && p.over === target.over);

  async function choose(bucket) {
    if (!target || busy) return;
    setBusy(true);
    setMessage('');
    try {
      await api(`/matches/${matchId}/predictions`, { token, method: 'POST', body: { ...target, bucket } });
      setMessage(`Locked in: ${bucket} runs. A prediction cannot be changed.`);
      refresh();
    } catch (err) {
      setMessage(err.message);
      if (err.status === 409) refresh();
    } finally {
      setBusy(false);
    }
  }

  const recent = [...mine.predictions].reverse().slice(0, 5);

  return (
    <section aria-labelledby="predict-title" className="card">
      <div className="card-head">
        <h2 id="predict-title">Predict the over</h2>
        {session && <span className="points">{mine.totalPoints} pts</span>}
      </div>
      {!session && <p className="muted">Log in to predict how many runs each over will bring.</p>}
      {session && !board && <p className="muted">Waiting for the match&hellip;</p>}
      {session && board && !target && <p className="muted">No more overs to predict in this game.</p>}
      {session && target && (
        <>
          <p id="predict-q">
            Runs in <strong>{overName(target)}</strong>? Exact bucket 10 points, next bucket 3.
          </p>
          <div role="radiogroup" aria-labelledby="predict-q" className="buckets">
            {BUCKETS.map((b) => (
              <button key={b} type="button" role="radio" aria-checked={current ? current.bucket === b : false}
                      className={`bucket ${current && current.bucket === b ? 'chosen' : ''}`}
                      disabled={busy || Boolean(current)} onClick={() => choose(b)}>
                {b}
              </button>
            ))}
          </div>
          <p className="muted small" role="status">{message || (current ? `Your pick: ${current.bucket}. It is locked in.` : 'Pick a bucket. You get one prediction per over.')}</p>
        </>
      )}
      {session && recent.length > 0 && (
        <ul className="picks" aria-label="Your recent predictions">
          {recent.map((p) => (
            <li key={`${p.innings}-${p.over}`}>
              <span>{overName(p)}: {p.bucket}</span>
              <span className={p.points === null ? 'muted' : p.points > 0 ? 'won' : 'muted'}>
                {p.points === null ? 'pending' : `+${p.points}`}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
