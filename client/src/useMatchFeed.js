import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from './api.js';

const KEEP = 40;            // balls kept on screen
const KEEP_CHAT = 100;      // chat messages kept on screen
const PING_MS = 15000;      // heartbeat so a dead connection is noticed
const STALE_MS = 35000;     // no message at all for this long: drop and reconnect

const CLOSE_NOT_FOUND = 4404;
const CLOSE_SINCE_AHEAD = 4409;

/**
 * Follows one match over a WebSocket.
 *
 * The client remembers the seq of the last ball it has. Every (re)connection sends it as `since`,
 * and the server replays everything after it before going live, so a dropped connection never
 * loses a ball. Balls are also de-duplicated by seq here.
 */
export function useMatchFeed(matchId) {
  const [balls, setBalls] = useState([]);
  const [board, setBoard] = useState(null);
  const [leaderboard, setLeaderboard] = useState({ top: [], settled: null });
  const [chat, setChat] = useState([]);
  const [summaries, setSummaries] = useState([]);
  const [status, setStatus] = useState('connecting'); // connecting | live | reconnecting | error
  const lastSeq = useRef(null);

  useEffect(() => {
    let stopped = false;
    let ws = null;
    let retryTimer = null;
    let pingTimer = null;
    let attempt = 0;
    let lastMessageAt = 0;

    lastSeq.current = null;
    setBalls([]);
    setBoard(null);
    setLeaderboard({ top: [], settled: null });
    setChat([]);
    setSummaries([]);
    setStatus('connecting');

    function scheduleRetry() {
      if (stopped) return;
      setStatus('reconnecting');
      const base = Math.min(10000, 1000 * 2 ** attempt);
      attempt += 1;
      retryTimer = setTimeout(open, base * (0.7 + Math.random() * 0.6));
    }

    async function open() {
      if (stopped) return;
      clearTimeout(retryTimer);
      try {
        if (lastSeq.current === null) {
          // First connection: start a little behind the newest ball so the feed is not empty.
          const { match } = await api(`/matches/${encodeURIComponent(matchId)}`);
          lastSeq.current = Math.max(0, match.lastSeq - KEEP);
        }
      } catch (err) {
        if (err.status === 404) { setStatus('error'); return; }
        scheduleRetry();
        return;
      }
      if (stopped) return;

      const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
      const url = `${scheme}://${window.location.host}/ws?matchId=${encodeURIComponent(matchId)}&since=${lastSeq.current}`;
      const socket = new WebSocket(url);
      ws = socket;

      socket.onopen = () => { lastMessageAt = Date.now(); };
      socket.onmessage = (event) => {
        lastMessageAt = Date.now();
        attempt = 0;
        let msg;
        try { msg = JSON.parse(event.data); } catch { return; }
        if (msg.type === 'ball') {
          if (msg.seq <= lastSeq.current) return; // already have it
          lastSeq.current = msg.seq;
          setBalls((prev) => [...prev, msg].slice(-KEEP));
        } else if (msg.type === 'scoreboard') {
          setBoard(msg);
          setStatus('live');
        } else if (msg.type === 'commentary') {
          // The line for a ball that is already on screen (balls from a replay carry theirs).
          setBalls((prev) => prev.map((b) => (b.seq === msg.seq ? { ...b, commentary: msg.text, commentarySource: msg.source } : b)));
        } else if (msg.type === 'innings_summary') {
          setSummaries((prev) => mergeSummaries(prev, [msg]));
        } else if (msg.type === 'leaderboard') {
          setLeaderboard({ top: msg.top, settled: msg.settled });
        } else if (msg.type === 'chat_history') {
          setChat((prev) => mergeChat(prev, msg.messages));
        } else if (msg.type === 'chat') {
          setChat((prev) => mergeChat(prev, [msg]));
        }
      };
      socket.onerror = () => { /* onclose follows */ };
      socket.onclose = (event) => {
        clearInterval(pingTimer);
        if (stopped || ws !== socket) return;
        if (event.code === CLOSE_NOT_FOUND) { setStatus('error'); return; }
        if (event.code === CLOSE_SINCE_AHEAD) {
          // The server is behind what we have (for example its database was reset): start again.
          lastSeq.current = null;
          setBalls([]);
        }
        scheduleRetry();
      };

      clearInterval(pingTimer);
      pingTimer = setInterval(() => {
        if (socket.readyState !== WebSocket.OPEN) return;
        if (Date.now() - lastMessageAt > STALE_MS) { socket.close(); return; }
        socket.send(JSON.stringify({ type: 'ping' }));
      }, PING_MS);
    }

    // When the phone comes back online or the tab is shown again, do not wait for the backoff.
    function reconnectNow() {
      if (stopped) return;
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
      attempt = 0;
      open();
    }
    function onVisible() { if (document.visibilityState === 'visible') reconnectNow(); }
    window.addEventListener('online', reconnectNow);
    document.addEventListener('visibilitychange', onVisible);

    open();

    return () => {
      stopped = true;
      clearTimeout(retryTimer);
      clearInterval(pingTimer);
      window.removeEventListener('online', reconnectNow);
      document.removeEventListener('visibilitychange', onVisible);
      if (ws) ws.close();
    };
  }, [matchId]);

  // Summaries are written after an innings ends, so ask for any we missed whenever we (re)connect.
  useEffect(() => {
    if (status !== 'live') return;
    api(`/matches/${encodeURIComponent(matchId)}/summary`)
      .then(({ summaries: found }) => setSummaries((prev) => mergeSummaries(prev, found)))
      .catch(() => {});
  }, [status, matchId]);

  // A message the fan just posted is shown at once; the copy that arrives over the socket is a duplicate.
  const addChat = useCallback((message) => setChat((prev) => mergeChat(prev, [message])), []);

  return { balls, board, status, leaderboard, chat, addChat, summaries };
}

/** Merge chat messages by id, oldest first, keeping the newest KEEP_CHAT. */
function mergeChat(existing, incoming) {
  const byId = new Map(existing.map((m) => [m.id, m]));
  for (const m of incoming) byId.set(m.id, m);
  return [...byId.values()].sort((a, b) => a.id - b.id).slice(-KEEP_CHAT);
}

/** Merge innings summaries by game and innings, keeping the newest four. */
function mergeSummaries(existing, incoming) {
  const byKey = new Map(existing.map((x) => [`${x.game}-${x.innings}`, x]));
  for (const x of incoming) byKey.set(`${x.game}-${x.innings}`, x);
  return [...byKey.values()].sort((a, b) => a.game - b.game || a.innings - b.innings).slice(-4);
}
