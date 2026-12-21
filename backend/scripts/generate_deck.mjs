import fs from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { Presentation, PresentationFile } from "@oai/artifact-tool";

const [specPath, outputPath] = process.argv.slice(2);
if (!specPath || !outputPath) throw new Error("Usage: generate_deck.mjs spec.json output.pptx");
const spec = JSON.parse(await fs.readFile(specPath, "utf8"));
const skillDir = process.env.PRESENTATION_SKILL_DIR;
const pythonExecutable = process.env.RUNTIME_PYTHON;
if (!skillDir || !pythonExecutable) throw new Error("Presentation validation runtime is not configured");
const { finalizePresentation, makeNativeBulletParagraphs } = await import(
  pathToFileURL(path.join(skillDir, "container_tools/artifact_tool_utils.mjs")).href
);
const presentation = Presentation.create({ slideSize: { width: 1280, height: 720 } });
const FONT = "Aptos";
const COLORS = { navy: "#142735", blue: "#285E8E", cyan: "#0891B2", red: "#C2413B", ink: "#243746", muted: "#607480", grid: "#DCE5EA", paper: "#F7F4EE" };
const PALETTE = [COLORS.blue, COLORS.cyan, "#7E6AA2", "#D17A45", "#4F7C5B", COLORS.red];

function textbox(slide, text, position, style = {}) {
  const shape = slide.shapes.add({ geometry: "textbox", position, fill: "none", line: { fill: "none", width: 0 } });
  shape.text = text;
  shape.text.style = { typeface: FONT, color: COLORS.ink, fontSize: 24, autoFit: "shrinkText", ...style };
  return shape;
}

