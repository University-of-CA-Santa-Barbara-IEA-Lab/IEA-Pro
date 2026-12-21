import type { KnowledgeSearchResult } from "./api";
import type { CanvasComponent, CanvasSegment, CanvasView } from "./ui-types";

const WORKSPACE_EVIDENCE_SEGMENT_ID = "workspace-evidence";
const NARRATIVE_COMPONENT_TYPES = new Set<CanvasComponent["type"]>(["markdown", "markdown_text", "table", "timeline", "callout"]);
const LIST_MARKER = /^\s*(?:[-*•]|\d+[.)])\s+/;

function firstSentence(text: string): string {
  return text.match(/^.*?[.!?](?=\s|$)/)?.[0].trim() || text.trim();
}

function framingSentence(body: string | undefined): string | undefined {
  const trimmed = body?.trim();
  if (!trimmed) return undefined;
  const lines = trimmed.split("\n");
  const firstListLine = lines.findIndex(line => LIST_MARKER.test(line));
  const framing = (firstListLine < 0 ? trimmed : lines.slice(0, firstListLine).join(" ")).trim();
  return framing ? firstSentence(framing) : undefined;
}

function keepStoryCallout(component: CanvasComponent): boolean {
  return component.type !== "callout" || Boolean(component.emphasis || component.tone === "good" || component.tone === "warning");
}

function normalizeSegment(segment: CanvasSegment): CanvasSegment {
  const removedCallouts = segment.components?.filter(component => component.type === "callout" && !keepStoryCallout(component)) ?? [];
  const components = segment.components?.filter(keepStoryCallout);
  const componentsPresentTheNarrative = components?.some(component => NARRATIVE_COMPONENT_TYPES.has(component.type)) ?? false;
  const bullets = componentsPresentTheNarrative ? undefined : segment.bullets;
  const retainedNarrative = components?.some(component => component.type === "markdown" || component.type === "markdown_text" || component.type === "table" || component.type === "timeline") ?? false;
  const promotedCallout = !segment.body && !bullets?.length && !retainedNarrative && removedCallouts[0]?.type === "callout"
    ? removedCallouts[0].body
    : undefined;
  const body = framingSentence(segment.body ?? promotedCallout);
  if (components === segment.components && bullets === segment.bullets && body === segment.body) return segment;
  return { ...segment, body, bullets, components: components?.length ? components : undefined };
}

/**
 * Keep one primary textual representation per canvas section. Source-faithful
 * Markdown and semantic narrative components take precedence over generated
 * bullets. Ordinary neutral callouts are flattened into a short story framing
 * sentence; only decisions, warnings, and important statuses retain callout
 * emphasis.
 */
export function normalizeCanvasContent(view: CanvasView): CanvasView {
  const componentsPresentTheNarrative = view.components?.some(component => NARRATIVE_COMPONENT_TYPES.has(component.type)) ?? false;
  const bullets = componentsPresentTheNarrative ? undefined : view.bullets;
  const segments = view.story?.segments.map(normalizeSegment);
  const storyChanged = Boolean(view.story && segments?.some((segment, index) => segment !== view.story?.segments[index]));
  if (bullets === view.bullets && !storyChanged) return view;
  return {
    ...view,
    bullets,
    story: view.story && segments ? { ...view.story, segments } : view.story,
  };
}

/**
 * Workspace search results are presentation evidence, so they always render in
 * story mode. The agent can still author a richer multi-segment story; this is
 * only the reliable one-segment fallback when it omits `story`.
 */
export function ensureWorkspaceEvidenceStory(view: CanvasView, required: boolean): CanvasView {
  if (!required || view.story) return view;

  return {
    ...view,
    story: {
      purpose: "Present the workspace evidence relevant to the current question.",
      segments: [{
        id: WORKSPACE_EVIDENCE_SEGMENT_ID,
        title: view.title,
        subtitle: view.subtitle,
        cards: view.cards,
        bullets: view.bullets,
        components: view.components,
        map: view.map,
      }],
      activeSegmentId: WORKSPACE_EVIDENCE_SEGMENT_ID,
      visitedSegmentIds: [WORKSPACE_EVIDENCE_SEGMENT_ID],
    },
  };
}

function fileId(component: CanvasComponent): string | undefined {
  return component.type === "plotly" || component.type === "image" || component.type === "markdown"
    ? component.fileId
    : undefined;
}

function manifestComponent(
  result: KnowledgeSearchResult,
  item: NonNullable<KnowledgeSearchResult["presentation"]>["items"][number],
  index: number,
  existing?: CanvasComponent,
): CanvasComponent {
  const id = existing?.id ?? `${result.segment_id}-${item.role}-${index + 1}`;
  const sourceIds = [...new Set([
    ...(existing && "sourceIds" in existing ? existing.sourceIds ?? [] : []),
    `file:${item.file_id}`,
  ])];

  if (item.file_kind === "plotly") {
    return {
      id,
      type: "plotly",
      title: existing?.type === "plotly" ? existing.title : item.chart_title || result.title,
      fileId: item.file_id,
      span: item.span,
      sourceIds,
    };
  }
  if (item.file_kind === "image") {
    return {
      id,
      type: "image",
      title: existing?.type === "image" ? existing.title : item.chart_title || result.title,
      fileId: item.file_id,
      span: item.span,
      alt: existing?.type === "image" ? existing.alt : item.chart_title || result.title,
      sourceIds,
    };
  }
  return {
    id,
    type: "markdown",
    title: existing?.type === "markdown" ? existing.title : undefined,
    fileId: item.file_id,
    span: item.span,
    sourceIds,
  };
}

function completeComponents(
  components: CanvasComponent[] | undefined,
  resultsByFileId: Map<string, KnowledgeSearchResult>,
): CanvasComponent[] | undefined {
  if (!components?.length) return components;
  const inserted = new Set<string>();
  const completed: CanvasComponent[] = [];

  for (const component of components) {
    const componentFileId = fileId(component);
    const result = componentFileId ? resultsByFileId.get(componentFileId) : undefined;
    if (!result?.presentation) {
      completed.push(component);
      continue;
    }
    if (inserted.has(result.segment_path)) continue;

    inserted.add(result.segment_path);
    for (const [index, item] of result.presentation.items.entries()) {
      const authored = components.find(candidate => fileId(candidate) === item.file_id);
      completed.push(manifestComponent(result, item, index, authored));
    }
  }
  return completed;
}

/**
 * If the agent selects any file from a retrieved prepared segment, enforce that
 * segment's complete presentation manifest. This preserves author-defined file
 * order and prevents a narrative or chart from being detached from its sibling.
 */
export function completeWorkspacePresentations(
  view: CanvasView,
  results: KnowledgeSearchResult[],
): CanvasView {
  const resultsByFileId = new Map<string, KnowledgeSearchResult>();
  for (const result of results) {
    if (!result.presentation) continue;
    for (const item of result.presentation.items) resultsByFileId.set(item.file_id, result);
  }
  if (!resultsByFileId.size) return view;

  return {
    ...view,
    components: completeComponents(view.components, resultsByFileId),
    story: view.story ? {
      ...view.story,
      segments: view.story.segments.map(segment => ({
        ...segment,
        components: completeComponents(segment.components, resultsByFileId),
      })),
    } : undefined,
  };
}
