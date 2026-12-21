const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(isFormData ? {} : { "Content-Type": "application/json" }),
      ...(init?.headers ?? {}),
    },
  });
  if (!response.ok) {
    const body = await response.text();
    throw new Error(`${response.status} ${response.statusText}: ${body}`);
  }
  return response.json() as Promise<T>;
}

export function backendUrl(path: string): string {
  return `${API_BASE}${path}`;
}

export type MCPToolInfo = {
  server: string;
  name: string;
  description?: string;
  input_schema?: Record<string, unknown>;
  requires_approval?: boolean;
};

export type MemoryItem = {
  id: number;
  scope: "workspace" | "session";
  kind: string;
  content: string;
  importance: number;
  created_at: string;
};

export type GmailMessageSummary = {
  id: string;
  thread_id: string;
  from: string;
  to: string;
  cc?: string;
  subject: string;
  date: string;
  snippet: string;
};

export type GmailRecipientCandidate = {
  source?: "saved_contact";
  match_type?: "exact" | "partial";
  name: string;
  email: string;
  count: number;
  latest_date?: string;
  examples: Array<{ message_id: string; subject: string; date: string; source: string }>;
};

export type GmailRecipientResolveResult = {
  ambiguous: boolean;
  query: string;
  matches: GmailRecipientCandidate[];
};

export type WorkspaceFile = {
  relative_path: string;
  project: string;
  solution: string;
  file_kind: "document" | "plotly" | "image" | "presentation";
  chart_title: string;
  id: string;
  workspace_id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  chunk_count: number;
  index_status: "pending" | "ready" | "failed";
  index_error: string;
  created_at: string;
};

export type GeneratedChart = WorkspaceFile & {
  generated: true;
  source_file_id: string;
  source_chart_file_id: string;
  analysis: string;
  container_id: string;
};

export type WorkspaceFolder = {
  workspace_id: string;
  path: string;
  created_at: string;
};

export type WorkspaceInstruction = {
  workspace_id: string;
  folder_path: string;
  content: string;
  enabled: number | boolean;
  updated_at: string;
};

export type BriefingGuidance = {
  folder_path: string;
  instruction: WorkspaceInstruction | null;
  effective: WorkspaceInstruction[];
};

export type KnowledgeSearchResult = {
  collection: string;
  source_type: "project" | "paper" | "tutorial" | "upload";
  segment_id: string;
  segment_path: string;
  title: string;
  role?: "context" | "profile" | "evidence";
  graph_node?: { id?: string; path?: string; kind?: string; topic?: string; story_group?: string; story_order?: number };
  graph_edges?: Array<{
    from: string;
    to: string;
    relation: string;
    reason?: string;
    from_path: string;
    to_path: string;
  }>;
  file_id: string;
  filename: string;
  source_label: string;
  text: string;
  score: number;
  presentation?: {
    version: 1;
    items: Array<{
      file_id: string;
      relative_path: string;
      filename: string;
      file_kind: "document" | "plotly" | "image";
      chart_title?: string;
      role: "narrative" | "chart" | "supporting";
      span: number;
    }>;
  } | null;
  presentation_error?: string;
  files: Array<{
    id: string;
    relative_path: string;
    filename: string;
    file_kind: "document" | "plotly" | "image";
    chart_title?: string;
    mime_type?: string;
  }>;
  sources: Array<{
    id: string;
    kind: "file";
    title: string;
    detail: string;
  }>;
  source: {
    id: string;
    kind: "file";
    title: string;
    detail: string;
  };
};

export type WebSearchResult = {
  answer: string;
  sources: Array<{ id: string; kind: "web"; title: string; detail?: string; url?: string }>;
  raw_id?: string;
};

export type PlaceResult = {
  id?: string;
  name: string;
  address?: string;
  latitude?: number;
  longitude?: number;
  rating?: number;
  user_rating_count?: number;
  price_level?: string;
  type?: string;
  phone?: string;
  website?: string;
  google_maps_uri?: string;
  open_now?: boolean;
};

export type PlaceSearchResult = {
  query: string;
  places: PlaceResult[];
  map?: {
    embed_url?: string;
    center?: { latitude?: number; longitude?: number };
  };
  sources: Array<{ id: string; kind: "web"; title: string; detail?: string; url?: string }>;
};


export type DeepAnalysisResult = {
  analysis: string;
  sources: Array<{ id: string; kind: "file"; title: string; detail?: string }>;
  source_count: number;
  created_at: string;
  model: string;
};

export type BackgroundJob = {
  id: string;
  workspace_id: string;
  kind: "briefing" | "watch";
  prompt: string;
  cadence_minutes: number;
  enabled: number;
  next_run_at: string;
  last_run_at?: string | null;
  created_at: string;
};

export type AppNotification = {
  id: number;
  workspace_id: string;
  kind: string;
  title: string;
  body: string;
  metadata_json: string;
  is_read: number;
  created_at: string;
};
