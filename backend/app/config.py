from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    openai_api_key: str = ""
    realtime_model: str = "gpt-realtime-2.1"
    text_model: str = "gpt-5.4-mini"
    code_interpreter_model: str = ""
    embedding_model: str = "text-embedding-3-small"
    vision_model: str = "gpt-5.4-mini"
    vector_score_threshold: float = 0.45
    vector_search_candidates: int = 32
    upload_dir: str = "./data/uploads"
    content_library_dir: str = ""
    papers_dir: str = ""
    tutorials_dir: str = ""
    max_upload_mb: int = 25
    pdf_ocr_enabled: bool = True
    pdf_ocr_min_chars: int = 80
    pdf_ocr_dpi: int = 160
    frontend_origin: str = "http://localhost:3000"
    backend_port: int = 8001
    database_path: str = "./data/voice_canvas.db"
    mcp_servers_json: str = "[]"
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8001/api/gmail/callback"
    google_maps_api_key: str = ""
    google_maps_embed_api_key: str = ""
    artifact_tool_node: str = ""
    artifact_tool_node_modules: str = ""
    artifact_tool_python: str = ""
    presentation_skill_dir: str = ""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    def mcp_servers(self) -> list[dict[str, Any]]:
        raw = json.loads(self.mcp_servers_json or "[]")
        env_pattern = re.compile(r"\$\{([A-Z0-9_]+)\}")

        def expand(value: Any) -> Any:
            if isinstance(value, str):
                return env_pattern.sub(lambda m: os.getenv(m.group(1), ""), value)
            if isinstance(value, list):
                return [expand(v) for v in value]
            if isinstance(value, dict):
                return {k: expand(v) for k, v in value.items()}
            return value

        return expand(raw)

    def upload_dir_path(self) -> Path:
        path = Path(self.upload_dir)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[1] / path
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()

    def content_library_dir_path(self) -> Path | None:
        if not self.content_library_dir.strip():
            return None
        path = Path(self.content_library_dir)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[1] / path
        resolved = path.resolve()
        return resolved if resolved.is_dir() else None

    def papers_dir_path(self) -> Path | None:
        if not self.papers_dir.strip():
            return None
        path = Path(self.papers_dir)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[1] / path
        resolved = path.resolve()
        return resolved if resolved.is_dir() else None

    def tutorials_dir_path(self) -> Path | None:
        if not self.tutorials_dir.strip():
            return None
        path = Path(self.tutorials_dir)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[1] / path
        resolved = path.resolve()
        return resolved if resolved.is_dir() else None

    def db_path(self) -> str:
        path = Path(self.database_path)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[1] / path
        path.parent.mkdir(parents=True, exist_ok=True)
        return str(path.resolve())

    def presentation_runtime(self) -> tuple[Path, Path]:
        dependency_root = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies"
        node = Path(self.artifact_tool_node).expanduser() if self.artifact_tool_node else dependency_root / "node/bin/node"
        modules = Path(self.artifact_tool_node_modules).expanduser() if self.artifact_tool_node_modules else dependency_root / "node/node_modules"
        return node.resolve(), modules.resolve()

    def presentation_validation_runtime(self) -> tuple[Path, Path]:
        dependency_root = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies"
        python = Path(self.artifact_tool_python).expanduser() if self.artifact_tool_python else dependency_root / "python/bin/python"
        if self.presentation_skill_dir:
            skill_dir = Path(self.presentation_skill_dir).expanduser()
        else:
            skill_root = Path.home() / ".codex/plugins/cache/openai-primary-runtime/presentations"
            candidates = list(skill_root.glob("*/skills/presentations"))
            skill_dir = max(
                candidates,
                key=lambda item: tuple(int(part) for part in re.findall(r"\d+", item.parents[1].name)),
            ) if candidates else skill_root / "unavailable"
        return python.resolve(), skill_dir.resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
