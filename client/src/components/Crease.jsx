import Bubbles from './Bubbles.jsx';
import { overName } from '../cricket.js';

/** Who is batting and bowling right now, the partnership and the balls of the current over. */
export default function Crease({ innings }) {
  if (!innings || innings.legalBalls === 0 && innings.batting.length === 0) {
    return (
      <section className="card" aria-labelledby="crease-title">
        <h2 id="crease-title">At the crease</h2>
        <p className="muted">Waiting for the first ball.</p>
      </section>
    );
  }
  const batters = innings.batting.filter((b) => b.atCrease);
  const bowler = innings.bowling.find((b) => b.name === innings.currentBowler);
  const over = innings.overByOver[innings.overByOver.length - 1];
  return (
    <section className="card" aria-labelledby="crease-title">
      <h2 id="crease-title">{innings.complete ? 'Innings over' : 'At the crease'}</h2>
      {!innings.complete && (
        <>
          <table className="board-table crease-table">
            <thead>
              <tr><th scope="col">Batter</th><th scope="col" className="num">R</th><th scope="col" className="num">B</th>
                <th scope="col" className="num">4s</th><th scope="col" className="num">6s</th><th scope="col" className="num">SR</th></tr>
            </thead>
            <tbody>
              {batters.map((b) => (
                <tr key={b.name} className={b.onStrike ? 'on-strike' : ''}>
                  <th scope="row">{b.name}{b.onStrike && <span className="strike" title="On strike"> *<span className="sr-only"> on strike</span></span>}</th>
                  <td className="num"><strong>{b.runs}</strong></td><td className="num">{b.balls}</td>
                  <td className="num">{b.fours}</td><td className="num">{b.sixes}</td><td className="num">{b.strikeRate.toFixed(2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {bowler && (
            <table className="board-table crease-table">
              <thead>
                <tr><th scope="col">Bowler</th><th scope="col" className="num">O</th><th scope="col" className="num">M</th>
                  <th scope="col" className="num">R</th><th scope="col" className="num">W</th><th scope="col" className="num">Econ</th></tr>
              </thead>
              <tbody>
                <tr>
                  <th scope="row">{bowler.name}</th><td className="num">{bowler.overs}</td><td className="num">{bowler.maidens}</td>
                  <td className="num">{bowler.runs}</td><td className="num"><strong>{bowler.wickets}</strong></td>
                  <td className="num">{bowler.economy.toFixed(2)}</td>
                </tr>
              </tbody>
            </table>
          )}
          {innings.partnership && (
            <p className="partnership">
              <span className="muted">Partnership</span>{' '}
              <strong>{innings.partnership.runs}</strong> <span className="muted">({innings.partnership.balls} balls)</span>
            </p>
          )}
        </>
      )}
      {over && (
        <div className="this-over">
          <h3>{overName(over.over)} <span className="muted">&middot; {over.runs} run{over.runs === 1 ? '' : 's'}{over.wickets ? `, ${over.wickets} wicket${over.wickets === 1 ? '' : 's'}` : ''}</span></h3>
          <Bubbles balls={over.balls} label={`Balls of ${overName(over.over)}`} />
        </div>
      )}
    </section>
  );
}
