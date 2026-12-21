from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator
import re


class ContactCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=254)

    @field_validator("name", "email", mode="before")
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        if not re.fullmatch(r"[^\s@<>,;\x00-\x1f]+@[^\s@<>,;\x00-\x1f]+\.[^\s@<>,;\x00-\x1f]+", value):
            raise ValueError("Enter one valid email address")
        return value


class MemoryCreate(BaseModel):
    kind: str = Field(default="fact", min_length=1, max_length=80)
    content: str = Field(min_length=1, max_length=4000)


class ScopedMemoryCreate(BaseModel):
    scope: Literal["workspace", "session"] = "workspace"
    kind: str = Field(default="fact", min_length=1, max_length=80)
    content: str = Field(min_length=1, max_length=4000)
    importance: int = Field(default=3, ge=1, le=5)


class WorkspaceCreate(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    name: str = Field(default="My Workspace", min_length=1, max_length=120)


class SessionCreate(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    title: str = Field(default="New conversation", min_length=1, max_length=160)


class FolderCreate(BaseModel):
    path: str = Field(min_length=1, max_length=1024)


class WorkspaceInstructionUpsert(BaseModel):
    folder_path: str = Field(default="", max_length=1024)
    content: str = Field(default="", max_length=8000)
    enabled: bool = True

    @field_validator("folder_path", "content", mode="before")
    @classmethod
    def trim_instruction_fields(cls, value):
        return value.strip() if isinstance(value, str) else value


class MCPCall(BaseModel):
    server: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class DeepAnalysisRequest(BaseModel):
    project: str = ""
    solution: str = ""
    folder: str = ""
    question: str = Field(min_length=3, max_length=12000)
    focus: str | None = Field(default=None, max_length=2000)


class GmailSendRequest(BaseModel):
    to: str = Field(min_length=3, max_length=500)
    subject: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=1, max_length=30000)
    attachment_file_ids: list[str] = Field(default_factory=list, max_length=10)


class GmailRecipientResolveRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    max_results: int = Field(default=10, ge=1, le=25)


class GmailDraftCreateRequest(BaseModel):
    to: str = Field(min_length=3, max_length=500)
    subject: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=1, max_length=30000)
    attachment_file_ids: list[str] = Field(default_factory=list, max_length=10)


class GmailDraftSendRequest(BaseModel):
    draft_id: str = Field(min_length=1, max_length=500)


class MCPActionCall(BaseModel):
    server: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class WebSearchRequest(BaseModel):
    query: str = Field(min_length=3, max_length=1000)
    search_context_size: Literal["low", "medium", "high"] = "low"


class PlaceSearchRequest(BaseModel):
    query: str = Field(min_length=3, max_length=500)
    location: str | None = Field(default=None, max_length=200)
    max_results: int = Field(default=8, ge=1, le=12)


class CalendarAvailabilityRequest(BaseModel):
    time_min: str = Field(min_length=10, max_length=64)
    time_max: str = Field(min_length=10, max_length=64)
    timezone: str = Field(min_length=1, max_length=100)
    calendar_ids: list[str] = Field(default_factory=lambda: ["primary"], min_length=1, max_length=20)

    @field_validator("calendar_ids")
    @classmethod
    def validate_calendar_ids(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values]
        if any(not value or len(value) > 254 for value in cleaned):
            raise ValueError("Calendar IDs must be non-empty and at most 254 characters")
        return cleaned


class CalendarEventCreateRequest(BaseModel):
    summary: str = Field(min_length=1, max_length=500)
    start: str = Field(min_length=10, max_length=64)
    end: str = Field(min_length=10, max_length=64)
    timezone: str = Field(min_length=1, max_length=100)
    attendees: list[str] = Field(default_factory=list, max_length=50)
    description: str = Field(default="", max_length=30000)
    location: str = Field(default="", max_length=2000)
    calendar_id: str = Field(default="primary", min_length=1, max_length=254)
    idempotency_key: str = Field(min_length=8, max_length=256)
    source_url: str | None = Field(default=None, max_length=2000)
    create_google_meet: bool = False

    @field_validator("attendees")
    @classmethod
    def validate_attendees(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip().lower() for value in values]
        if any(not re.fullmatch(r"[^\s@<>,;\x00-\x1f]+@[^\s@<>,;\x00-\x1f]+\.[^\s@<>,;\x00-\x1f]+", value) for value in cleaned):
            raise ValueError("Every attendee must be a valid email address")
        return list(dict.fromkeys(cleaned))


class DeckExportRequest(BaseModel):
    folder: str = Field(min_length=1, max_length=1024)
    selected_segment_paths: list[str] = Field(default_factory=list, max_length=30)
    audience: str = Field(default="", max_length=500)
    purpose: str = Field(default="", max_length=1000)


class ChartRegenerationRequest(BaseModel):
    chart_file_id: str = Field(min_length=1, max_length=200)
    instruction: str = Field(min_length=3, max_length=4000)

class BackgroundJobCreate(BaseModel):
    kind: Literal["briefing", "watch"] = "briefing"
    prompt: str = Field(min_length=3, max_length=12000)
    cadence_minutes: int = Field(default=1440, ge=1, le=10080)


class SessionSnapshotCreate(BaseModel):
    history: list[Any]
