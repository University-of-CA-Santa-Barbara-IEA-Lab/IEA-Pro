from __future__ import annotations

import json
import secrets
from urllib.parse import parse_qs, urlsplit

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

from .config import get_settings
from .db import consume_oauth_state, get_google_credentials, save_google_credentials, save_oauth_state

GMAIL_SCOPES = frozenset({
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.send",
})
CALENDAR_SCOPES = frozenset({
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.freebusy",
})
GOOGLE_SCOPES = sorted(GMAIL_SCOPES | CALENDAR_SCOPES)


def _client_config() -> dict:
    settings = get_settings()
    if not settings.google_client_id or not settings.google_client_secret:
        raise RuntimeError("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET are not configured")
    return {
        "web": {
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [settings.google_redirect_uri],
        }
    }


def start_google_oauth(workspace_id: str) -> str:
    settings = get_settings()
    state = secrets.token_urlsafe(32)
    flow = Flow.from_client_config(
        _client_config(), scopes=GOOGLE_SCOPES, state=state, autogenerate_code_verifier=True
    )
    flow.redirect_uri = settings.google_redirect_uri
    authorization_url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    save_oauth_state(state, workspace_id, flow.code_verifier)
    return authorization_url


def finish_google_oauth(state: str, authorization_response: str) -> str:
    settings = get_settings()
    params = parse_qs(urlsplit(authorization_response).query, keep_blank_values=True)
    if not state or params.get("state") != [state]:
        raise RuntimeError("Invalid OAuth state")
    oauth_state = consume_oauth_state(state)
    if not oauth_state:
        raise RuntimeError("Invalid or expired OAuth state")
    workspace_id = oauth_state["session_id"]
    code_verifier = oauth_state["code_verifier"]
    if not code_verifier:
        raise RuntimeError("OAuth request predates PKCE support; please connect Google again")
    if "error" in params:
        raise RuntimeError("Google did not grant authorization")
    codes = params.get("code", [])
    if len(codes) != 1 or not codes[0]:
        raise RuntimeError("Missing or invalid OAuth authorization code")
    flow = Flow.from_client_config(
        _client_config(), scopes=GOOGLE_SCOPES, state=state,
        code_verifier=code_verifier, autogenerate_code_verifier=False,
    )
    flow.redirect_uri = settings.google_redirect_uri
    flow.fetch_token(code=codes[0])
    save_google_credentials(workspace_id, flow.credentials.to_json())
    return workspace_id


def google_credentials(workspace_id: str, required_scopes: set[str] | frozenset[str]) -> Credentials:
    raw = get_google_credentials(workspace_id)
    if not raw:
        raise RuntimeError("Google is not connected")
    info = json.loads(raw)
    granted = set(info.get("scopes") or [])
    missing = set(required_scopes) - granted
    if missing:
        product = "Calendar" if missing & CALENDAR_SCOPES else "Gmail"
        raise RuntimeError(f"Reconnect Google to grant the required {product} permissions")
    creds = Credentials.from_authorized_user_info(info, sorted(granted or required_scopes))
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        save_google_credentials(workspace_id, creds.to_json())
    if not creds.valid:
        raise RuntimeError("Google authorization is no longer valid")
    return creds
