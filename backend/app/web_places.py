from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus

import httpx

from .config import get_settings


class PlacesKeyRestrictionError(RuntimeError):
    """Google rejected the backend key's application restrictions."""


def _extract_response_text(payload: dict[str, Any]) -> str:
    if payload.get("output_text"):
        return str(payload["output_text"])
    chunks: list[str] = []
    for item in payload.get("output", []) or []:
        if item.get("type") != "message":
            continue
        for content in item.get("content", []) or []:
            if content.get("type") in {"output_text", "text"} and content.get("text"):
                chunks.append(str(content["text"]))
    return "\n".join(chunks).strip()


def _extract_sources(payload: dict[str, Any]) -> list[dict[str, str]]:
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    for source in payload.get("sources", []) or []:
        url = source.get("url") or source.get("uri")
        if not url or url in seen:
            continue
        seen.add(url)
        sources.append({
            "id": f"web-{len(sources) + 1}",
            "kind": "web",
            "title": source.get("title") or url,
            "url": url,
        })
    for item in payload.get("output", []) or []:
        for content in item.get("content", []) or []:
            for annotation in content.get("annotations", []) or []:
                url = annotation.get("url")
                if not url or url in seen:
                    continue
                seen.add(url)
                sources.append({
                    "id": f"web-{len(sources) + 1}",
                    "kind": "web",
                    "title": annotation.get("title") or url,
                    "url": url,
                })
    return sources


async def web_search(query: str, search_context_size: str = "low") -> dict[str, Any]:
    settings = get_settings()
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is not configured")
    async with httpx.AsyncClient(timeout=45) as client:
        response = await client.post(
            "https://api.openai.com/v1/responses",
            headers={
                "Authorization": f"Bearer {settings.openai_api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": settings.text_model,
                "tools": [{"type": "web_search", "search_context_size": search_context_size}],
                "input": query,
            },
        )
        response.raise_for_status()
    payload = response.json()
    return {
        "answer": _extract_response_text(payload),
        "sources": _extract_sources(payload),
        "raw_id": payload.get("id"),
    }


async def search_places(query: str, location: str | None = None, max_results: int = 8) -> dict[str, Any]:
    settings = get_settings()
    if not settings.google_maps_api_key:
        raise RuntimeError("GOOGLE_MAPS_API_KEY is not configured")
    text_query = f"{query} in {location}" if location else query
    field_mask = ",".join([
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.location",
        "places.rating",
        "places.userRatingCount",
        "places.priceLevel",
        "places.primaryTypeDisplayName",
        "places.nationalPhoneNumber",
        "places.websiteUri",
        "places.googleMapsUri",
        "places.regularOpeningHours",
    ])
    async with httpx.AsyncClient(timeout=25) as client:
        response = await client.post(
            "https://places.googleapis.com/v1/places:searchText",
            headers={
                "Content-Type": "application/json",
                "X-Goog-Api-Key": settings.google_maps_api_key,
                "X-Goog-FieldMask": field_mask,
            },
            json={"textQuery": text_query, "maxResultCount": max(1, min(max_results, 12))},
        )
        if response.status_code == 403:
            try:
                error = response.json().get("error", {})
                details = error.get("details", []) if isinstance(error, dict) else []
                referrer_blocked = any(
                    isinstance(detail, dict)
                    and detail.get("reason") == "API_KEY_HTTP_REFERRER_BLOCKED"
                    for detail in (details if isinstance(details, list) else [])
                )
            except (ValueError, AttributeError):
                referrer_blocked = False
            if referrer_blocked:
                raise PlacesKeyRestrictionError(
                    "Google Places rejected GOOGLE_MAPS_API_KEY because it has Website "
                    "(HTTP referrer) restrictions. This request runs on the backend and "
                    "has no browser referrer. Configure a separate server key restricted "
                    "to Places API (New) and your backend's public outbound IP address "
                    "in Google Cloud Console, set GOOGLE_MAPS_API_KEY in backend/.env, "
                    "and restart the backend. Keep the website-restricted key in "
                    "GOOGLE_MAPS_EMBED_API_KEY. See docs/GOOGLE_MAPS_SETUP.md."
                )
        response.raise_for_status()
    places = []
    for item in response.json().get("places", []) or []:
        location_obj = item.get("location") or {}
        display_name = item.get("displayName") or {}
        opening = item.get("regularOpeningHours") or {}
        place = {
            "id": item.get("id"),
            "name": display_name.get("text") or item.get("id") or "Place",
            "address": item.get("formattedAddress"),
            "latitude": location_obj.get("latitude"),
            "longitude": location_obj.get("longitude"),
            "rating": item.get("rating"),
            "user_rating_count": item.get("userRatingCount"),
            "price_level": item.get("priceLevel"),
            "type": (item.get("primaryTypeDisplayName") or {}).get("text"),
            "phone": item.get("nationalPhoneNumber"),
            "website": item.get("websiteUri"),
            "google_maps_uri": item.get("googleMapsUri"),
            "open_now": opening.get("openNow"),
        }
        places.append(place)
    embed_key = settings.google_maps_embed_api_key
    map_query = f"place_id:{places[0]['id']}" if places else text_query
    return {
        "query": text_query,
        "places": places,
        "map": {
            "embed_url": f"https://www.google.com/maps/embed/v1/place?key={embed_key}&q={quote_plus(map_query)}" if embed_key else None,
            "center": {"latitude": places[0]["latitude"], "longitude": places[0]["longitude"]} if places else None,
        },
        "sources": [
            {
                "id": f"place-{index + 1}",
                "kind": "web",
                "title": place["name"],
                "detail": place.get("address") or "Google Places",
                "url": place.get("google_maps_uri"),
            }
            for index, place in enumerate(places)
        ],
    }
