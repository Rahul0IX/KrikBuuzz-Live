/** A row of ball-by-ball circles, e.g. the balls of one over: 0 1 4 W Wd 6. */
export default function Bubbles({ balls, label }) {
  if (!balls || balls.length === 0) return <p className="muted small">No balls yet this over.</p>;
  return (
    <ol className="bubbles" aria-label={label}>
      {balls.map((b) => (
        <li key={b.seq} className={`bubble ${b.kind}`} title={b.label}>
          <span className="sr-only">{b.label}: </span>{b.text}
        </li>
      ))}
    </ol>
  );
}
