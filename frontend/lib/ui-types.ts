import type { RealtimeSession } from "@openai/agents/realtime";

export type SourceRef = {
  id: string;
  kind: "file" | "gmail" | "web" | "mcp" | "other";
  title: string;
  detail?: string;
  url?: string;
};

export type CanvasCard = {
  id: string;
  eyebrow?: string;
  title: string;
  body?: string;
  metric?: string;
  meta?: string;
  interactive?: boolean;
  actionHint?: string;
  sourceIds?: string[];
};

export type MetricComponent = {
  id: string;
  type: "metric";
  label: string;
  value: string;
  detail?: string;
  trend?: "up" | "down" | "flat";
  sourceIds?: string[];
};

export type TableComponent = {
  id: string;
  type: "table";
  title?: string;
  columns: string[];
  rows: string[][];
  sourceIds?: string[];
};

export type TimelineComponent = {
  id: string;
  type: "timeline";
  title?: string;
  items: Array<{ label: string; title: string; detail?: string }>;
  sourceIds?: string[];
};

export type CalloutComponent = {
  id: string;
  type: "callout";
  title: string;
  body: string;
  tone?: "neutral" | "good" | "warning";
  emphasis?: "decision" | "status" | "warning";
  sourceIds?: string[];
};

export type CodeComponent = {
  id: string;
  type: "code";
  title?: string;
  language?: string;
  code: string;
};

export type PlotlyComponent = {
  id: string;
  type: "plotly";
  title: string;
  fileId: string;
  span?: number;
  sourceIds?: string[];
};

export type ImageComponent = {
  id: string;
  type: "image";
  title: string;
  fileId: string;
  span?: number;
  alt?: string;
  sourceIds?: string[];
};

export type MarkdownComponent = {
  id: string;
  type: "markdown";
  title?: string;
  fileId: string;
  span?: number;
  sourceIds?: string[];
};

export type MarkdownTextComponent = {
  id: string;
  type: "markdown_text";
  title?: string;
  content: string;
  sourceIds?: string[];
};

export type DownloadComponent = {
  id: string;
  type: "download";
  title: string;
  filename: string;
  url: string;
  span?: number;
};

export type CanvasComponent = PlotlyComponent | ImageComponent | MarkdownComponent | MarkdownTextComponent | DownloadComponent | MetricComponent | TableComponent | TimelineComponent | CalloutComponent | CodeComponent;

export type CanvasSuggestion = {
  title: string;
  reason: string;
  prompt: string;
};

export type PresentationProfile = {
  id: string;
  label: string;
  audience?: string;
  reason?: string;
};

export type CanvasSegment = {
  id: string;
  title: string;
  subtitle?: string;
  body?: string;
  cards?: CanvasCard[];
  bullets?: string[];
  components?: CanvasComponent[];
  map?: {
    embedUrl?: string;
    center?: { latitude?: number; longitude?: number };
  };
  pauseAfter?: boolean;
};

export type CanvasStory = {
  profile?: string;
  audience?: string;
  purpose?: string;
  unresolvedQuestion?: string;
  segments: CanvasSegment[];
  activeSegmentId: string;
  visitedSegmentIds: string[];
  suggestedNext?: CanvasSuggestion;
};

export type CanvasView = {
  id?: string;
  kind: "welcome" | "briefing" | "places" | "gmail" | "documents" | "comparison" | "analysis" | "generic";
  title: string;
  subtitle?: string;
  cards?: CanvasCard[];
  bullets?: string[];
  components?: CanvasComponent[];
  query?: string;
  source?: string;
  sources?: SourceRef[];
  map?: {
    embedUrl?: string;
    center?: { latitude?: number; longitude?: number };
  };
  story?: CanvasStory;
};

export type ScreenContext = {
  presentationProfile?: PresentationProfile;
  canvas: CanvasView;
  currentView: {
    kind: CanvasView["kind"];
    title: string;
    subtitle?: string;
    visibleCards: Array<{
      id: string;
      title: string;
      eyebrow?: string;
      metric?: string;
      sourceIds?: string[];
    }>;
    visibleComponents: Array<{ id: string; type: CanvasComponent["type"]; label: string; fileId?: string }>;
    visibleSources: Array<{ id: string; title: string; kind: string; detail?: string }>;
    story?: {
      audience?: string;
      purpose?: string;
      unresolvedQuestion?: string;
      activeSegmentId: string;
      activeSegmentNumber: number;
      segmentCount: number;
      segments: Array<{ id: string; title: string; visited: boolean; pauseAfter: boolean }>;
      suggestedNext?: CanvasSuggestion;
    };
  };
  selectedCardId?: string;
  selectedCardTitle?: string;
  historyDepth: number;
  sections?: Array<{ id: string; title: string; inViewport: boolean }>;
};

export type PendingApproval = {
  id: string;
  toolName: string;
  summary: string;
  arguments?: unknown;
  approvalItem: Parameters<RealtimeSession["approve"]>[0];
};
