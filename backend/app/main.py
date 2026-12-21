from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from googleapiclient.errors import HttpError
from openai import APIError

from .config import get_settings
from .contacts import list_contacts, save_contact, delete_contact
from .schemas import ContactCreate
from .db import (
    add_memory,
    add_scoped_memory,
    create_workspace_folder,
    delete_workspace_folder_tree,
    delete_gmail_credentials,
    ensure_app_session,
    ensure_workspace,
    init_db,
    list_app_sessions,
    list_memories,
    list_scoped_memories,
    list_background_jobs,
    list_notifications,
    list_workspace_folders,
    get_workspace_instruction,
    list_effective_workspace_instructions,
    upsert_workspace_instruction,
    delete_workspace_instruction,
    mark_notification_read,
    save_session_snapshot,
    set_background_job_enabled,
)
from .gmail import create_draft, finish_oauth, get_message, gmail_status, resolve_recipient, search_messages, send_draft, send_message, start_oauth
from .knowledge import get_asset, get_chart, get_document, get_downloadable_file, ingest_upload, list_files, normalize_path, refresh_prepared_library, remove_file, search_files, watch_prepared_library
from .analysis import run_deep_analysis
from .calendar import calendar_status, create_event as create_calendar_event, query_free_busy
from .code_interpreter_chart import regenerate_chart
from .deck_export import export_deck
from .mcp_gateway import gateway
from .background_intelligence import background_loop, compact_session, schedule_job
from .schemas import BackgroundJobCreate, CalendarAvailabilityRequest, CalendarEventCreateRequest, ChartRegenerationRequest, DeckExportRequest, DeepAnalysisRequest, FolderCreate, GmailDraftCreateRequest, GmailDraftSendRequest, GmailRecipientResolveRequest, GmailSendRequest, MCPActionCall, MCPCall, MemoryCreate, PlaceSearchRequest, ScopedMemoryCreate, SessionCreate, SessionSnapshotCreate, WebSearchRequest, WorkspaceCreate, WorkspaceInstructionUpsert
from .web_places import PlacesKeyRestrictionError, search_places as run_place_search, web_search as run_web_search

settings = get_settings()


def _gmail_attachments(workspace_id: str, file_ids: list[str]) -> list[dict]:
    attachments = []
    total_bytes = 0
    for file_id in list(dict.fromkeys(file_ids)):
        record = get_downloadable_file(workspace_id, file_id)
        if not record:
            raise HTTPException(404, f"Attachment '{file_id}' is not available in this workspace")
        total_bytes += int(record["size_bytes"])
        # Keep margin for base64/MIME overhead under Gmail's message limit.
        if total_bytes > 18 * 1024 * 1024:
            raise HTTPException(413, "Attachments exceed the 18 MB application limit")
        with open(record["storage_path"], "rb") as handle:
            content = handle.read()
        attachments.append({"filename": record["filename"], "mime_type": record["mime_type"], "content": content})
    return attachments


def _instruction_folder(value: str) -> str:
    value = value.strip()
    return normalize_path(value) if value else ""


def _instruction_payload(workspace_id: str, folder: str) -> dict:
    return {
        "folder_path": folder,
        "instruction": get_workspace_instruction(workspace_id, folder),
        "effective": list_effective_workspace_instructions(workspace_id, folder),
    }


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    stop_event = asyncio.Event()
    worker = asyncio.create_task(background_loop(stop_event))
    library_watcher = asyncio.create_task(watch_prepared_library(stop_event))
    try:
        await gateway.start()
    except Exception as exc:
        print(f"[MCP] Startup warning: {exc}")
    yield
    stop_event.set()
    try:
        await worker
    except Exception:
        pass
    try:
        await library_watcher
    except Exception:
        pass
    try:
        await gateway.stop()
    except Exception:
        pass


