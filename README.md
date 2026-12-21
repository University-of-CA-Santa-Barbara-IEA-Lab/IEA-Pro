# Voice Canvas — Realtime Voice + Shared Generative UI

A macOS-friendly full-stack prototype for a **ChatGPT-style voice assistant with a shared dynamic UI**, workspace knowledge, scoped memory, specialist analysis, approval-gated Gmail actions, and plug-in MCP tools.

## What is included

- OpenAI `RealtimeAgent` + `RealtimeSession` in the browser
- WebRTC microphone/speaker path for low-latency voice
- FastAPI backend for secrets, data, Google Workspace, memory, and MCP
- Dynamic semantic canvas (not slide-specific)
- Guided conversational stories that present one agent-authored segment at a time
- Screen awareness: the agent knows the visible cards and current selection
- Canvas history with voice/tool-driven `go_back_ui`
- Click-to-conversation shared context
- Tool progress indicator
- Best-effort stale HTTP/MCP/Gmail cancellation on a new user turn
- Workspace/session separation with persistent SQLite memory
- Drag-and-drop/file-picker knowledge ingestion for PDF, PPTX, DOCX, CSV/JSON, Markdown/text, code, Plotly HTML/JSON, and PNG charts
- Managed semantic retrieval using one OpenAI Vector Store per workspace
- Source/evidence drawer with card-level source references
- Shared Google OAuth with Gmail read/send and approval-gated Calendar events
- On-demand editable PowerPoint generation from prepared workspace evidence
- Deep-analysis specialist agent behind FastAPI
- Native human approval cards for consequential tools
- Rich semantic UI components: metrics, tables, timelines, callouts, and code
- Generic Streamable HTTP MCP gateway with read/action separation

## Architecture

```text
                         ┌──────────────────────────────┐
                         │      Next.js / React         │
                         │                              │
                         │ Voice + shared dynamic UI    │
                         │ screen state + history       │
                         └───────┬───────────┬──────────┘
                                 │           │
                             WebRTC        HTTPS
                                 │           │
                                 ▼           ▼
                       OpenAI Realtime    FastAPI
                       RealtimeAgent      ├─ SQLite memory
                       RealtimeSession    ├─ Google OAuth: Gmail + Calendar APIs
                                         ├─ deep-analysis agent
                                         └─ MCP gateway
                                              ├─ MCP A
                                              ├─ MCP B
                                              └─ ...
```

The OpenAI API key, Google OAuth client secret and refresh token, and MCP credentials stay on the backend.

## macOS prerequisites

```bash
brew install python node
```

Use Python 3.10+ and Node.js 22 or newer. The repository includes an `.nvmrc` file for
`nvm use 22`.

### PowerPoint generation prerequisite

To generate and export PowerPoint decks, install Codex on the computer running the
backend and make sure its compatible primary runtime and Presentations plugin are
available. Each person running the backend locally needs their own Codex environment;
these dependencies are not included in this repository. Installing Codex alone does
not guarantee that the required runtime and plugin are present or compatible.

By default, the backend looks for the runtime and plugin in the current user's Codex
cache directories. If they are located elsewhere, set `ARTIFACT_TOOL_NODE`,
`ARTIFACT_TOOL_NODE_MODULES`, `ARTIFACT_TOOL_PYTHON`, and `PRESENTATION_SKILL_DIR`
in `backend/.env`. See [`docs/DECK_EXPORT.md`](docs/DECK_EXPORT.md) for the required
paths. Without these dependencies, PowerPoint generation is unavailable; displaying
the prepared story library does not require them.

## Configure

```bash
cd openai-voice-canvas-prototype
cp backend/.env.example backend/.env
```

Minimum configuration:

```dotenv
OPENAI_API_KEY=sk-proj-your-key
REALTIME_MODEL=gpt-realtime-2.1
FRONTEND_ORIGIN=http://localhost:3000
MCP_SERVERS_JSON=[]
VISION_MODEL=gpt-5.4-mini
VECTOR_SCORE_THRESHOLD=0.45
VECTOR_SEARCH_CANDIDATES=32
UPLOAD_DIR=./data/uploads
MAX_UPLOAD_MB=25
PAPERS_DIR=../papers
TUTORIALS_DIR=../tutorials
PDF_OCR_ENABLED=true
PDF_OCR_MIN_CHARS=80
PDF_OCR_DPI=160
```