function cleanLine(line) {
  return line.replace(/^#{1,6}\s+/, "").replace(/\*\*/g, "").replace(/`/g, "").replace(/\s*→\s*/g, " to ").trim();
}

function narrative(markdown) {
  const summary = [];
  const bullets = [];
  for (const raw of String(markdown || "").split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || /^#\s+/.test(line)) continue;
    const bullet = line.match(/^[-*]\s+(.+)/);
    if (bullet) bullets.push(cleanLine(bullet[1]));
    else if (!/^#{2,6}\s+/.test(line)) summary.push(cleanLine(line));
  }
  return { summary: summary.join("\n"), bullets };
}

function addNarrative(slide, content, position, fontSize) {
  const hasSummary = Boolean(content.summary);
  const hasBullets = content.bullets.length > 0;
  if (!hasSummary && !hasBullets) return;
  if (hasSummary) {
    const summaryHeight = hasBullets ? Math.min(150, position.height * 0.34) : position.height;
    textbox(slide, content.summary, { ...position, height: summaryHeight }, {
      fontSize, color: COLORS.ink, autoFit: "shrinkText",
    });
  }
  if (hasBullets) {
    const top = position.top + (hasSummary ? Math.min(165, position.height * 0.38) : 0);
    const shape = slide.shapes.add({
      geometry: "textbox",
      position: { ...position, top, height: Math.max(80, position.height - (top - position.top)) },
      fill: "none",
      line: { fill: "none", width: 0 },
    });
    shape.text = makeNativeBulletParagraphs(content.bullets, {
      marginLeftPoints: 18, hangingPoints: 9, spaceAfterPoints: 8,
    });
    shape.text.style = { typeface: FONT, color: COLORS.ink, fontSize, autoFit: "shrinkText" };
  }
}

function cleanTitle(value) {
  return String(value || "").replace(/<br\s*\/?>/gi, " ").replace(/<[^>]+>/g, "").replace(/&amp;/g, "&").trim();
}

function chartGroups(figure) {
  const traces = Array.isArray(figure?.data) ? figure.data : [];
  const groups = new Map();
  for (const trace of traces) {
    const key = `${trace.xaxis || "x"}:${trace.yaxis || "y"}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(trace);
  }
  return [...groups.values()].filter(group => group.some(trace => ["bar", "scatter", "box"].includes(trace.type || "scatter")));
}

function numeric(values) {
  return Array.isArray(values) && values.every(value => typeof value === "number" && Number.isFinite(value));
}

function excelNumbers(values) {
  // Excel preserves at most 15 significant digits. Plotly JSON may contain
  // longer floating-point expansions that the PPTX workbook validator rejects.
  return Array.isArray(values)
    ? values.map(value => typeof value === "number" && Number.isFinite(value)
      ? Number.parseFloat(value.toPrecision(15))
      : value)
    : values;
}

function addNativeChart(slide, figure, traces, position) {
  const title = cleanTitle(figure?.layout?.title?.text || figure?.layout?.title || "Evidence chart");
  const bars = traces.filter(trace => trace.type === "bar");
  const scatter = traces.filter(trace => (trace.type || "scatter") === "scatter" && numeric(trace.y));
  const lineCandidates = scatter.filter(trace => String(trace.mode || "lines").includes("lines"));
  const preferredLines = lineCandidates.length ? lineCandidates : scatter;
  const expectedLength = preferredLines[0]?.y?.length;
  const lines = preferredLines.filter(trace => trace.y.length === expectedLength && (!Array.isArray(trace.x) || trace.x.length === expectedLength));
  let chart;
  if (bars.length) {
    const horizontal = bars.some(trace => trace.orientation === "h");
    const categories = horizontal ? bars[0].y : bars[0].x;
    const series = bars.map((trace, index) => ({
      name: trace.name || `Series ${index + 1}`,
      values: excelNumbers(horizontal ? trace.x : trace.y),
      fill: typeof trace.marker?.color === "string" ? trace.marker.color : PALETTE[index % PALETTE.length],
    })).filter(item => numeric(item.values));
    chart = slide.charts.add("bar", {
      position, title, titleTextStyle: { typeface: FONT, fontSize: 15, bold: true, fill: COLORS.navy }, categories: (categories || []).map(String), series,
      barOptions: { direction: horizontal ? "bar" : "column", grouping: bars.length > 1 ? "clustered" : "clustered", gapWidth: 42 },
      hasLegend: series.length > 1,
      legend: { position: "bottom", overlay: false, textStyle: { typeface: FONT, fontSize: 12, fill: COLORS.muted } },
      xAxis: { textStyle: { typeface: FONT, fontSize: 12, fill: COLORS.muted }, majorGridlines: { style: "solid", fill: COLORS.grid, width: 1 } },
      yAxis: { textStyle: { typeface: FONT, fontSize: 12, fill: COLORS.muted }, majorGridlines: { style: "solid", fill: COLORS.grid, width: 1 } },
      dataLabels: series.length <= 2 ? { showValue: true, position: horizontal ? "outEnd" : "outEnd", textStyle: { typeface: FONT, fontSize: 11, fill: COLORS.ink } } : undefined,
      chartFill: "#FFFFFF", chartLine: { fill: "#FFFFFF", width: 0 }, plotAreaFill: "#FFFFFF",
    });
  } else if (lines.length) {
    const categories = lines[0].x || lines[0].y.map((_, index) => String(index + 1));
    const series = lines.map((trace, index) => ({
      name: trace.name || `Series ${index + 1}`, values: excelNumbers(trace.y),
      line: { style: "solid", fill: trace.line?.color || PALETTE[index % PALETTE.length], width: 3 },
      marker: { symbol: trace.marker?.symbol === "diamond" ? "diamond" : "circle", size: 7 },
    }));
    chart = slide.charts.add("line", {
      position, title, titleTextStyle: { typeface: FONT, fontSize: 15, bold: true, fill: COLORS.navy }, categories: categories.map(String), series,
      hasLegend: series.length > 1,
      legend: { position: "bottom", overlay: false, textStyle: { typeface: FONT, fontSize: 12, fill: COLORS.muted } },
      xAxis: { textStyle: { typeface: FONT, fontSize: 12, fill: COLORS.muted }, majorGridlines: null },
      yAxis: { textStyle: { typeface: FONT, fontSize: 12, fill: COLORS.muted }, majorGridlines: { style: "solid", fill: COLORS.grid, width: 1 } },
      dataLabels: series.length === 1 ? { showValue: true, position: "outEnd", textStyle: { typeface: FONT, fontSize: 11, fill: COLORS.ink } } : undefined,
      chartFill: "#FFFFFF", chartLine: { fill: "#FFFFFF", width: 0 }, plotAreaFill: "#FFFFFF",
    });
  }
  return chart;
}

async function addExistingChartImage(slide, chartSpec, position) {
  const imageBytes = await fs.readFile(chartSpec.imagePath);
  slide.images.add({
    blob: imageBytes,
    contentType: chartSpec.imagePath.toLowerCase().endsWith(".png") ? "image/png" : "image/jpeg",
    alt: chartSpec.title || "Existing workspace chart",
    fit: "contain",
    position,
  });
}

function addHeader(slide, title, page) {
  slide.background.fill = "#FFFFFF";
  const fontSize = title.length > 90 ? 28 : title.length > 65 ? 31 : 34;
  textbox(slide, title, { left: 68, top: 30, width: 1090, height: 88 }, { fontSize, bold: true, color: COLORS.navy, autoFit: "shrinkText" });
  textbox(slide, String(page).padStart(2, "0"), { left: 1180, top: 48, width: 48, height: 30 }, { fontSize: 15, bold: true, color: COLORS.cyan, alignment: "right", autoFit: "none" });
}

const cover = presentation.slides.add();
cover.background.fill = COLORS.paper;
textbox(cover, spec.title, { left: 82, top: 210, width: 1070, height: 150 }, { fontSize: 54, bold: true, color: COLORS.navy, autoFit: "shrinkText" });
textbox(cover, spec.subtitle || "Prepared from workspace evidence", { left: 86, top: 382, width: 900, height: 54 }, { fontSize: 24, color: COLORS.blue, autoFit: "shrinkText" });
if (spec.audience) textbox(cover, `Prepared for ${spec.audience}`, { left: 86, top: 454, width: 700, height: 38 }, { fontSize: 17, color: COLORS.muted, autoFit: "shrinkText" });
cover.speakerNotes.textFrame.setText("Generated on demand from the workspace presentation library.");

let page = 2;
for (const segment of spec.segments || []) {
  const charts = (segment.charts || []).flatMap(item => item.kind === "image"
    ? [item]
    : chartGroups(item.figure).map(group => ({ ...item, group })));
  const body = narrative(segment.markdown);
  if (!charts.length) {
    const slide = presentation.slides.add();
    addHeader(slide, segment.title, page++);
    addNarrative(slide, body, { left: 94, top: 145, width: 1070, height: 470 }, 25);
    slide.speakerNotes.textFrame.setText(`Workspace sources:\n${(segment.sources || []).join("\n")}`);
    continue;
  }
  for (const [chartIndex, chartSpec] of charts.entries()) {
    const slide = presentation.slides.add();
    const title = chartIndex
      ? `${segment.title.split(/\s+-\s+/, 1)[0]} — additional evidence`
      : segment.title;
    addHeader(slide, title, page++);
    if (chartIndex === 0 && (body.summary || body.bullets.length)) {
      addNarrative(slide, body, { left: 68, top: 138, width: 340, height: 500 }, 19);
      if (chartSpec.kind === "image") await addExistingChartImage(slide, chartSpec, { left: 430, top: 128, width: 790, height: 515 });
      else addNativeChart(slide, chartSpec.figure, chartSpec.group, { left: 430, top: 128, width: 790, height: 515 });
    } else {
      if (chartSpec.kind === "image") await addExistingChartImage(slide, chartSpec, { left: 82, top: 128, width: 1120, height: 520 });
      else addNativeChart(slide, chartSpec.figure, chartSpec.group, { left: 82, top: 128, width: 1120, height: 520 });
    }
    slide.speakerNotes.textFrame.setText(`Workspace sources:\n${(segment.sources || []).join("\n")}`);
  }
}

const candidatePath = path.join(path.dirname(outputPath), "deck.candidate.pptx");
await (await PresentationFile.exportPptx(presentation)).save(candidatePath);
const receiptDir = path.join(path.dirname(path.dirname(outputPath)), "private");
await fs.mkdir(receiptDir, { recursive: true });
const validation = await finalizePresentation({
  workspaceDir: path.dirname(path.dirname(outputPath)),
  candidatePath,
  finalPath: outputPath,
  pythonExecutable,
  integrityValidatorPath: path.join(skillDir, "container_tools/inspect_presentation_package_integrity.py"),
  layoutValidatorPath: path.join(skillDir, "container_tools/inspect_presentation_layout_geometry.py"),
  layoutArgs: ["--expected-slide-size-emu", "12192000,6858000", "--validate-bullet-geometry", "--validate-heading-fit"],
  requiredNativeTableOwnerSlides: [],
  requiredNativeChartOwnerSlides: [],
  materializeLiteralChartWorkbooks: true,
  fontPolicy: { basis: "design", families: [FONT] },
  verifyArtifactToolImport: true,
  receiptPath: path.join(receiptDir, "deck.validation.json"),
});
process.stdout.write(JSON.stringify({
  slideCount: page - 1,
  fontFamily: FONT,
  validated: true,
  chartWorkbooksMaterialized: validation?.chartDataPackaging?.convertedChartCount || 0,
}));