app = FastAPI(title="Voice Canvas API", version="0.5.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    return {"ok": True, "model": settings.realtime_model, "version": "0.5.0"}


@app.post("/api/realtime/token")
async def realtime_token():
    if not settings.openai_api_key:
        raise HTTPException(500, "OPENAI_API_KEY is not configured")
    payload = {"session": {"type": "realtime", "model": settings.realtime_model}}
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(
            "https://api.openai.com/v1/realtime/client_secrets",
            headers={"Authorization": f"Bearer {settings.openai_api_key}", "Content-Type": "application/json"},
            json=payload,
        )
    if response.is_error:
        raise HTTPException(response.status_code, response.text)
    return response.json()


# Workspaces and conversation sessions -------------------------------------------------
@app.post("/api/workspaces")
async def create_workspace(body: WorkspaceCreate):
    return ensure_workspace(body.id, body.name)


@app.post("/api/workspaces/{workspace_id}/sessions")
async def create_session(workspace_id: str, body: SessionCreate):
    return ensure_app_session(body.id, workspace_id, body.title)


@app.get("/api/workspaces/{workspace_id}/sessions")
async def sessions(workspace_id: str):
    return {"sessions": list_app_sessions(workspace_id)}


# Workspace files + semantic retrieval ------------------------------------------------
@app.post("/api/library/reindex")
async def reindex_prepared_library():
    try:
        return await refresh_prepared_library()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"Library reindex request failed: {exc.response.text}") from exc
    except APIError as exc:
        raise HTTPException(502, f"Library reindex request failed: {exc}") from exc
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)) from exc


@app.post("/api/workspaces/{workspace_id}/files")
async def upload_workspace_file(workspace_id: str, file: UploadFile = File(...), relative_path: str = Form(default="")):
    ensure_workspace(workspace_id)
    try:
        return await ingest_upload(workspace_id, file, relative_path)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"Knowledge indexing request failed: {exc.response.text}") from exc
    except APIError as exc:
        raise HTTPException(502, f"Knowledge indexing request failed: {exc}") from exc
    except Exception as exc:
        raise HTTPException(500, f"File ingestion failed: {exc}") from exc


@app.get("/api/workspaces/{workspace_id}/files")
async def workspace_files(workspace_id: str, project: str = "", solution: str = "", folder: str = ""):
    try:
        folder = _instruction_folder(folder)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"files": list_files(workspace_id, project, solution, folder), "briefing_guidance": _instruction_payload(workspace_id, folder)}


@app.get("/api/workspaces/{workspace_id}/folders")
async def workspace_folders(workspace_id: str):
    return {"folders": list_workspace_folders(workspace_id)}


@app.post("/api/workspaces/{workspace_id}/folders")
async def create_folder(workspace_id: str, body: FolderCreate):
    ensure_workspace(workspace_id)
    try:
        return create_workspace_folder(workspace_id, normalize_path(body.path.strip()))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/workspaces/{workspace_id}/folders")
async def delete_folder(workspace_id: str, path: str = Query(min_length=1)):
    try:
        path = normalize_path(path.strip())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not any(folder["path"] == path for folder in list_workspace_folders(workspace_id)):
        raise HTTPException(404, "Folder not found")
    files = list_files(workspace_id, folder=path)
    try:
        for file in files:
            await remove_file(workspace_id, file["id"])
    except RuntimeError as exc:
        raise HTTPException(502, f"Folder removal stopped: {exc}") from exc
    folder_count = delete_workspace_folder_tree(workspace_id, path)
    return {"deleted": True, "files_deleted": len(files), "folders_deleted": folder_count}


@app.get("/api/workspaces/{workspace_id}/instructions")
async def workspace_instruction(workspace_id: str, folder: str = ""):
    try:
        return _instruction_payload(workspace_id, _instruction_folder(folder))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/api/workspaces/{workspace_id}/instructions")
async def save_workspace_instruction(workspace_id: str, body: WorkspaceInstructionUpsert):
    try:
        folder = _instruction_folder(body.folder_path)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    upsert_workspace_instruction(workspace_id, folder, body.content, body.enabled)
    return _instruction_payload(workspace_id, folder)


@app.delete("/api/workspaces/{workspace_id}/instructions")
async def remove_workspace_instruction(workspace_id: str, folder: str = ""):
    try:
        folder = _instruction_folder(folder)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"deleted": delete_workspace_instruction(workspace_id, folder), **_instruction_payload(workspace_id, folder)}


@app.delete("/api/workspaces/{workspace_id}/files/{file_id}")
async def delete_workspace_file(workspace_id: str, file_id: str):
    try:
        deleted = await remove_file(workspace_id, file_id)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
    if not deleted:
        raise HTTPException(404, "File not found")
    return {"deleted": True}


@app.get("/api/workspaces/{workspace_id}/search")
async def search_workspace_knowledge(workspace_id: str, q: str = Query(min_length=1), limit: int = Query(default=6, ge=1, le=12), graph_depth: int = Query(default=1, ge=0, le=3), story_group: str = "", profile: str = "", project: str = "", solution: str = "", folder: str = ""):
    try:
        folder = _instruction_folder(folder)
        return {"results": await search_files(workspace_id, q, limit, project, solution, folder, graph_depth, story_group, profile), "briefing_guidance": _instruction_payload(workspace_id, folder)}
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"Vector search request failed: {exc.response.text}") from exc
    except APIError as exc:
        raise HTTPException(502, f"Vector search request failed: {exc}") from exc
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)) from exc


