import { useState } from 'react';
import { api } from '../api.js';

const label = (tool) => tool.replace(/^get_/, '').replaceAll('_', ' ');

export default function Ask({ matchId, session }) {
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [history, setHistory] = useState([]); // newest first

  async function submit(e) {
    e.preventDefault();
    const q = question.trim();
    if (!q || busy) return;
    setBusy(true);
    setError('');
    try {
      const { answer, sources } = await api(`/matches/${matchId}/ask`, {
        token: session.token, method: 'POST', body: { question: q },
      });
      setHistory((prev) => [{ id: Date.now(), q, answer, sources }, ...prev].slice(0, 3));
      setQuestion('');
    } catch (err) {
      setError(err.status === 429 ? 'You are asking quickly. Wait a few seconds and try again.' : err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="ask-title" className="card">
      <div className="card-head"><h2 id="ask-title">Ask the match</h2></div>
      <p className="muted small">Answers come only from this match's scorecard and ball data.</p>
      {session ? (
        <form onSubmit={submit} className="ask-form">
          <label className="sr-only" htmlFor="ask-input">Your question</label>
          <input id="ask-input" value={question} maxLength={300} autoComplete="off"
                 placeholder="Who has scored the most runs?"
                 onChange={(e) => { setQuestion(e.target.value); setError(''); }} />
          <button type="submit" disabled={busy || !question.trim()}>{busy ? 'Asking…' : 'Ask'}</button>
        </form>
      ) : (
        <p className="muted">Log in to ask a question.</p>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      <div role="status" aria-live="polite">
        {history.length > 0 && (
          <ul className="qa">
            {history.map((h) => (
              <li key={h.id}>
                <p className="q">{h.q}</p>
                <p className="a">{h.answer}</p>
                {h.sources.length > 0 && (
                  <p className="src">From: {[...new Set(h.sources.map((s) => label(s.tool)))].join(', ')}</p>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
