import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from './api.js';

/**
 * The full scorecard, refreshed after each new ball (`seq` changes). Answers that arrive out of order
 * are ignored, and a short delay folds a quick burst of balls into one request.
 */
export function useScorecard(matchId, seq) {
  const [card, setCard] = useState(null);
  const [error, setError] = useState(false);
  const latest = useRef(0);

  const load = useCallback(async () => {
    const id = ++latest.current;
    try {
      const next = await api(`/matches/${encodeURIComponent(matchId)}/scorecard`);
      if (id === latest.current) { setCard(next); setError(false); }
    } catch {
      if (id === latest.current) setError(true);
    }
  }, [matchId]);

  useEffect(() => {
    const timer = setTimeout(load, seq == null ? 0 : 250);
    return () => clearTimeout(timer);
  }, [seq, load]);

  return { card, error, reload: load };
}