# Structured memory --------------------------------------------------------------------
@app.post("/api/memory/{workspace_id}/{session_id}")
async def create_scoped_memory(workspace_id: str, session_id: str, body: ScopedMemoryCreate):
    ensure_app_session(session_id, workspace_id)
    return add_scoped_memory(workspace_id, session_id, body.scope, body.kind, body.content, body.importance)


@app.get("/api/memory/{workspace_id}/{session_id}/search")
async def search_scoped_memory(workspace_id: str, session_id: str, q: str = Query(default="")):
    return {"items": list_scoped_memories(workspace_id, session_id, q or None)}


@app.get("/api/memory/{workspace_id}/{session_id}/context")
async def scoped_memory_context(workspace_id: str, session_id: str):
    items = list_scoped_memories(workspace_id, session_id, limit=24)
    context = "\n".join(
        f"- [{item['scope']}:{item['kind']} importance={item['importance']}] {item['content']}"
        for item in items
    )
    return {"context": context, "items": items}


# Legacy memory endpoints retained so old clients still run.
@app.post("/api/memory/{session_id}")
async def create_memory(session_id: str, body: MemoryCreate):
    return add_memory(session_id, body.kind, body.content)


@app.get("/api/memory/{session_id}/search")
async def search_memory(session_id: str, q: str = Query(default="")):
    return {"items": list_memories(session_id, q or None)}


@app.get("/api/memory/{session_id}/context")
async def memory_context(session_id: str):
    items = list_memories(session_id, limit=20)
    context = "\n".join(f"- [{item['kind']}] {item['content']}" for item in reversed(items))
    return {"context": context}


# Deep-analysis specialist ---------------------------------------------------------------
@app.post("/api/analysis/{workspace_id}/{session_id}")
async def deep_analysis(workspace_id: str, session_id: str, body: DeepAnalysisRequest):
    ensure_app_session(session_id, workspace_id)
    try:
        return await run_deep_analysis(workspace_id, session_id, body.question, body.focus, body.project, body.solution, body.folder)
    except Exception as exc:
        raise HTTPException(502, f"Deep analysis failed: {exc}") from exc


# Web search + places -------------------------------------------------------------------
@app.post("/api/web/search")
async def web_search(body: WebSearchRequest):
    try:
        return await run_web_search(body.query, body.search_context_size)
    except httpx.HTTPStatusError as exc:
        raise HTTPException(exc.response.status_code, exc.response.text) from exc
    except Exception as exc:
        raise HTTPException(502, f"Web search failed: {exc}") from exc


@app.post("/api/places/search")
async def places_search(body: PlaceSearchRequest):
    try:
        return await run_place_search(body.query, body.location, body.max_results)
    except PlacesKeyRestrictionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(exc.response.status_code, exc.response.text) from exc
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Place search failed: {exc}") from exc


# MCP ----------------------------------------------------------------------------------
@app.get("/api/mcp/tools")
async def mcp_tools():
    try:
        return {"tools": await gateway.tools()}
    except Exception as exc:
        raise HTTPException(502, f"MCP tool discovery failed: {exc}") from exc


@app.post("/api/mcp/call")
async def mcp_call(body: MCPCall):
    try:
        result = await gateway.call(body.server, body.tool_name, body.arguments, approved=False)
        return {"result": result}
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"MCP call failed: {exc}") from exc


@app.post("/api/mcp/action")
async def mcp_action(body: MCPActionCall):
    """Execute an MCP mutation only after the realtime client approval gate has approved the call."""
    try:
        result = await gateway.call(body.server, body.tool_name, body.arguments, approved=True)
        return {"result": result, "approved": True}
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"MCP action failed: {exc}") from exc


# Google OAuth credentials are keyed by workspace so Gmail and Calendar survive conversations.
@app.get("/api/calendar/status/{workspace_id}")
async def google_calendar_connection_status(workspace_id: str):
    return calendar_status(workspace_id)


