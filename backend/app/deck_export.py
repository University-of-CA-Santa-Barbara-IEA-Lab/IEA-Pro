from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import get_settings
from .db import create_file_record, ensure_workspace
from .knowledge import file_records_with_storage, normalize_path


def _title(markdown: str, fallback: str) -> str:
    match = re.search(r"^#\s+(.+)$", markdown, flags=re.MULTILINE)
    return match.group(1).strip() if match else fallback.replace("_", " ").title()


def _read_json(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _segments(workspace_id: str, folder: str, selected_paths: list[str]) -> list[dict[str, Any]]:
    records = file_records_with_storage(workspace_id, folder)
    if not records:
        raise ValueError(f"No workspace files found under '{folder}'")
    by_path = {record["relative_path"]: record for record in records}
    collection_prefix = folder.rstrip("/")
    graph_record = next((record for record in records if record["relative_path"] == f"{collection_prefix}/knowledge_graph.json"), None)
    node_paths: list[str] = []
    if graph_record:
        graph = _read_json(graph_record["storage_path"])
        nodes = graph.get("nodes", []) if isinstance(graph, dict) else []
        groups: dict[str, int] = {}
        for node in nodes:
            group = str(node.get("story_group") or "ungrouped")
            groups.setdefault(group, len(groups))
        nodes = sorted(nodes, key=lambda node: (groups[str(node.get("story_group") or "ungrouped")], int(node.get("story_order") or 10_000)))
        node_paths = [str(node.get("path") or "").strip("/") for node in nodes if node.get("path")]
    if not node_paths:
        node_paths = sorted({
            str(Path(record["relative_path"]).parent.relative_to(collection_prefix))
            for record in records if record["filename"] == "presentation.json"
        })
        node_paths.extend(
            Path(record["relative_path"]).name for record in records
            if record["relative_path"].count("/") == collection_prefix.count("/") + 1
            and record["filename"].lower().endswith((".md", ".markdown"))
            and record["filename"].lower() != "readme.md"
        )
    selected = {value.strip("/") for value in selected_paths if value.strip()}
    output: list[dict[str, Any]] = []
    for node_path in node_paths:
        full_path = f"{collection_prefix}/{node_path}".rstrip("/")
        if selected and node_path not in selected and full_path not in selected and not any(full_path.endswith("/" + value) for value in selected):
            continue
        direct = by_path.get(full_path)
        members = [record for record in records if record["relative_path"].startswith(full_path + "/")]
        if direct:
            members = [direct]
        manifest = next((record for record in members if record["filename"] == "presentation.json"), None)
        ordered = members
        if manifest:
            payload = _read_json(manifest["storage_path"])
            rank = {str(item.get("file")): index for index, item in enumerate(payload.get("items", []))}
            ordered = sorted(members, key=lambda record: rank.get(record["filename"], 10_000))
        narrative = next((record for record in ordered if record["filename"].lower().endswith((".md", ".markdown"))), None)
        markdown = Path(narrative["storage_path"]).read_text(encoding="utf-8") if narrative else ""
        charts = []
        sources = []
        image_stems = {
            re.sub(r"\.plotly$", "", Path(record["filename"]).stem).lower()
            for record in ordered
            if record["relative_path"].lower().endswith((".png", ".jpg", ".jpeg"))
        }
        for record in ordered:
            sources.append(record["relative_path"])
            if record["relative_path"].lower().endswith(".plotly.json"):
                plotly_stem = re.sub(r"\.plotly$", "", Path(record["filename"]).stem).lower()
                if plotly_stem in image_stems:
                    continue
                charts.append({
                    "path": record["relative_path"],
                    "figure": _read_json(record["storage_path"]),
                    "kind": "plotly",
                })
            elif record["relative_path"].lower().endswith((".png", ".jpg", ".jpeg")):
                charts.append({
                    "path": record["relative_path"],
                    "imagePath": record["storage_path"],
                    "kind": "image",
                    "title": record.get("chart_title") or Path(record["filename"]).stem,
                })
        output.append({
            "id": Path(node_path).stem,
            "path": node_path,
            "title": _title(markdown, Path(node_path).stem),
            "markdown": markdown,
            "charts": charts,
            "sources": sources,
        })
    if selected and len(output) != len(selected):
        found = {item["path"] for item in output}
        missing = sorted(selected - found - {f"{collection_prefix}/{path}" for path in found})
        if missing:
            raise ValueError(f"Selected segments were not found: {', '.join(missing)}")
    if not output:
        raise ValueError("No exportable presentation segments matched the request")
    return output


async def export_deck(
    workspace_id: str,
    folder: str,
    selected_paths: list[str],
    audience: str = "",
    purpose: str = "",
) -> dict[str, Any]:
    ensure_workspace(workspace_id)
    folder = normalize_path(folder)
    segments = _segments(workspace_id, folder, selected_paths)
    settings = get_settings()
    node, modules = settings.presentation_runtime()
    python, skill_dir = settings.presentation_validation_runtime()
    artifact_package = modules / "@oai/artifact-tool/package.json"
    finalizer = skill_dir / "container_tools/artifact_tool_utils.mjs"
    if not node.is_file() or not artifact_package.is_file() or not python.is_file() or not finalizer.is_file():
        raise RuntimeError(
            "Presentation runtime is unavailable. Configure ARTIFACT_TOOL_NODE, "
            "ARTIFACT_TOOL_NODE_MODULES, ARTIFACT_TOOL_PYTHON, and PRESENTATION_SKILL_DIR "
            "as described in docs/DECK_EXPORT.md."
        )
    script_source = Path(__file__).resolve().parents[1] / "scripts/generate_deck.mjs"
    if not script_source.is_file():
        raise RuntimeError("Presentation generator script is missing")
    build_root = settings.upload_dir_path() / ".deck-builds"
    build_root.mkdir(parents=True, exist_ok=True)
    build_dir = Path(tempfile.mkdtemp(prefix="deck-", dir=build_root))
    try:
        (build_dir / "node_modules").symlink_to(modules, target_is_directory=True)
        script = build_dir / "generate_deck.mjs"
        shutil.copy2(script_source, script)
        spec_path = build_dir / "deck.json"
        draft_path = build_dir / "output" / "deck.pptx"
        draft_path.parent.mkdir()
        spec_path.write_text(json.dumps({
            "title": Path(folder).name,
            "subtitle": purpose or "Prepared from workspace evidence",
            "audience": audience,
            "segments": segments,
        }), encoding="utf-8")
        process_env = os.environ.copy()
        process_env.update({
            "PRESENTATION_SKILL_DIR": str(skill_dir),
            "RUNTIME_NODE": str(node),
            "RUNTIME_NODE_MODULES": str(modules),
            "RUNTIME_BIN_DIR": str(node.parent),
            "RUNTIME_PYTHON": str(python),
        })
        process = await asyncio.create_subprocess_exec(
            str(node), str(script), str(spec_path), str(draft_path),
            cwd=str(build_dir), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=process_env,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=120)
        except asyncio.TimeoutError as exc:
            process.kill()
            await process.communicate()
            raise RuntimeError("Deck generation timed out") from exc
        if process.returncode != 0:
            detail = stderr.decode(errors="replace").strip()[-4000:]
            raise RuntimeError(f"Deck generation failed: {detail}")
        output_lines = [line for line in stdout.decode(errors="replace").splitlines() if line.strip()]
        try:
            result = json.loads(output_lines[-1]) if output_lines else {}
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Deck generator returned an invalid receipt: {stdout.decode(errors='replace')[-2000:]}") from exc
        now = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(folder).name).strip("-") or "workspace-deck"
        filename = f"{safe_stem}-{now}.pptx"
        file_id = str(uuid.uuid4())
        workspace_dir = settings.upload_dir_path() / workspace_id
        workspace_dir.mkdir(parents=True, exist_ok=True)
        destination = workspace_dir / f"{file_id}-{filename}"
        shutil.move(str(draft_path), destination)
        relative_path = f"Generated decks/{filename}"
        record = create_file_record(
            workspace_id, file_id, filename,
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            destination.stat().st_size, str(destination), 0,
            relative_path=relative_path, file_kind="document", index_status="ready",
        )
        return {
            **record,
            "generated": True,
            "segment_count": len(segments),
            "slide_count": int(result.get("slideCount") or 0),
            "font_family": result.get("fontFamily"),
            "download_url": f"/api/workspaces/{workspace_id}/files/{file_id}/download",
        }
    finally:
        shutil.rmtree(build_dir, ignore_errors=True)