Optional Google Workspace configuration:

```dotenv
GOOGLE_CLIENT_ID=...
GOOGLE_CLIENT_SECRET=...
GOOGLE_REDIRECT_URI=http://localhost:8000/api/gmail/callback
```

See [`docs/GMAIL_SETUP.md`](docs/GMAIL_SETUP.md) for Google Cloud setup.

## Run on Mac

```bash
./run_mac.sh
```

Then open:

```text
http://localhost:3000
```

Allow microphone access when your browser asks.

## Manual run

Backend:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

Frontend:

```bash
nvm use 22
npm install
NEXT_PUBLIC_API_BASE=http://localhost:8000 \
NEXT_PUBLIC_REALTIME_MODEL=gpt-realtime-2.1 \
npm run dev
```

The npm project is rooted at the repository level; its frontend workspace lives in
`frontend/`. Running `npm install`, `npm run dev`, or `npm run build` from the
repository root uses that workspace automatically.

## Prepared story library

The user-facing app treats [`presentation-library`](presentation-library) as a read-only prepared project library, [`papers`](papers) as a read-only research-paper library, and [`tutorials`](tutorials) as a read-only tutorial PDF library. `run_mac.sh` connects them through `CONTENT_LIBRARY_DIR`, `PAPERS_DIR`, and `TUTORIALS_DIR`. All sources share one semantic index while retaining `project`/`paper`/`tutorial` metadata, collection labels, and source citations, so explicit names route directly and comparison questions can retrieve multiple sources.

PDF text is stored with page labels. Pages with too little embedded text use vision OCR automatically, with rendered-page results cached by PDF content hash. `PDF_OCR_ENABLED`, `PDF_OCR_MIN_CHARS`, and `PDF_OCR_DPI` tune that behavior. Search responses return only the relevant paper excerpts and page-level source labels rather than placing an entire paper into the realtime context.

A finding directory is an atomic presentation segment: its narrative and every sibling chart are returned together. `search_workspace_files` semantically retrieves a bounded set of segment seeds from the OpenAI Vector Store, expands through relevant `knowledge_graph.json` edges, and then hydrates only those complete segments. The agent reads the root and selected profile readmes for presentation guidance; filenames and graph edges do not impose presentation order. See [`docs/WORKSPACE_KNOWLEDGE.md`](docs/WORKSPACE_KNOWLEDGE.md).

Presentation profiles are opt-in and identity-driven. Say “Hi, I'm Li—what is happening with yield?” to use Li's concise decision lens, “Hi, I'm Seoyeon—show me what supports that” to use Seoyeon's evidence-review lens, or “Hi, I'm Jennifer—what should we do next?” to use Jennifer's operational lens. The agent updates the visible profile chip, retrieves the evidence with only that person's profile README active, and rebuilds the flow, density, and tone without changing the underlying facts. Without a recognized self-identification or explicit profile request, the presentation remains profile-free.

The backend detects prepared-library file changes while it is running. The next search incrementally reindexes only new or changed evidence segments and removes stale ones. `POST /api/library/reindex` is available when an authoring or deployment workflow needs to prewarm the index immediately.

### Code Interpreter chart regeneration

Prepared Plotly charts can declare an authoritative sibling CSV in `layout.meta.source_file`:

```json
{
  "layout": {
    "meta": {
      "source_file": "01-overall-yield-trend-source.csv"
    }
  }
}
```

When the user asks to filter, recalculate, or regenerate the visible chart, the realtime agent sends the chart file ID and the natural-language request to the backend. The backend resolves only the declared CSV, uploads it together with the original Plotly JSON to OpenAI Code Interpreter, validates the generated Plotly JSON, saves it as a workspace chart, and returns its file ID for immediate canvas display. `CODE_INTERPRETER_MODEL` can override `TEXT_MODEL` for this workflow.

## Shared-screen interaction

Example flow:

