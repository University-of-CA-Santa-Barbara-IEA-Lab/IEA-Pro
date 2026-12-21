const assert = require('node:assert/strict');
const { test } = require('node:test');
const { readFileSync } = require('node:fs');
const ts = require('typescript');
const vm = require('node:vm');
const path = require('node:path');

function setup(layout, height = 800, pageHeight = 2600) {
  const window = { innerHeight: height, scrollY: 0, scrollBy({ top }) {
    this.scrollY = Math.max(0, Math.min(pageHeight - height, this.scrollY + top));
  } };
  const sections = layout.map(([id, top, bottom]) => ({
    dataset: { canvasSection: id, sectionTitle: id },
    getBoundingClientRect: () => ({ top: top - window.scrollY, bottom: bottom - window.scrollY }),
    scrollIntoView() { window.scrollY = Math.max(0, Math.min(pageHeight - height, top - 90)); },
  }));
  const exports = {};
  const filename = path.resolve(__dirname, '../lib/canvas-navigation.ts');
  vm.runInNewContext(ts.transpileModule(readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS },
  }).outputText, { exports, window, document: {
    querySelectorAll: () => sections, documentElement: { scrollHeight: pageHeight },
  } });
  let current = 'overview';
  return { window, move(target) {
    const result = exports.focusCanvasSection(target, current);
    if (result.focused) current = result.focused;
    return result;
  } };
}

test('next advances through sections even when cards share a row', () => {
  const t = setup([['overview', 90, 240], ['a', 280, 480], ['b', 280, 480], ['c', 520, 720]]);
  assert.equal(t.move('next').focused, 'a');
  assert.equal(t.move('next').focused, 'b');
  assert.equal(t.move('next').focused, 'c');
  assert.equal(t.move('previous').focused, 'b');
  assert.equal(t.move('top').focused, 'overview');
});

test('oversized sections reveal remaining content before moving on', () => {
  const t = setup([['overview', 90, 240], ['long', 280, 1580], ['last', 1620, 1900]]);
  t.move('long');
  assert.equal(t.move('next').continued, true);
  assert.equal(t.move('next').continued, true);
  assert.equal(t.move('next').focused, 'last');
});

test('unknown sections do not move the view, and end-of-page navigation terminates', () => {
  const t = setup([['overview', 90, 240], ['long', 280, 1580], ['last', 1620, 1900]], 800, 2000);
  assert.ok(t.move('missing').error);
  assert.equal(t.window.scrollY, 0);
  t.move('long'); t.move('next'); t.move('next');
  assert.equal(t.move('next').focused, 'last');
  assert.equal(t.move('next').focused, 'last');
});
