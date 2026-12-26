import { useEffect, useRef, useState } from 'react';
import { celebrationFor } from '../cricket.js';

/**
 * Watches the live balls and shows a short banner for a four, a six or a wicket.
 * The balls already on screen when the page opens are not celebrated, and after a reconnect only the
 * newest of the balls caught up on is.
 */
export function useBurst(balls) {
  const [burst, setBurst] = useState(null);
  const seen = useRef(null);
  const timer = useRef(null);
  useEffect(() => {
    if (balls.length === 0) return;
    const newest = balls[balls.length - 1].seq;
    if (seen.current === null) { seen.current = newest; return; }
    if (newest <= seen.current) return;
    const fresh = balls.filter((b) => b.seq > seen.current);
    seen.current = newest;
    const hit = [...fresh].reverse().map((b) => ({ ...celebrationFor(b), seq: b.seq })).find((c) => c.kind);
    if (!hit) return;
    setBurst(hit);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setBurst(null), 2600);
  }, [balls]);
  useEffect(() => () => clearTimeout(timer.current), []);
  return burst;
}

export default function Burst({ burst }) {
  return (
    <div className="burst-slot" role="status" aria-live="polite">
      {burst && <div key={burst.seq} className={`burst ${burst.kind}`}>{burst.text}</div>}
    </div>
  );
}
