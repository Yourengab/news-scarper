"""Orchestrator for Bali cultural web discovery, scraping, extraction, and storage."""

from __future__ import annotations

from collections import Counter
import logging
from typing import Any
from urllib.parse import urlparse

import httpx

from newsbot.config import AppConfig
from newsbot.cultural.discovery import (
    DiscoveredURL,
    discover_from_rss,
    discover_from_search,
    select_varied_queries,
)
from newsbot.cultural.extractor import CulturalExtractor
from newsbot.cultural.repo import CulturalRepository
from newsbot.cultural.scraper import CulturalScraper
from newsbot.logging_setup import log_kv
from newsbot.store.db import Database

logger = logging.getLogger(__name__)


def collect_cultural_dataset(
    *,
    db: Database,
    config: AppConfig,
    limit: int = 20,
    queries: list[str] | tuple[str, ...] | None = None,
    rss_feeds: list[str] | None = None,
    max_per_domain: int = 2,
    http_client: httpx.Client | None = None,
    ollama_client: httpx.Client | None = None,
) -> dict[str, int]:
    """Run discovery -> scraping -> LLM extraction -> validation -> save."""
    stats = {
        "discovered": 0,
        "skipped_existing": 0,
        "scraped": 0,
        "relevant_pages": 0,
        "entities_saved": 0,
        "failed_pages": 0,
    }

    active_queries = list(queries) if queries is not None else select_varied_queries(count=5)
    discovered: list[DiscoveredURL] = []
    discovered.extend(
        discover_from_search(
            queries=active_queries,
            limit_per_query=max(3, limit // max(1, len(active_queries)) + 2),
            user_agent=config.global_cfg.user_agent,
            client=http_client,
        )
    )
    if rss_feeds:
        discovered.extend(
            discover_from_rss(
                feed_urls=rss_feeds,
                user_agent=config.global_cfg.user_agent,
                client=http_client,
            )
        )

    repo = CulturalRepository(db)
    already_collected = repo.get_collected_source_urls()

    # Cross-run deduplication + per-domain cap before applying --limit
    unique_urls: list[DiscoveredURL] = []
    seen: set[str] = set()
    domain_counts: Counter[str] = Counter()
    for item in discovered:
        if item.url in seen:
            continue
        seen.add(item.url)
        if item.url in already_collected:
            stats["skipped_existing"] += 1
            continue
        domain = urlparse(item.url).netloc.lower()
        if domain_counts[domain] >= max_per_domain:
            continue
        domain_counts[domain] += 1
        unique_urls.append(item)
        if len(unique_urls) >= limit:
            break

    stats["discovered"] = len(unique_urls)
    if not unique_urls:
        return stats

    with (
        CulturalScraper(
            user_agent=config.global_cfg.user_agent,
            timeout_seconds=config.global_cfg.timeout_seconds,
            delay_seconds=config.global_cfg.default_delay_seconds,
            max_retries=config.global_cfg.max_retries,
            client=http_client,
        ) as scraper,
        CulturalExtractor(
            cfg=config.ollama,
            model_override="qwen2.5:3b",
            client=ollama_client,
        ) as extractor,
    ):
        for item in unique_urls:
            try:
                page = scraper.scrape(item.url)
                if page is None:
                    continue
                stats["scraped"] += 1

                extraction = extractor.extract(
                    title=page.title,
                    url=page.url,
                    text=page.content,
                )
                if not extraction.is_relevant or not extraction.entities:
                    continue

                stats["relevant_pages"] += 1
                src_id = repo.get_or_create_source(
                    name=page.domain,
                    url=f"https://{page.domain}",
                    source_type="web",
                    access_method=item.method,
                )

                for ent in extraction.entities:
                    evidence_text = ent.evidence_quote.strip()
                    if not evidence_text:
                        continue

                    cat_id = repo.get_or_create_category(ent.category)
                    loc_id = (
                        repo.get_or_create_location(name=ent.location, province="Bali")
                        if ent.location
                        else None
                    )
                    entity_id = repo.upsert_entity(
                        name=ent.name,
                        entity_type=ent.entity_type,
                        category_id=cat_id,
                        origin_location_id=loc_id,
                        description=ent.description,
                        cultural_context=ent.cultural_context,
                        verification_status="unverified",
                    )
                    for k, v in ent.attributes.items():
                        if k and v:
                            repo.add_attribute(entity_id=entity_id, attr_key=k, attr_value=v)

                    repo.add_evidence(
                        entity_id=entity_id,
                        source_id=src_id,
                        evidence_text=evidence_text,
                        source_url=page.url,
                        publication_date=page.published_at,
                        extraction_method="llm_assisted",
                        verification_status="unverified",
                    )
                    stats["entities_saved"] += 1

            except Exception as exc:
                stats["failed_pages"] += 1
                log_kv(
                    logger,
                    logging.WARNING,
                    "cultural_collect_page_failed",
                    url=item.url,
                    error=str(exc),
                )

    log_kv(logger, logging.INFO, "cultural_collect_complete", **stats)
    return stats