1. Introduce yourself as Li, Seoyeon, or Jennifer, or continue without a profile.
2. The agent renders evidence-backed cards and charts while speaking.
3. Click a finding about schedule risk.
4. Ask “Why is this important?”
5. Ask “Find emails about this topic from the last week.”
6. The agent searches connected Gmail and can replace the canvas with email cards.
7. Ask “Go back.”
8. The prior briefing view is restored instantly from UI history.
9. Ask an unrelated restaurant question; the same agent can use an MCP/other tool and change domains without changing conversational agents.

## Core Realtime tools

```text
show_canvas
navigate_story
get_screen_context
go_back_ui

list_workspace_files
search_workspace_files
export_workspace_deck # explicit on-demand PPTX; returned file ID can be attached to Gmail

web_search
search_places        # Google Places + embedded map

remember
recall_memory

gmail_status
search_gmail
read_gmail_message
resolve_gmail_recipient
show_email_draft
create_gmail_draft # approval required
send_gmail_draft   # approval required
send_gmail_message  # approval required

calendar_status
find_calendar_availability
show_calendar_event
create_calendar_event # approval required

deep_analysis

list_mcp_tools
call_mcp_tool        # read path
call_mcp_action      # approval required
```

## MCP configuration

Add Streamable HTTP servers to `backend/.env`:

```dotenv
COMPANY_MCP_TOKEN=secret-token
MCP_SERVERS_JSON=[{"name":"company","url":"https://your-host.example/mcp","headers":{"Authorization":"Bearer ${COMPANY_MCP_TOKEN}"}}]
```

Restart the backend. New integrations become available through the generic MCP catalog without changing the Realtime agent architecture. The catalog marks likely write tools as approval-required. Read calls use `call_mcp_tool`; external mutations use `call_mcp_action` and pause for user approval.

The name-based mutation classifier is a prototype safeguard. In production, define explicit per-server read/write policies and allowlists.

There is no built-in Gmail or Calendar MCP server in this repo. Gmail and Calendar use one workspace-scoped Google OAuth grant and direct provider APIs. A compatible Streamable HTTP MCP server can still be added for alternative integrations:

```dotenv
MCP_SERVERS_JSON=[{"name":"gmail","url":"https://your-gmail-mcp.example/mcp","headers":{"Authorization":"Bearer ${GMAIL_MCP_TOKEN}"}}]
```

Local `stdio` MCP servers are not supported by the current gateway; it only creates `MCPServerStreamableHttp` connections.

## Web search + Maps

General web search uses the OpenAI Responses API web search tool through `/api/web/search`.

Restaurant and local-place requests use Google Places API (New) through `/api/places/search`, and the canvas renders a Google Maps Embed iframe when results include a place id. Enable **Places API (New)** and **Maps Embed API** in Google Cloud, then set:

```dotenv
GOOGLE_MAPS_API_KEY=...
GOOGLE_MAPS_EMBED_API_KEY=...
```

Use separate keys: `GOOGLE_MAPS_API_KEY` is a server key restricted to Places API (New) and the backend's public outbound IP; `GOOGLE_MAPS_EMBED_API_KEY` is a browser key restricted to Maps Embed API and your website referrers. A website-restricted key will fail for backend Places requests. See [Google Maps setup](docs/GOOGLE_MAPS_SETUP.md).

## Memory model

The prototype deliberately separates:

- **Realtime working context** — owned by `RealtimeSession`
- **Workspace memory** — stable facts/preferences/conclusions reusable across conversations
- **Session memory** — discussion-specific facts that should not leak into future conversations
- **UI state/history** — owned by React, exposed semantically through `get_screen_context`
- **External credentials** — Google credentials in backend SQLite; never model memory

## Google Workspace scopes + approvals

This version requests `gmail.readonly`, `gmail.compose`, `gmail.send`, `calendar.events`, and `calendar.freebusy` through the same Google client. Read and free/busy tools execute normally. Gmail drafts/sends and Calendar event creation are approval-gated, so React shows the exact staged action before the external mutation. Gmail can attach up to ten existing workspace files, resolved by workspace-scoped file ID with an 18 MB aggregate application limit. Calendar retries use a deterministic event ID to avoid duplicate meetings, and attendee events use `sendUpdates=all`. Existing Gmail-only connections must reconnect once to grant Calendar permissions. Delete/archive/label and Calendar update/delete are not implemented.

