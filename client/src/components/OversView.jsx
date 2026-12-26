import { useEffect, useState } from 'react';
import Bubbles from './Bubbles.jsx';
import { overBars, overLabel, overName, wormLines } from '../cricket.js';

/** Runs per over as bars you can select (to see that over's balls) and both innings as progress lines. */
export default function OversView({ card, oversPerInnings, error, reload }) {
  const innings = card ? card.innings : [];
  const [which, setWhich] = useState(null);
  const [pickedOver, setPickedOver] = useState(null);
  const inn = innings.find((i) => i.innings === which) || innings[innings.length - 1];
  useEffect(() => { setWhich(null); setPickedOver(null); }, [card?.game]);

  if (error && !card) {
    return <p className="notice" role="alert">The overs could not be loaded. <button type="button" className="link" onClick={reload}>Try again</button></p>;
  }
  if (!card) return <p className="muted" role="status">Loading the overs&hellip;</p>;
  if (!inn || inn.overByOver.length === 0) return <p className="muted">Overs appear after the first ball.</p>;

  const bars = overBars(inn);
  const chosen = bars.find((b) => b.over === pickedOver) || bars[bars.length - 1];
  const lines = wormLines(card, oversPerInnings, 300, 120);
  return (
    <div>
      {innings.length > 1 && (
        <div className="pills" role="group" aria-label="Choose an innings">
          {innings.map((i) => (
            <button key={i.innings} type="button" aria-pressed={i.innings === inn.innings}
                    onClick={() => { setWhich(i.innings); setPickedOver(null); }}>{i.team}</button>
          ))}
        </div>
      )}
      <h3>Runs per over</h3>
      <div className="bars" role="group" aria-label={`Runs per over, ${inn.team}. Select an over for its balls.`}>
        {bars.map((b) => (
          <button key={b.over} type="button" className={`bar ${b.wickets ? 'has-wicket' : ''}`}
                  aria-pressed={b.over === chosen.over} onClick={() => setPickedOver(b.over)}>
            <span className="sr-only">{overLabel(b)}</span>
            <span className="bar-runs" aria-hidden="true">{b.runs}</span>
            <span className="bar-fill" aria-hidden="true" style={{ height: `${Math.max(4, b.height * 100)}%` }} />
            <span className="bar-num" aria-hidden="true">{b.over + 1}</span>
          </button>
        ))}
      </div>
      <div className="over-detail" role="status">
        <h4>{overName(chosen.over)} <span className="muted">&middot; {chosen.bowler} &middot; {chosen.runs} run{chosen.runs === 1 ? '' : 's'}{chosen.wickets ? `, ${chosen.wickets} wicket${chosen.wickets === 1 ? '' : 's'}` : ''}</span></h4>
        <Bubbles balls={chosen.balls} label={`Balls of ${overName(chosen.over)}`} />
      </div>
      <h3>Progress</h3>
      <svg className="worm" viewBox="-4 -8 316 140" role="img"
           aria-label={`Runs after each over. ${card.innings.map((i) => `${i.team} ${i.runs} for ${i.wickets}`).join('; ')}.`}>
        <line x1="0" y1="120" x2="300" y2="120" className="axis" />
        {lines.map((l) => (
          <g key={l.innings} className={`line-${l.innings}`}>
            <polyline points={l.path} fill="none" strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" />
            {l.points.filter((p) => p.wicket).map((p, i) => <circle key={i} cx={p.x} cy={p.y} r="3.5" className="wkt" />)}
          </g>
        ))}
      </svg>
      <ul className="legend">
        {card.innings.map((i) => <li key={i.innings} className={`line-${i.innings}`}><span aria-hidden="true" className="swatch" />{i.team} {i.runs}/{i.wickets}</li>)}
        <li><span aria-hidden="true" className="swatch wkt" />over with a wicket</li>
      </ul>
    </div>
  );
}
