"""Run recurring analysis jobs, publish notifications, and compact session memory."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from agents import Agent, Runner

from .analysis import run_deep_analysis
from .config import get_settings
from .db import (
    add_scoped_memory,
    create_background_job,
    create_notification,
    get_session_snapshot,
    list_due_background_jobs,
    mark_session_compacted,
    update_background_job_run,
)


def now() -> datetime:
    return datetime.now(timezone.utc)


def schedule_job(workspace_id: str, kind: str, prompt: str, cadence_minutes: int) -> dict:
    cadence = max(1, cadence_minutes)
    next_run = now() + timedelta(minutes=cadence)
    return create_background_job(workspace_id, str(uuid.uuid4()), kind, prompt, cadence, next_run.isoformat())


async def run_job(job: dict[str, Any]) -> None:
    started = now()
    try:
        result = await run_deep_analysis(job["workspace_id"], f"background:{job['id']}", job["prompt"], "Create a proactive briefing suitable for a notification. Put the most important changes first.")
        text = result["analysis"]
        title = "Proactive briefing" if job["kind"] == "briefing" else "Background task update"
        create_notification(job["workspace_id"], title, text, job["kind"], json.dumps({"job_id": job["id"], "sources": result.get("sources", [])}))
    except Exception as exc:
        create_notification(job["workspace_id"], "Background task needs attention", f"{job['prompt']}\n\nError: {exc}", "error", json.dumps({"job_id": job["id"]}))
    finally:
        pass


async def background_loop(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        for job in list_due_background_jobs(now().isoformat()):
            claimed_at = now()
            next_run = claimed_at + timedelta(minutes=int(job["cadence_minutes"]))
            update_background_job_run(job["id"], claimed_at.isoformat(), next_run.isoformat())
            asyncio.create_task(run_job(job))
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=10)
        except asyncio.TimeoutError:
            pass


def _collect_text(value: Any, out: list[str]) -> None:
    if isinstance(value, str):
        if len(value.strip()) > 1:
            out.append(value.strip())
    elif isinstance(value, list):
        for item in value:
            _collect_text(item, out)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key.lower() not in {"id", "object", "status", "type", "callid", "call_id"}:
                _collect_text(item, out)


async def compact_session(workspace_id: str, session_id: str) -> dict[str, Any]:
    snapshot = get_session_snapshot(workspace_id, session_id)
    if not snapshot:
        return {"compacted": False, "reason": "no snapshot"}
    try:
        history = json.loads(snapshot["history_json"])
    except Exception:
        history = snapshot["history_json"]
    parts: list[str] = []
    _collect_text(history, parts)
    transcript = "\n".join(parts)[-45000:]
    if len(transcript) < 40:
        return {"compacted": False, "reason": "not enough conversation content"}

    settings = get_settings()
    agent = Agent(
        name="Cross-session Memory Curator",
        model=settings.text_model,
        instructions=(
            "Extract only durable information that will improve future conversations. "
            "Return concise bullets. Include decisions, important findings, unresolved questions, recurring interests, and stable preferences. "
            "Do not store greetings, transient chatter, secrets, credentials, or speculative claims."
        ),
    )
    result = await Runner.run(agent, f"Conversation history:\n{transcript}\n\nProduce at most 8 durable bullets.")
    summary = str(result.final_output).strip()
    if summary:
        add_scoped_memory(workspace_id, session_id, "workspace", "session_intelligence", summary, 4)
        create_notification(workspace_id, "Conversation intelligence updated", summary, "intelligence", json.dumps({"session_id": session_id}))
    mark_session_compacted(session_id)
    return {"compacted": bool(summary), "summary": summary}
