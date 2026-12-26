// Voice for "Ask the match", using the browser's own speech features (no extra service or key).
// Chrome, Edge and Safari provide them; Firefox does not, and then the mic button is simply not shown.
// Note: in Chrome the browser sends the recorded audio to its speech service to turn it into text.

export function recognitionSupport(win = globalThis.window) {
  return win ? (win.SpeechRecognition || win.webkitSpeechRecognition || null) : null;
}

export function speechSupported(win = globalThis.window) {
  return Boolean(win && win.speechSynthesis && win.SpeechSynthesisUtterance);
}

/** Make a heard phrase fit the question box: single spaces, no trailing full stop, at most `max` characters. */
export function tidyTranscript(text, max = 300) {
  return String(text || '').replace(/\s+/g, ' ').replace(/[.\s]+$/, '').trim().slice(0, max);
}

const ERRORS = {
  'not-allowed': 'The microphone is blocked. Allow it in the browser to ask by voice.',
  'service-not-allowed': 'The microphone is blocked. Allow it in the browser to ask by voice.',
  'no-speech': "I didn't hear anything. Try again.",
  'audio-capture': 'No microphone was found.',
  network: 'Voice input needs a network connection.',
};
export const voiceErrorMessage = (code) => ERRORS[code] || 'Voice input did not work. You can type the question instead.';

/** Say `text` aloud, replacing anything still being said. `onEnd` runs when it finishes or fails. */
export function speak(text, win = globalThis.window, onEnd) {
  if (!speechSupported(win)) return;
  win.speechSynthesis.cancel();
  const u = new win.SpeechSynthesisUtterance(text);
  u.lang = win.navigator?.language || 'en-IN';
  if (onEnd) { u.onend = onEnd; u.onerror = onEnd; }
  win.speechSynthesis.speak(u);
}

export function stopSpeaking(win = globalThis.window) {
  if (speechSupported(win)) win.speechSynthesis.cancel();
}
