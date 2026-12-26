import { useEffect, useRef, useState } from 'react';
import { api } from '../api.js';
import {
  recognitionSupport, speak, speechSupported, stopSpeaking, tidyTranscript, voiceErrorMessage,
} from '../voice.js';

const label = (tool) => tool.replace(/^get_/, '').replaceAll('_', ' ');

const SUGGESTIONS = ['Who is the top scorer?', 'What is the run rate?', 'How many wickets have fallen?', 'Who is bowling best?'];

export default function Ask({ matchId, session }) {
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [history, setHistory] = useState([]); // newest first

  const Recognition = recognitionSupport();
  const canSpeak = speechSupported();
  const [listening, setListening] = useState(false);
  const [readAloud, setReadAloud] = useState(false);
  const recognizer = useRef(null);
  const readAloudRef = useRef(false);
  readAloudRef.current = readAloud;

  // Stop listening and talking if the box goes away.
  useEffect(() => () => { recognizer.current?.abort(); stopSpeaking(); }, []);

  async function ask(q) {
    if (!q || busy) return;
    setBusy(true);
    setError('');
    try {
      const { answer, sources } = await api(`/matches/${matchId}/ask`, {
        token: session.token, method: 'POST', body: { question: q },
      });
      setHistory((prev) => [{ id: Date.now(), q, answer, sources }, ...prev].slice(0, 3));
      setQuestion('');
      if (readAloudRef.current) speak(answer);
    } catch (err) {
      setError(err.status === 429 ? 'You are asking quickly. Wait a few seconds and try again.' : err.message);
    } finally {
      setBusy(false);
    }
  }

  function submit(e) {
    e.preventDefault();
    ask(question.trim());
  }

  function toggleListening() {
    if (listening) {
      recognizer.current?.stop();
      return;
    }
    stopSpeaking();
    setError('');
    const r = new Recognition();
    r.lang = navigator.language || 'en-IN';
    r.interimResults = false;
    r.maxAlternatives = 1;
    r.onresult = (event) => {
      const heard = tidyTranscript(event.results[0]?.[0]?.transcript);
      if (!heard) return;
      setQuestion(heard);
      ask(heard);
    };
    r.onerror = (event) => { if (event.error !== 'aborted') setError(voiceErrorMessage(event.error)); };
    r.onend = () => { setListening(false); recognizer.current = null; };
    recognizer.current = r;
    try {
      r.start();
      setListening(true);
    } catch {
      setError(voiceErrorMessage());
    }
  }

  return (
    <section aria-labelledby="ask-title" className="card">
      <div className="card-head"><h2 id="ask-title">Ask the match</h2></div>
      <p className="muted small">Answers come only from this match's scorecard and ball data.</p>
      {session ? (<>
        <div className="chips-row" role="group" aria-label="Quick questions">
          {SUGGESTIONS.map((q) => (
            <button key={q} type="button" className="suggest" disabled={busy} onClick={() => ask(q)}>{q}</button>
          ))}
        </div>
        <form onSubmit={submit} className="ask-form">
          <label className="sr-only" htmlFor="ask-input">Your question</label>
          <input id="ask-input" value={question} maxLength={300} autoComplete="off"
                 placeholder="Who has scored the most runs?"
                 onChange={(e) => { setQuestion(e.target.value); setError(''); }} />
          {Recognition && (
            <button type="button" className={`mic${listening ? ' on' : ''}`} onClick={toggleListening}
                    aria-pressed={listening} aria-label={listening ? 'Stop listening' : 'Ask by voice'}>
              <span aria-hidden="true">{listening ? '■' : '🎤'}</span>
            </button>
          )}
          <button type="submit" disabled={busy || !question.trim()}>{busy ? 'Asking…' : 'Ask'}</button>
        </form>
        {canSpeak && (
          <label className="read-aloud">
            <input type="checkbox" checked={readAloud}
                   onChange={(e) => { setReadAloud(e.target.checked); if (!e.target.checked) stopSpeaking(); }} />
            Read answers aloud
          </label>
        )}
        <p className="sr-only" role="status">{listening ? 'Listening. Ask your question now.' : ''}</p>
      </>) : (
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
