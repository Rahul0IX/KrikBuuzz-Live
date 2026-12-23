export default function Leaderboard({ leaderboard, me }) {
  const { top, settled } = leaderboard;
  return (
    <section aria-labelledby="lb-title" className="card">
      <div className="card-head">
        <h2 id="lb-title">Leaderboard</h2>
      </div>
      {/* Announced politely whenever an over is scored; the table itself is not a live region. */}
      <p className="sr-only" role="status">
        {settled ? `Over ${settled.over + 1} scored: ${settled.runs} runs. The leaderboard has been updated.` : ''}
      </p>
      {settled && (
        <p className="muted small">
          Last scored: over {settled.over + 1} made {settled.runs} runs ({settled.bucket}).
        </p>
      )}
      {top.length === 0 ? (
        <p className="muted">No one has scored yet. Predictions are scored when an over ends.</p>
      ) : (
        <table className="board-table">
          <caption className="sr-only">Top fans by points</caption>
          <thead>
            <tr><th scope="col">#</th><th scope="col">Fan</th><th scope="col" className="num">Pts</th></tr>
          </thead>
          <tbody>
            {top.slice(0, 10).map((row) => (
              <tr key={row.userId} className={me && row.userId === me.id ? 'me' : ''}>
                <td>{row.rank}</td>
                <td>{row.name}{me && row.userId === me.id ? ' (you)' : ''}</td>
                <td className="num">{row.points}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
