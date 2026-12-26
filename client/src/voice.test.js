import assert from 'node:assert/strict';
import { test } from 'node:test';
import { recognitionSupport, speechSupported, tidyTranscript, voiceErrorMessage, speak } from './voice.js';

test('a heard phrase is tidied for the question box', () => {
  assert.equal(tidyTranscript('  who   has scored the most runs. '), 'who has scored the most runs');
  assert.equal(tidyTranscript(''), '');
  assert.equal(tidyTranscript(undefined), '');
  assert.equal(tidyTranscript('x'.repeat(500)).length, 300);
});

test('support is detected from what the browser offers', () => {
  assert.equal(recognitionSupport({}), null);
  const ctor = function () {};
  assert.equal(recognitionSupport({ webkitSpeechRecognition: ctor }), ctor);
  assert.equal(recognitionSupport({ SpeechRecognition: ctor }), ctor);
  assert.equal(speechSupported({}), false);
  assert.equal(speechSupported({ speechSynthesis: {}, SpeechSynthesisUtterance: function () {} }), true);
});

test('errors read as plain sentences, with a fallback', () => {
  assert.match(voiceErrorMessage('not-allowed'), /microphone is blocked/);
  assert.match(voiceErrorMessage('no-speech'), /didn't hear/);
  assert.match(voiceErrorMessage('something-new'), /type the question/);
});

test('speaking replaces what is already being said, and does nothing without support', () => {
  const calls = [];
  const win = {
    navigator: { language: 'en-IN' },
    speechSynthesis: { cancel: () => calls.push('cancel'), speak: (u) => calls.push(`speak:${u.text}`) },
    SpeechSynthesisUtterance: function (text) { this.text = text; },
  };
  speak('Verma has 7 runs', win);
  assert.deepEqual(calls, ['cancel', 'speak:Verma has 7 runs']);
  assert.doesNotThrow(() => speak('hi', {}));
});

test('the caller is told when speech ends or fails', () => {
  let utterance;
  const win = {
    speechSynthesis: { cancel() {}, speak: (u) => { utterance = u; } },
    SpeechSynthesisUtterance: function (text) { this.text = text; },
  };
  let ended = 0;
  speak('hello', win, () => { ended += 1; });
  utterance.onend();
  utterance.onerror();
  assert.equal(ended, 2);
});
