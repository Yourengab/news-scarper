"""Wikipedia Bahasa Indonesia API connector for cultural entities."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from newsbot.cultural.repo import CulturalRepository
from newsbot.logging_setup import log_kv

logger = logging.getLogger(__name__)

WIKIPEDIA_ID_API = "https://id.wikipedia.org/w/api.php"


def collect_wikipedia_entity(
    *,
    repo: CulturalRepository,
    page_title: str,
    category_name: str,
    entity_type: str = "concept",
    user_agent: str = "newsbot/1.0",
    client: httpx.Client | None = None,
) -> int | None:
    """Fetch a Wikipedia ID page intro and store it with provenance. Returns entity_id."""
    owns_client = client is None
    if owns_client:
        client = httpx.Client(headers={"User-Agent": user_agent}, timeout=15.0)

    try:
        resp = client.get(
            WIKIPEDIA_ID_API,
            params={
                "action": "query",
                "titles": page_title,
                "prop": "extracts|info",
                "exintro": "1",
                "explaintext": "1",
                "inprop": "url",
                "format": "json",
            },
        )
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        pages = data.get("query", {}).get("pages", {})
        if not pages:
            return None

        page = next(iter(pages.values()))
        if "missing" in page:
            return None

        title = page.get("title") or page_title.replace("_", " ")
        extract = (page.get("extract") or "").strip()
        fullurl = page.get("fullurl") or f"https://id.wikipedia.org/wiki/{page_title}"
        if not extract:
            return None

        cat_id = repo.get_or_create_category(category_name)
        src_id = repo.get_or_create_source(
            name="Wikipedia Bahasa Indonesia",
            url="https://id.wikipedia.org",
            institution="Wikimedia Foundation",
            source_type="encyclopedia_api",
            publisher="Wikimedia Foundation",
            license="CC BY-SA 4.0",
            access_method="api",
        )
        entity_id = repo.upsert_entity(
            name=title,
            entity_type=entity_type,
            category_id=cat_id,
            description=extract,
            verification_status="source_verified",
        )
        repo.add_evidence(
            entity_id=entity_id,
            source_id=src_id,
            evidence_text=extract,
            source_url=fullurl,
            extraction_method="api",
            verification_status="source_verified",
        )
        log_kv(logger, logging.INFO, "cultural_wikipedia_collected", entity=title, entity_id=entity_id)
        return entity_id
    except Exception as exc:
        log_kv(logger, logging.WARNING, "cultural_wikipedia_failed", page=page_title, error=str(exc))
        return None
    finally:
        if owns_client:
            client.close()
