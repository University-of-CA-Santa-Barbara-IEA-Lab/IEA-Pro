from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from agents.mcp import MCPServerManager, MCPServerStreamableHttp

from .config import get_settings

MUTATION_WORDS = (
    "create", "update", "delete", "remove", "send", "post", "publish", "write", "edit",
    "move", "rename", "archive", "cancel", "book", "schedule", "invite", "approve", "reject",
    "merge", "close", "open_issue", "add_", "set_", "put_", "patch_",
)


def likely_requires_approval(tool_name: str) -> bool:
    lowered = tool_name.lower()
    return any(word in lowered for word in MUTATION_WORDS)


@dataclass
class MCPGateway:
    manager: MCPServerManager | None = None
    lock: asyncio.Lock = asyncio.Lock()

    async def start(self) -> None:
        configs = get_settings().mcp_servers()
        servers = []
        for item in configs:
            if item.get("transport", "http") != "http":
                continue
            servers.append(
                MCPServerStreamableHttp(
                    name=item["name"],
                    params={
                        "url": item["url"],
                        "headers": item.get("headers", {}),
                        "timeout": item.get("timeout", 10),
                    },
                    cache_tools_list=True,
                    max_retry_attempts=2,
                )
            )
        self.manager = MCPServerManager(servers, drop_failed_servers=True)
        await self.manager.connect_all()

    async def stop(self) -> None:
        if self.manager:
            await self.manager.cleanup_all()

    async def tools(self) -> list[dict[str, Any]]:
        if not self.manager:
            return []
        output: list[dict[str, Any]] = []
        for server in self.manager.active_servers:
            for tool in await server.list_tools():
                schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None) or {}
                output.append({
                    "server": server.name,
                    "name": tool.name,
                    "description": getattr(tool, "description", None),
                    "input_schema": schema,
                    "requires_approval": likely_requires_approval(tool.name),
                })
        return output

    async def call(self, server_name: str, tool_name: str, arguments: dict[str, Any], *, approved: bool = False) -> Any:
        if not self.manager:
            raise RuntimeError("MCP manager is not initialized")
        if likely_requires_approval(tool_name) and not approved:
            raise PermissionError(f"MCP tool '{tool_name}' appears to mutate external state and requires approval")
        server = next((s for s in self.manager.active_servers if s.name == server_name), None)
        if not server:
            raise KeyError(f"MCP server '{server_name}' is not connected")
        result = await server.call_tool(tool_name, arguments)
        if hasattr(result, "model_dump"):
            return result.model_dump(mode="json")
        return str(result)


gateway = MCPGateway()
