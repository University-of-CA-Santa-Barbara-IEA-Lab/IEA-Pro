from __future__ import annotations

import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from .google_auth import CALENDAR_SCOPES, google_credentials


def _service(workspace_id: str):
    return build(
        "calendar", "v3",
        credentials=google_credentials(workspace_id, CALENDAR_SCOPES),
        cache_discovery=False,
    )


def _validated_interval(start: str, end: str, timezone_name: str) -> tuple[datetime, datetime]:
    try:
        ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown IANA timezone: {timezone_name}") from exc

    def parse(value: str) -> datetime:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Calendar times must be valid RFC3339 date-times") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("Calendar times must include a UTC offset")
        return parsed

    start_at, end_at = parse(start), parse(end)
    if end_at <= start_at:
        raise ValueError("Calendar end time must be after start time")
    return start_at, end_at


def calendar_status(workspace_id: str) -> dict:
    try:
        service = _service(workspace_id)
        result = service.events().list(
            calendarId="primary", maxResults=1, singleEvents=True,
            timeMin=datetime.now().astimezone().isoformat(),
        ).execute()
        return {"connected": True, "needs_reconnect": False, "calendar_id": "primary", "reachable": result is not None}
    except RuntimeError as exc:
        return {"connected": False, "needs_reconnect": "Reconnect Google" in str(exc), "calendar_id": None, "error": str(exc)}
    except HttpError as exc:
        return {"connected": False, "needs_reconnect": exc.resp.status in {401, 403}, "calendar_id": None, "error": str(exc)}


def query_free_busy(
    workspace_id: str,
    time_min: str,
    time_max: str,
    timezone_name: str,
    calendar_ids: list[str],
) -> dict:
    _validated_interval(time_min, time_max, timezone_name)
    unique_ids = list(dict.fromkeys(calendar_ids))
    result = _service(workspace_id).freebusy().query(body={
        "timeMin": time_min,
        "timeMax": time_max,
        "timeZone": timezone_name,
        "items": [{"id": calendar_id} for calendar_id in unique_ids],
    }).execute()
    calendars = []
    response_calendars = result.get("calendars", {})
    for calendar_id in unique_ids:
        item = response_calendars.get(calendar_id, {})
        busy = item.get("busy", []) or []
        errors = item.get("errors", []) or []
        calendars.append({
            "calendar_id": calendar_id,
            "available": not busy and not errors,
            "busy": busy,
            "errors": errors,
        })
    return {
        "time_min": result.get("timeMin", time_min),
        "time_max": result.get("timeMax", time_max),
        "timezone": timezone_name,
        "calendars": calendars,
        "all_available": all(item["available"] for item in calendars),
    }


def _event_id(workspace_id: str, idempotency_key: str) -> str:
    # Google event IDs use base32hex characters. A SHA-256 hex digest is a
    # compatible, deterministic subset and makes retried approvals safe.
    digest = hashlib.sha256(f"{workspace_id}:{idempotency_key}".encode()).hexdigest()
    return f"vc{digest[:48]}"


def create_event(
    workspace_id: str,
    *,
    summary: str,
    start: str,
    end: str,
    timezone_name: str,
    attendees: list[str],
    description: str = "",
    location: str = "",
    calendar_id: str = "primary",
    idempotency_key: str,
    source_url: str | None = None,
    create_google_meet: bool = False,
) -> dict:
    _validated_interval(start, end, timezone_name)
    event_id = _event_id(workspace_id, idempotency_key)
    body: dict = {
        "id": event_id,
        "summary": summary,
        "description": description,
        "location": location,
        "start": {"dateTime": start, "timeZone": timezone_name},
        "end": {"dateTime": end, "timeZone": timezone_name},
        "attendees": [{"email": email} for email in list(dict.fromkeys(attendees))],
        "guestsCanModify": False,
        "extendedProperties": {"private": {"voiceCanvasIdempotencyKey": idempotency_key[:256]}},
    }
    if source_url:
        body["source"] = {"title": "Voice Canvas source", "url": source_url}
    params: dict = {
        "calendarId": calendar_id,
        "body": body,
        "sendUpdates": "all" if attendees else "none",
    }
    if create_google_meet:
        body["conferenceData"] = {
            "createRequest": {
                "requestId": hashlib.sha256(idempotency_key.encode()).hexdigest()[:32],
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
            }
        }
        params["conferenceDataVersion"] = 1

    service = _service(workspace_id)
    try:
        event = service.events().insert(**params).execute()
        already_exists = False
    except HttpError as exc:
        if exc.resp.status != 409:
            raise
        event = service.events().get(calendarId=calendar_id, eventId=event_id).execute()
        already_exists = True
    return {
        "created": not already_exists,
        "already_exists": already_exists,
        "id": event.get("id", event_id),
        "html_link": event.get("htmlLink"),
        "status": event.get("status"),
        "summary": event.get("summary", summary),
        "start": event.get("start", body["start"]),
        "end": event.get("end", body["end"]),
        "location": event.get("location", location),
        "attendees": event.get("attendees", body["attendees"]),
        "hangout_link": event.get("hangoutLink"),
    }
