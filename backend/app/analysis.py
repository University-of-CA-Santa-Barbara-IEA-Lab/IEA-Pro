from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from agents import Agent, Runner

from .config import get_settings
from .db import list_scoped_memories
from .knowledge import search_files


async def run_deep_analysis(workspace_id: str, session_id: str, question: str, focus: str | None = None, project: str = "", solution: str = "", folder: str = "") -> dict[str, Any]:
    settings = get_settings()
    retrieved = await search_files(workspace_id, question, 8, project, solution, folder)
    memories = list_scoped_memories(workspace_id, session_id, limit=16)

    memory_context = "\n".join(
        f"- [{m['scope']}:{m['kind']}] {m['content']}" for m in memories
    ) or "- none"
    source_context = "\n\n".join(
        f"SOURCE {idx + 1}: {item['relative_path']} · {item['source_label']}\n{item['text']}"
        for idx, item in enumerate(retrieved)
    ) or "No uploaded-file evidence matched this question."

    prompt = f"""
Question: {question}
Focus: {focus or 'Use your judgment.'}

Workspace memories:
{memory_context}

Relevant workspace-file evidence:
{source_context}

Produce a careful deep analysis. Separate observations from inferences, call out uncertainty, and end with 2-5 concrete next steps. Do not invent evidence not present above. Keep the output readable as markdown.
""".strip()

    analyst = Agent(
        name="Deep Analysis Specialist",
        model=settings.text_model,
        instructions=(
            "You are a specialist analysis agent called by a realtime conversational assistant. "
            "Do deeper synthesis than the realtime agent, but remain evidence-grounded. "
            "When evidence is incomplete, say so explicitly."
        ),
    )
    result = await Runner.run(analyst, prompt)
    text = str(result.final_output)
    sources = [item["source"] for item in retrieved]
    return {
        "analysis": text,
        "sources": sources,
        "source_count": len(sources),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": settings.text_model,
    }
