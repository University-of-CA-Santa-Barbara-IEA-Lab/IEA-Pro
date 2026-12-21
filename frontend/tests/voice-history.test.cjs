const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('typescript');
const source = fs.readFileSync(require('node:path').join(__dirname, '../lib/voice-history.ts'), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText;
const mod = { exports: {} };
new Function('exports', 'require', 'module', compiled)(mod.exports, require, mod);
const { replayableHistory } = mod.exports;

test('replays spoken turns using transcripts, preserving order and exact text', () => {
  const result = replayableHistory([
    { type: 'message', itemId: 'u', role: 'user', content: [{ type: 'input_audio', transcript: 'Compare the second row.' }] },
    { type: 'message', itemId: 'a', role: 'assistant', content: [{ type: 'output_audio', transcript: 'Revenue is $42,000.', audio: 'bytes' }] },
  ]);
  assert.deepEqual(result.map(x => x.content), [[{ type: 'input_text', text: 'Compare the second row.' }], [{ type: 'output_text', text: 'Revenue is $42,000.' }]]);
  assert.deepEqual(result.map(x => x.itemId), ['u', 'a']);
});

test('retains tool results as data without replaying tool execution', () => {
  const tool = { type: 'function_call', itemId: 't', name: 'send_message', output: 'sent', arguments: '{}' };
  const result = replayableHistory([tool]);
  assert.equal(result[0].type, 'message');
  assert.match(result[0].content[0].text, /do not execute again/);
  assert.ok(result[0].content[0].text.includes(JSON.stringify(tool)));
});

test('empty conversations and audio without transcripts produce no invalid items', () => {
  assert.deepEqual(replayableHistory([]), []);
  assert.deepEqual(replayableHistory([{ type: 'message', itemId: 'u', role: 'user', content: [{ type: 'input_audio' }] }]), []);
});

test('repeated reconnects preserve replayed content', () => {
  const once = replayableHistory([{ type: 'function_call', itemId: 't', output: '42' }]);
  assert.deepEqual(replayableHistory(once), once);
});
