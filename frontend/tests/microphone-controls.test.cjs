const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('typescript');
const source = fs.readFileSync(require('node:path').join(__dirname, '../lib/microphone-controls.ts'), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText;
const mod = { exports: {} };
new Function('exports', 'require', 'module', compiled)(mod.exports, require, mod);
const { registerMicrophoneControl, reportMicrophoneActive } = mod.exports;

test('browser microphone gestures invoke mute, with state reporting and cleanup', () => {
  let handler, toggles = 0;
  const states = [];
  const media = {
    setActionHandler(action, callback) { assert.equal(action, 'togglemicrophone'); handler = callback; },
    setMicrophoneActive(active) { states.push(active); },
  };
  const cleanup = registerMicrophoneControl(media, () => toggles++);
  handler(); handler();
  assert.equal(toggles, 2);
  reportMicrophoneActive(media, true);
  reportMicrophoneActive(media, false);
  cleanup();
  assert.equal(handler, null);
  assert.deepEqual(states, [true, false, false]);
});

test('unsupported browsers leave app mute usable', () => {
  registerMicrophoneControl(undefined, () => {})();
  registerMicrophoneControl({ setActionHandler() { throw Error('unsupported'); } }, () => {})();
  reportMicrophoneActive(undefined, true);
  reportMicrophoneActive({ setMicrophoneActive() { throw Error('unsupported'); } }, true);
});
