const KEEP_CHAT = 100;      // chat messages kept on screen

/**
 * Merge chat messages by id, oldest first, keeping the newest KEEP_CHAT.
 * A history snapshot is the server's whole picture of the recent chat, so a message we hold that falls
 * inside its range but is missing from it has been removed by a moderator while we were away.
 */
export function mergeChat(existing, incoming, isSnapshot = false) {
  let kept = existing;
  if (isSnapshot) {
    if (incoming.length === 0) {
      kept = [];
    } else {
      const ids = new Set(incoming.map((m) => m.id));
      const low = Math.min(...ids);
      const high = Math.max(...ids);
      kept = existing.filter((m) => m.id < low || m.id > high || ids.has(m.id));
    }
  }
  const byId = new Map(kept.map((m) => [m.id, m]));
  for (const m of incoming) byId.set(m.id, m);
  return [...byId.values()].sort((a, b) => a.id - b.id).slice(-KEEP_CHAT);
}