See [`docs/GMAIL_SETUP.md`](docs/GMAIL_SETUP.md), [`docs/GOOGLE_CALENDAR_SETUP.md`](docs/GOOGLE_CALENDAR_SETUP.md), [`docs/GOOGLE_MAPS_SETUP.md`](docs/GOOGLE_MAPS_SETUP.md), [`docs/DECK_EXPORT.md`](docs/DECK_EXPORT.md), and [`docs/V3_ACTIONS_ANALYSIS.md`](docs/V3_ACTIONS_ANALYSIS.md).


## Background intelligence

[`backend/app/background_intelligence.py`](backend/app/background_intelligence.py) implements:

- persistent recurring background jobs
- proactive briefings generated by the deep-analysis specialist
- a persistent notification/activity inbox
- automatic cross-session intelligence compaction from Realtime conversation history

Recurring background work is approval-gated. The FastAPI process executes due jobs even when the browser voice session is disconnected, then stores results as workspace notifications. The React UI polls notifications and shows an unread badge.

The Realtime SDK's `history_updated` event is debounced to the backend. When **New conversation** is selected, the previous session is automatically compacted into durable workspace intelligence before the new session starts. See `docs/V4_BACKGROUND_INTELLIGENCE.md`.

For the exact CURRENT → V4 completion checklist, see [`docs/IMPLEMENTATION_STATUS.md`](docs/IMPLEMENTATION_STATUS.md).

Long or multi-stage explanations can be presented as guided stories. The agent chooses meaningful segments, moves the canvas as it explains, pauses at contextual boundaries, supports non-linear jumps and follow-ups, and recommends a useful next topic after the final segment. See [`docs/GUIDED_STORIES.md`](docs/GUIDED_STORIES.md).

## Files

```text
openai-voice-canvas-prototype/
├── README.md
├── requirements.txt
├── run_mac.sh
├── docs/
│   ├── CHANGELOG.md
│   ├── FEATURES.md
│   ├── GMAIL_SETUP.md
│   ├── WORKSPACE_KNOWLEDGE.md
│   ├── V3_ACTIONS_ANALYSIS.md
│   └── IMPLEMENTATION_STATUS.md
├── backend/
│   ├── .env.example
│   ├── requirements.txt
│   └── app/
│       ├── main.py
│       ├── config.py
│       ├── db.py
│       ├── gmail.py
│       ├── analysis.py
│       ├── background_intelligence.py
│       ├── knowledge.py
│       ├── mcp_gateway.py
│       └── schemas.py
└── frontend/
    ├── package.json
    ├── app/
    │   ├── page.tsx
    │   └── globals.css
    ├── components/
    │   ├── Canvas.tsx
    │   └── Sidebar.tsx
    └── lib/
        ├── agent.ts
        ├── api.ts
        └── ui-types.ts
```

## Security / production upgrades

Before production:

- authenticate every backend endpoint
- replace local session IDs with authenticated user/workspace IDs
- encrypt OAuth refresh tokens at rest
- keep explicit approval for every consequential Gmail/MCP write and add server-side authorization/idempotency
- add server-side idempotency/cancellation for consequential MCP writes
- move SQLite to Postgres/Redis as needed
- add audit logs and tracing
- use allowlists/filters for exposed MCP tools

## References

- [IEEE Xplore – Document 11779509](https://ieeexplore.ieee.org/abstract/document/11779509)
- OpenAI Agents SDK JS: https://openai.github.io/openai-agents-js/
- RealtimeSession: https://openai.github.io/openai-agents-js/openai/agents-realtime/classes/realtimesession/
- MCP guide: https://openai.github.io/openai-agents-js/guides/mcp/
- Gmail OAuth: https://developers.google.com/workspace/gmail/api/auth/web-server
- Gmail Python quickstart: https://developers.google.com/workspace/gmail/api/quickstart/python

## Prototype note

This is intentionally a simple architecture: **one conversational Realtime agent**, function tools + MCP for capabilities, backend persistent memory, a frontend semantic UI, and one specialist analysis agent used only as a callable capability for expensive reasoning.
