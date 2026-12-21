const assert = require('node:assert/strict');
const { test } = require('node:test');
const { readFileSync } = require('node:fs');
const ts = require('typescript');
const vm = require('node:vm');
const path = require('node:path');

const moduleExports = {};
const filename = path.resolve(__dirname, '../lib/canvas-story.ts');
vm.runInNewContext(ts.transpileModule(readFileSync(filename, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS },
}).outputText, { exports: moduleExports, Set });

function view() {
  return {
    kind: 'comparison', title: 'Yield story',
    story: {
      activeSegmentId: 'baseline', visitedSegmentIds: ['baseline'],
      segments: [
        { id: 'baseline', title: 'Baseline', pauseAfter: true },
        { id: 'gap', title: 'The yield gap' },
        { id: 'drivers', title: 'Why it changed' },
      ],
    },
  };
}

test('story navigation moves without replacing the canvas and records visits', () => {
  const next = moduleExports.moveCanvasStory(view(), 'next');
  assert.equal(next.active.id, 'gap');
  assert.deepEqual(Array.from(next.view.story.visitedSegmentIds), ['baseline', 'gap']);
  assert.equal(next.reachedEnd, false);
});

test('story navigation supports direct title jumps and reports pacing metadata', () => {
  const first = moduleExports.moveCanvasStory(view(), 'Baseline');
  assert.equal(first.active.id, 'baseline');
  assert.equal(first.pauseAfter, true);
  const last = moduleExports.moveCanvasStory(view(), 'last');
  assert.equal(last.active.id, 'drivers');
  assert.equal(last.reachedEnd, true);
});

test('story navigation stays bounded and explains invalid targets', () => {
  assert.equal(moduleExports.moveCanvasStory(view(), 'previous').active.id, 'baseline');
  assert.match(moduleExports.moveCanvasStory(view(), 'unknown').error, /Available segments/);
  assert.match(moduleExports.moveCanvasStory({ kind: 'generic', title: 'Empty' }, 'next').error, /No guided story/);
});