@app.post("/api/calendar/{workspace_id}/availability")
async def google_calendar_availability(workspace_id: str, body: CalendarAvailabilityRequest):
    try:
        return query_free_busy(workspace_id, body.time_min, body.time_max, body.timezone, body.calendar_ids)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(401, str(exc)) from exc
    except HttpError as exc:
        raise HTTPException(exc.resp.status, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Calendar availability failed: {exc}") from exc


@app.post("/api/calendar/{workspace_id}/events")
async def google_calendar_create_event(workspace_id: str, body: CalendarEventCreateRequest):
    """Create one idempotent event after the Realtime client's approval gate succeeds."""
    try:
        return create_calendar_event(
            workspace_id,
            summary=body.summary,
            start=body.start,
            end=body.end,
            timezone_name=body.timezone,
            attendees=body.attendees,
            description=body.description,
            location=body.location,
            calendar_id=body.calendar_id,
            idempotency_key=body.idempotency_key,
            source_url=body.source_url,
            create_google_meet=body.create_google_meet,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(401, str(exc)) from exc
    except HttpError as exc:
        raise HTTPException(exc.resp.status, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Calendar event creation failed: {exc}") from exc


@app.post("/api/workspaces/{workspace_id}/decks")
async def generate_workspace_deck(workspace_id: str, body: DeckExportRequest):
    try:
        return await export_deck(
            workspace_id, body.folder, body.selected_segment_paths,
            audience=body.audience, purpose=body.purpose,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Deck generation failed: {exc}") from exc


# Gmail -------------------------------------------------------------------------------
@app.get("/api/gmail/status/{workspace_id}")
async def gmail_connection_status(workspace_id: str):
    return gmail_status(workspace_id)


@app.get("/api/google/connect/{workspace_id}")
@app.get("/api/gmail/connect/{workspace_id}")
async def google_connect(workspace_id: str):
    try:
        return RedirectResponse(start_oauth(workspace_id))
    except Exception as exc:
        raise HTTPException(500, f"Could not start Google OAuth: {exc}") from exc


@app.get("/api/gmail/callback", response_class=HTMLResponse)
async def gmail_callback(request: Request, state: str = Query(...)):
    try:
        finish_oauth(state, str(request.url))
    except Exception as exc:
        raise HTTPException(400, f"Google OAuth failed: {exc}") from exc
    return HTMLResponse("""
    <!doctype html><html><body style='font-family:-apple-system;padding:40px;background:#0b0d10;color:white'>
    <h2>Google connected</h2><p>Gmail and Calendar are ready. You can close this tab and return to Voice Canvas.</p>
    <script>setTimeout(() => window.close(), 900)</script>
    </body></html>
    """)


@app.delete("/api/google/{workspace_id}")
@app.delete("/api/gmail/{workspace_id}")
async def google_disconnect(workspace_id: str):
    delete_gmail_credentials(workspace_id)
    return {"disconnected": True}


@app.get("/api/gmail/{workspace_id}/search")
async def gmail_search(workspace_id: str, q: str = Query(default="newer_than:7d"), max_results: int = Query(default=8, ge=1, le=25)):
    try:
        return {"messages": search_messages(workspace_id, q, max_results)}
    except RuntimeError as exc:
        raise HTTPException(401, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Gmail search failed: {exc}") from exc


@app.get("/api/gmail/{workspace_id}/messages/{message_id}")
async def gmail_read(workspace_id: str, message_id: str):
    try:
        return get_message(workspace_id, message_id)
    except RuntimeError as exc:
        raise HTTPException(401, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Gmail read failed: {exc}") from exc


@app.get("/api/contacts/{workspace_id}")
async def contacts_list(workspace_id: str):
    return {"contacts": list_contacts(workspace_id)}


@app.post("/api/contacts/{workspace_id}")
async def contacts_save(workspace_id: str, body: ContactCreate):
    return save_contact(workspace_id, body.name, body.email)


@app.delete("/api/contacts/{workspace_id}/{contact_id}")
async def contacts_delete(workspace_id: str, contact_id: str):
    if not delete_contact(workspace_id, contact_id):
        raise HTTPException(404, "Contact not found")
    return {"deleted": True}


@app.post("/api/gmail/{workspace_id}/resolve-recipient")
async def gmail_resolve_recipient(workspace_id: str, body: GmailRecipientResolveRequest):
    try:
        return resolve_recipient(workspace_id, body.name, body.max_results)
    except RuntimeError as exc:
        raise HTTPException(401, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Gmail recipient lookup failed: {exc}") from exc


@app.post("/api/gmail/{workspace_id}/drafts")
async def gmail_create_draft(workspace_id: str, body: GmailDraftCreateRequest):
    try:
        return create_draft(workspace_id, body.to, body.subject, body.body, _gmail_attachments(workspace_id, body.attachment_file_ids))
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(401, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Gmail draft failed: {exc}") from exc


@app.post("/api/gmail/{workspace_id}/drafts/send")
async def gmail_send_draft(workspace_id: str, body: GmailDraftSendRequest):
    try:
        return send_draft(workspace_id, body.draft_id)
    except RuntimeError as exc:
        raise HTTPException(401, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Gmail draft send failed: {exc}") from exc


@app.post("/api/gmail/{workspace_id}/send")
async def gmail_send(workspace_id: str, body: GmailSendRequest):
    """Send an email. Frontend tool is configured with Agents SDK needsApproval=true."""
    try:
        return send_message(workspace_id, body.to, body.subject, body.body, _gmail_attachments(workspace_id, body.attachment_file_ids))
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(401, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Gmail send failed: {exc}") from exc


# Background tasks, notifications, proactive briefings, cross-session intelligence ---
@app.post("/api/background/{workspace_id}/jobs")
async def create_background_task(workspace_id: str, body: BackgroundJobCreate):
    ensure_workspace(workspace_id)
    return schedule_job(workspace_id, body.kind, body.prompt, body.cadence_minutes)


@app.get("/api/background/{workspace_id}/jobs")
async def background_tasks(workspace_id: str):
    return {"jobs": list_background_jobs(workspace_id)}


@app.post("/api/background/{workspace_id}/jobs/{job_id}/enabled")
async def toggle_background_task(workspace_id: str, job_id: str, enabled: bool = Query(...)):
    if not set_background_job_enabled(job_id, enabled):
        raise HTTPException(404, "Background task not found")
    return {"updated": True, "enabled": enabled}


@app.get("/api/notifications/{workspace_id}")
async def notifications(workspace_id: str, unread_only: bool = Query(default=False)):
    return {"notifications": list_notifications(workspace_id, unread_only=unread_only)}


@app.post("/api/notifications/{workspace_id}/{notification_id}/read")
async def notification_read(workspace_id: str, notification_id: int):
    if not mark_notification_read(workspace_id, notification_id):
        raise HTTPException(404, "Notification not found")
    return {"read": True}


@app.post("/api/intelligence/{workspace_id}/{session_id}/snapshot")
async def session_snapshot(workspace_id: str, session_id: str, body: SessionSnapshotCreate):
    import json
    save_session_snapshot(workspace_id, session_id, json.dumps(body.history, default=str))
    return {"saved": True}


@app.post("/api/intelligence/{workspace_id}/{session_id}/compact")
async def compact_session_intelligence(workspace_id: str, session_id: str):
    try:
        return await compact_session(workspace_id, session_id)
    except Exception as exc:
        raise HTTPException(502, f"Session compaction failed: {exc}") from exc


@app.get("/api/workspaces/{workspace_id}/files/{file_id}/chart")
async def workspace_chart(workspace_id: str, file_id: str):
    chart = get_chart(workspace_id, file_id)
    if chart is None:
        raise HTTPException(404, "Chart not found in this workspace")
    return chart


@app.post("/api/workspaces/{workspace_id}/charts/regenerate")
async def regenerate_workspace_chart(workspace_id: str, body: ChartRegenerationRequest):
    ensure_workspace(workspace_id)
    try:
        return await regenerate_chart(workspace_id, body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.get("/api/workspaces/{workspace_id}/files/{file_id}/asset")
async def workspace_file_asset(workspace_id: str, file_id: str):
    asset = get_asset(workspace_id, file_id)
    if asset is None:
        raise HTTPException(404, "Image not found in this workspace")
    return FileResponse(asset["storage_path"], media_type=asset["mime_type"], filename=asset["filename"])


@app.get("/api/workspaces/{workspace_id}/files/{file_id}/download")
async def workspace_file_download(workspace_id: str, file_id: str):
    record = get_downloadable_file(workspace_id, file_id)
    if record is None:
        raise HTTPException(404, "File not found in this workspace")
    return FileResponse(record["storage_path"], media_type=record["mime_type"], filename=record["filename"])


@app.get("/api/workspaces/{workspace_id}/files/{file_id}/content")
async def workspace_file_content(workspace_id: str, file_id: str):
    document = get_document(workspace_id, file_id)
    if document is None:
        raise HTTPException(404, "Markdown document not found in this workspace")
    return document
