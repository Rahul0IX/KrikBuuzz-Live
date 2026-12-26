import { useEffect, useState } from 'react';
import Bubbles from './Bubbles.jsx';

function BattingRow({ b }) {
  const [open, setOpen] = useState(false);
  const id = `shots-${b.name.replace(/\W+/g, '-')}`;
  return (
    <>
      <tr className={b.atCrease ? 'at-crease' : ''}>
        <th scope="row">
          <button type="button" className="expand" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
            <span aria-hidden="true">{open ? '▾' : '▸'}</span> {b.name}{b.onStrike ? ' *' : ''}
            <span className="sr-only">{b.onStrike ? ', on strike' : ''}. {open ? 'Hide' : 'Show'} balls faced</span>
          </button>
          <span className="how muted small">{b.out || (b.atCrease ? 'batting' : 'not out')}</span>
        </th>
        <td className="num"><strong>{b.runs}</strong></td><td className="num">{b.balls}</td>
        <td className="num">{b.fours}</td><td className="num">{b.sixes}</td><td className="num">{b.strikeRate.toFixed(2)}</td>
      </tr>
      {open && (
        <tr id={id} className="shots-row">
          <td colSpan={6}><Bubbles balls={b.shots.map((s, i) => ({ ...s, seq: i, label: `Ball ${i + 1}` }))} label={`Balls faced by ${b.name}`} /></td>
        </tr>
      )}
    </>
  );
}

/** The whole card of one innings: batting, extras, total, who is yet to bat, fall of wickets and bowling. */
export default function ScorecardView({ card, error, reload }) {
  const [picked, setPicked] = useState(null);
  const innings = card ? card.innings : [];
  const shown = innings.find((i) => i.innings === picked) || innings[innings.length - 1];
  useEffect(() => { setPicked(null); }, [card?.game]);

  if (error && !card) {
    return <p className="notice" role="alert">The scorecard could not be loaded. <button type="button" className="link" onClick={reload}>Try again</button></p>;
  }
  if (!card) return <p className="muted" role="status">Loading the scorecard&hellip;</p>;
  if (!shown) return <p className="muted">The scorecard appears after the first ball.</p>;
  const ex = shown.extras;
  return (
    <div>
      {innings.length > 1 && (
        <div className="pills" role="group" aria-label="Choose an innings">
          {innings.map((i) => (
            <button key={i.innings} type="button" aria-pressed={i.innings === shown.innings} onClick={() => setPicked(i.innings)}>
              {i.team} <span className="muted">{i.runs}/{i.wickets}</span>
            </button>
          ))}
        </div>
      )}
      <table className="board-table">
        <caption className="sr-only">Batting, {shown.team}</caption>
        <thead>
          <tr><th scope="col">Batter</th><th scope="col" className="num">R</th><th scope="col" className="num">B</th>
            <th scope="col" className="num">4s</th><th scope="col" className="num">6s</th><th scope="col" className="num">SR</th></tr>
        </thead>
        <tbody>{shown.batting.map((b) => <BattingRow key={`${shown.innings}-${b.name}`} b={b} />)}</tbody>
      </table>
      <p className="totals">
        <span>Extras <strong>{ex.total}</strong> <span className="muted small">(Wd {ex.wides}, Nb {ex.noBalls}, B {ex.byes}, Lb {ex.legByes})</span></span>
        <span>Total <strong>{shown.runs}</strong> <span className="muted small">({shown.wickets} wkt{shown.wickets === 1 ? '' : 's'}, {shown.overs} ov)</span></span>
      </p>
      {shown.yetToBat.length > 0 && <p className="small"><span className="muted">Yet to bat:</span> {shown.yetToBat.join(' · ')}</p>}
      {shown.fallOfWickets.length > 0 && (
        <div className="small">
          <h3>Fall of wickets</h3>
          <p>{shown.fallOfWickets.map((f) => `${f.score}-${f.wicket} (${f.name}, ${f.over} ov)`).join(' · ')}</p>
        </div>
      )}
      <table className="board-table">
        <caption className="sr-only">Bowling for the other side</caption>
        <thead>
          <tr><th scope="col">Bowler</th><th scope="col" className="num">O</th><th scope="col" className="num">M</th>
            <th scope="col" className="num">R</th><th scope="col" className="num">W</th><th scope="col" className="num">Econ</th></tr>
        </thead>
        <tbody>
          {shown.bowling.map((b) => (
            <tr key={b.name}>
              <th scope="row">{b.name}{(b.wides || b.noBalls) ? <span className="muted small"> ({b.wides ? `${b.wides}wd` : ''}{b.wides && b.noBalls ? ', ' : ''}{b.noBalls ? `${b.noBalls}nb` : ''})</span> : null}</th>
              <td className="num">{b.overs}</td><td className="num">{b.maidens}</td><td className="num">{b.runs}</td>
              <td className="num"><strong>{b.wickets}</strong></td><td className="num">{b.economy.toFixed(2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
