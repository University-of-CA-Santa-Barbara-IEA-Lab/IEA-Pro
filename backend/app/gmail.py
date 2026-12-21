from __future__ import annotations

import base64
from email.header import decode_header
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from typing import Any
from googleapiclient.discovery import build

from .google_auth import GMAIL_SCOPES, finish_google_oauth, google_credentials, start_google_oauth

SCOPES = sorted(GMAIL_SCOPES)
start_oauth = start_google_oauth
finish_oauth = finish_google_oauth


def _service(session_id: str):
    return build("gmail", "v1", credentials=google_credentials(session_id, GMAIL_SCOPES), cache_discovery=False)


def gmail_status(session_id: str) -> dict[str, Any]:
    try:
        service = _service(session_id)
        profile = service.users().getProfile(userId="me").execute()
        return {"connected": True, "email": profile.get("emailAddress")}
    except RuntimeError:
        return {"connected": False, "email": None}


def _decode_header(value: str | None) -> str:
    if not value:
        return ""
    chunks: list[str] = []
    for part, encoding in decode_header(value):
        if isinstance(part, bytes):
            chunks.append(part.decode(encoding or "utf-8", errors="replace"))
        else:
            chunks.append(part)
    return "".join(chunks)


def _header_map(payload: dict[str, Any]) -> dict[str, str]:
    return {h.get("name", "").lower(): _decode_header(h.get("value")) for h in payload.get("headers", [])}


def _message_raw(to: str, subject: str, body: str, attachments: list[dict[str, Any]] | None = None) -> str:
    message = EmailMessage()
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    for attachment in attachments or []:
        mime_type = str(attachment.get("mime_type") or "application/octet-stream")
        maintype, _, subtype = mime_type.partition("/")
        if not subtype:
            maintype, subtype = "application", "octet-stream"
        message.add_attachment(
            attachment["content"], maintype=maintype, subtype=subtype,
            filename=attachment["filename"],
        )
    return base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")


def _body_text(payload: dict[str, Any]) -> str:
    def decode_data(data: str) -> str:
        pad = "=" * (-len(data) % 4)
        return base64.urlsafe_b64decode(data + pad).decode("utf-8", errors="replace")

    if payload.get("mimeType") == "text/plain" and payload.get("body", {}).get("data"):
        return decode_data(payload["body"]["data"])
    for part in payload.get("parts", []) or []:
        text = _body_text(part)
        if text:
            return text
    if payload.get("body", {}).get("data"):
        return decode_data(payload["body"]["data"])
    return ""


def search_messages(session_id: str, query: str, max_results: int = 10) -> list[dict[str, Any]]:
    service = _service(session_id)
    result = service.users().messages().list(
        userId="me", q=query, maxResults=max(1, min(max_results, 25))
    ).execute()
    messages = []
    for item in result.get("messages", []) or []:
        msg = service.users().messages().get(
            userId="me", id=item["id"], format="metadata", metadataHeaders=["From", "To", "Cc", "Subject", "Date"]
        ).execute()
        headers = _header_map(msg.get("payload", {}))
        messages.append({
            "id": msg.get("id"),
            "thread_id": msg.get("threadId"),
            "from": headers.get("from", ""),
            "to": headers.get("to", ""),
            "cc": headers.get("cc", ""),
            "subject": headers.get("subject", "(no subject)"),
            "date": headers.get("date", ""),
            "snippet": msg.get("snippet", ""),
        })
    return messages


def get_message(session_id: str, message_id: str) -> dict[str, Any]:
    service = _service(session_id)
    msg = service.users().messages().get(userId="me", id=message_id, format="full").execute()
    headers = _header_map(msg.get("payload", {}))
    body = _body_text(msg.get("payload", {}))
    return {
        "id": msg.get("id"),
        "thread_id": msg.get("threadId"),
        "from": headers.get("from", ""),
        "to": headers.get("to", ""),
        "subject": headers.get("subject", "(no subject)"),
        "date": headers.get("date", ""),
        "snippet": msg.get("snippet", ""),
        "body": body[:20000],
    }


def send_message(session_id: str, to: str, subject: str, body: str, attachments: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Send mail. Call this only after an explicit human approval gate in the realtime UI."""
    service = _service(session_id)
    sent = service.users().messages().send(userId="me", body={"raw": _message_raw(to, subject, body, attachments)}).execute()
    return {"sent": True, "id": sent.get("id"), "thread_id": sent.get("threadId"), "to": to, "subject": subject, "attachments": [item["filename"] for item in attachments or []]}


def resolve_recipient(session_id: str, name: str, max_results: int = 10) -> dict[str, Any]:
    from .contacts import find_contacts

    saved = find_contacts(session_id, name)
    if saved:
        return {"query": name, "matches": saved[:max_results], "ambiguous": len(saved) > 1}
    service = _service(session_id)
    query = f'"{name}" newer_than:5y'
    result = service.users().messages().list(
        userId="me", q=query, maxResults=max(1, min(max_results, 25))
    ).execute()
    candidates: dict[str, dict[str, Any]] = {}
    target = name.strip().lower()
    for item in result.get("messages", []) or []:
        msg = service.users().messages().get(
            userId="me", id=item["id"], format="metadata", metadataHeaders=["From", "To", "Cc", "Subject", "Date"]
        ).execute()
        headers = _header_map(msg.get("payload", {}))
        for header_name in ("from", "to", "cc"):
            for display_name, address in getaddresses([headers.get(header_name, "")]):
                if not address:
                    continue
                label = display_name or parseaddr(address)[0] or address
                haystack = f"{label} {address}".lower()
                if target and target not in haystack:
                    continue
                existing = candidates.setdefault(address.lower(), {
                    "name": label,
                    "email": address,
                    "count": 0,
                    "latest_date": "",
                    "examples": [],
                })
                existing["count"] += 1
                existing["latest_date"] = headers.get("date", "") or existing["latest_date"]
                if len(existing["examples"]) < 3:
                    existing["examples"].append({
                        "message_id": msg.get("id"),
                        "subject": headers.get("subject", "(no subject)"),
                        "date": headers.get("date", ""),
                        "source": header_name,
                    })
    matches = sorted(candidates.values(), key=lambda item: item["count"], reverse=True)
    return {"query": name, "matches": matches[:max_results], "ambiguous": len(matches) > 1}


def create_draft(session_id: str, to: str, subject: str, body: str, attachments: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    service = _service(session_id)
    draft = service.users().drafts().create(
        userId="me",
        body={"message": {"raw": _message_raw(to, subject, body, attachments)}},
    ).execute()
    return {"draft_created": True, "draft_id": draft.get("id"), "message_id": draft.get("message", {}).get("id"), "to": to, "subject": subject, "attachments": [item["filename"] for item in attachments or []]}


def send_draft(session_id: str, draft_id: str) -> dict[str, Any]:
    service = _service(session_id)
    sent = service.users().drafts().send(userId="me", body={"id": draft_id}).execute()
    return {"sent": True, "id": sent.get("id"), "thread_id": sent.get("threadId"), "draft_id": draft_id}
