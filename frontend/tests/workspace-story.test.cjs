const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const ts = require("typescript");
const vm = require("node:vm");
const path = require("node:path");

const moduleExports = {};
const filename = path.resolve(__dirname, "../lib/workspace-story.ts");
vm.runInNewContext(ts.transpileModule(readFileSync(filename, "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, { exports: moduleExports });

test("workspace evidence falls back to a one-segment guided story", () => {
  const view = {
    kind: "analysis",
    title: "Test-program impact on yield",
    subtitle: "Project A",
    bullets: ["REV007 improved yield"],
    components: [{ id: "result", type: "callout", title: "Result", body: "Positive impact" }],
  };
  const result = moduleExports.ensureWorkspaceEvidenceStory(view, true);

  assert.equal(result.story.segments.length, 1);
  assert.equal(result.story.activeSegmentId, "workspace-evidence");
  assert.equal(result.story.segments[0].title, view.title);
  assert.deepEqual(Array.from(result.story.segments[0].bullets), view.bullets);
  assert.equal(result.story.segments[0].components[0].id, "result");
});

test("narrative components take precedence over duplicate bullets", () => {
  const view = {
    kind: "analysis",
    title: "Root cause",
    bullets: ["The process window narrowed"],
    components: [{ id: "finding", type: "callout", title: "Finding", body: "The process window narrowed" }],
    story: {
      activeSegmentId: "cause",
      visitedSegmentIds: ["cause"],
      segments: [{
        id: "cause",
        title: "Cause",
        body: "Summary\n- The process window narrowed",
        bullets: ["The process window narrowed"],
        components: [{ id: "source", type: "markdown", fileId: "finding.md" }],
      }],
    },
  };

  const result = moduleExports.normalizeCanvasContent(view);
  assert.equal(result.bullets, undefined);
  assert.equal(result.story.segments[0].bullets, undefined);
  assert.equal(result.story.segments[0].body, "Summary");
});

test("visual components may retain distinct interpretive bullets", () => {
  const view = {
    kind: "analysis",
    title: "Trend",
    bullets: ["The inflection begins in May"],
    components: [{ id: "trend", type: "plotly", title: "Yield trend", fileId: "trend.json" }],
  };

  assert.equal(moduleExports.normalizeCanvasContent(view), view);
});

test("ordinary story callouts flatten into framing text", () => {
  const view = {
    kind: "analysis",
    title: "Trend",
    story: {
      activeSegmentId: "trend",
      visitedSegmentIds: ["trend"],
      segments: [{
        id: "trend",
        title: "Yield declined after May",
        components: [{ id: "interpretation", type: "callout", title: "Interpretation", body: "The decline begins after the process change. A second sentence is omitted.", tone: "neutral" }],
      }],
    },
  };

  const segment = moduleExports.normalizeCanvasContent(view).story.segments[0];
  assert.equal(segment.body, "The decline begins after the process change.");
  assert.equal(segment.components, undefined);
});

test("warning and decision callouts retain emphasis", () => {
  const warning = { id: "risk", type: "callout", title: "Release threshold missed", body: "Yield is below the release threshold.", tone: "warning" };
  const decision = { id: "decision", type: "callout", title: "Hold the release", body: "Validation is incomplete.", tone: "neutral", emphasis: "decision" };
  const view = {
    kind: "analysis",
    title: "Release review",
    story: {
      activeSegmentId: "review",
      visitedSegmentIds: ["review"],
      segments: [{ id: "review", title: "Release review", components: [warning, decision] }],
    },
  };

  const components = moduleExports.normalizeCanvasContent(view).story.segments[0].components;
  assert.deepEqual(Array.from(components, component => component.id), ["risk", "decision"]);
});

test("authored stories and non-workspace canvases are unchanged", () => {
  const authored = {
    kind: "analysis", title: "Authored", story: {
      activeSegmentId: "first", visitedSegmentIds: ["first"],
      segments: [{ id: "first", title: "First" }, { id: "second", title: "Second" }],
    },
  };
  assert.equal(moduleExports.ensureWorkspaceEvidenceStory(authored, true), authored);

  const regular = { kind: "generic", title: "Regular canvas" };
  assert.equal(moduleExports.ensureWorkspaceEvidenceStory(regular, false), regular);
});

test("a selected prepared narrative is completed with its manifest chart", () => {
  const markdownId = "library-finding-6-markdown";
  const chartId = "library-finding-6-chart";
  const view = {
    kind: "analysis",
    title: "Project A yield",
    story: {
      activeSegmentId: "bkm-yield-gap",
      visitedSegmentIds: ["bkm-yield-gap"],
      segments: [{
        id: "bkm-yield-gap",
        title: "Where the yield loss comes from",
        components: [{ id: "narrative", type: "markdown", fileId: markdownId, span: 12 }],
      }],
    },
  };
  const results = [{
    collection: "Project A",
    segment_id: "project-a-finding-6",
    segment_path: "Project A/bkm_analysis/finding_6",
    title: "Finding 6",
    presentation: { version: 1, items: [
      { file_id: markdownId, relative_path: "finding_6.md", filename: "finding_6.md", file_kind: "document", role: "narrative", span: 12 },
      { file_id: chartId, relative_path: "06-bkm-yield-comparison.plotly.json", filename: "06-bkm-yield-comparison.plotly.json", file_kind: "plotly", chart_title: "BKM yield comparison", role: "chart", span: 12 },
    ] },
  }];

  const result = moduleExports.completeWorkspacePresentations(view, results);
  const components = result.story.segments[0].components;
  assert.deepEqual(Array.from(components, component => component.type), ["markdown", "plotly"]);
  assert.deepEqual(Array.from(components, component => component.fileId), [markdownId, chartId]);
  assert.equal(components[0].id, "narrative");
  assert.equal(components[1].title, "BKM yield comparison");
});

test("complete authored manifests are not duplicated", () => {
  const markdownId = "markdown";
  const chartId = "chart";
  const view = { kind: "analysis", title: "Complete", components: [
    { id: "copy", type: "markdown", fileId: markdownId },
    { id: "visual", type: "plotly", title: "Authored title", fileId: chartId },
  ] };
  const results = [{
    segment_id: "finding", segment_path: "finding", title: "Finding",
    presentation: { version: 1, items: [
      { file_id: markdownId, file_kind: "document", role: "narrative", span: 5 },
      { file_id: chartId, file_kind: "plotly", role: "chart", span: 7 },
    ] },
  }];

  const components = moduleExports.completeWorkspacePresentations(view, results).components;
  assert.equal(components.length, 2);
  assert.equal(components[1].id, "visual");
  assert.equal(components[1].title, "Authored title");
  assert.equal(components[1].span, 7);
});
