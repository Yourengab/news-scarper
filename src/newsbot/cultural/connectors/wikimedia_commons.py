"""Wikimedia Commons API connector for cultural media metadata."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from newsbot.cultural.repo import CulturalRepository
from newsbot.logging_setup import log_kv

logger = logging.getLogger(__name__)

COMMONS_API = "https://commons.wikimedia.org/w/api.php"


def collect_commons_media(
    *,
    repo: CulturalRepository,
    entity_id: int,
    search_query: str,
    limit: int = 3,
    user_agent: str = "newsbot/1.0",
    client: httpx.Client | None = None,
) -> int:
    """Search Wikimedia Commons for media metadata (no file download). Returns count added."""
    owns_client = client is None
    if owns_client:
        client = httpx.Client(headers={"User-Agent": user_agent}, timeout=15.0)

    added = 0
    try:
        resp = client.get(
            COMMONS_API,
            params={
                "action": "query",
                "list": "search",
                "srsearch": search_query,
                "srnamespace": "6",
                "srlimit": str(limit),
                "format": "json",
            },
        )
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        items = data.get("query", {}).get("search", [])
        if not items:
            return 0

        src_id = repo.get_or_create_source(
            name="Wikimedia Commons",
            url="https://commons.wikimedia.org",
            institution="Wikimedia Foundation",
            source_type="media_repository",
            publisher="Wikimedia Foundation",
            license="CC BY-SA / Public Domain",
            access_method="api",
        )

        for item in items:
            title = item.get("title") or ""
            if not title:
                continue
            file_url = f"https://commons.wikimedia.org/wiki/{title.replace(' ', '_')}"
            ext = title.rsplit(".", 1)[-1].lower() if "." in title else None
            media_type = "audio" if ext in ("ogg", "wav", "mp3", "flac") else "image"
            repo.add_media(
                entity_id=entity_id,
                source_id=src_id,
                media_type=media_type,
                url=file_url,
                title=title,
                license="See Wikimedia Commons file page",
                file_format=ext,
            )
            added += 1

        log_kv(logger, logging.INFO, "cultural_commons_collected", entity_id=entity_id, added=added)
        return added
    except Exception as exc:
        log_kv(logger, logging.WARNING, "cultural_commons_failed", query=search_query, error=str(exc))
        return 0
    finally:
        if owns_client:
            client.close()
