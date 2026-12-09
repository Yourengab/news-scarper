"""RSS feed ingestion and 7-day deduplication (FR-1, FR-2)."""

from __future__ import annotations

import logging
import re
from calendar import timegm
from datetime import datetime, timezone
from html import unescape
from typing import Any

import feedparser
import httpx

from newsbot.config import AppConfig, SourceConfig
from newsbot.logging_setup import log_kv
from newsbot.pipeline.normalize import canonicalize_url, normalize_title
from newsbot.store.db import Database

logger = logging.getLogger(__name__)

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _clean_summary(raw: str) -> str:
    text = _HTML_TAG_RE.sub(" ", unescape(raw or ""))
    return re.sub(r"\s+", " ", text).strip()


def _parse_published_at(entry: Any) -> str | None:
    parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed_time is None:
        return None
    try:
        ts = timegm(parsed_time)
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")
    except Exception:
        return None


def ingest_feed_content(
    *,
    db: Database,
    source_id: int,
    source_name: str,
    run_id: int,
    feed_xml: str,
    dedup_window_days: int,
) -> dict[str, int]:
    """Parse RSS/Atom XML content and insert new/deduplicated articles."""
    stats = {"ingested": 0, "duplicate_url": 0, "duplicate_title": 0}
    parsed = feedparser.parse(feed_xml)

    for entry in parsed.entries:
        url_original = (entry.get("link") or "").strip()
        title = (entry.get("title") or "").strip()
        if not url_original or not title:
            continue

        url_canonical = canonicalize_url(url_original)
        title_norm = normalize_title(title)

        # NFR-1: Idempotency - existing canonical URLs are not re-inserted
        if db.article_exists_by_canonical(url_canonical):
            stats["duplicate_url"] += 1
            continue

        summary = _clean_summary(entry.get("summary") or entry.get("description") or "")
        published_at = _parse_published_at(entry)

        # FR-2: Title deduplication within 7-day window
        if db.title_exists_within_days(title_norm, dedup_window_days):
            db.insert_article(
                source_id=source_id,
                run_id=run_id,
                url_original=url_original,
                url_canonical=url_canonical,
                title=title,
                title_norm=title_norm,
                rss_summary=summary,
                published_at=published_at,
                status="skipped",
                skip_reason="duplicate",
            )
            stats["duplicate_title"] += 1
            continue

        inserted_id = db.insert_article(
            source_id=source_id,
            run_id=run_id,
            url_original=url_original,
            url_canonical=url_canonical,
            title=title,
            title_norm=title_norm,
            rss_summary=summary,
            published_at=published_at,
            status="discovered",
        )
        if inserted_id is not None:
            stats["ingested"] += 1

    log_kv(
        logger,
        logging.INFO,
        "feed_ingested",
        source=source_name,
        ingested=stats["ingested"],
        duplicate_url=stats["duplicate_url"],
        duplicate_title=stats["duplicate_title"],
    )
    return stats


def run_ingest(
    *,
    db: Database,
    config: AppConfig,
    run_id: int,
    source_ids: dict[str, int],
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Fetch and ingest all enabled RSS feeds. Feed errors do not abort the run."""
    total_stats: dict[str, Any] = {
        "feeds_ok": 0,
        "feeds_failed": 0,
        "ingested": 0,
        "duplicate_url": 0,
        "duplicate_title": 0,
        "feed_errors": {},
    }

    owns_client = client is None
    if owns_client:
        client = httpx.Client(
            headers={"User-Agent": config.global_cfg.user_agent},
            timeout=config.global_cfg.timeout_seconds,
            follow_redirects=True,
        )

    try:
        for src in config.sources:
            if not src.enabled:
                continue
            sid = source_ids[src.name]
            try:
                resp = client.get(src.feed_url)
                resp.raise_for_status()
                feed_stats = ingest_feed_content(
                    db=db,
                    source_id=sid,
                    source_name=src.name,
                    run_id=run_id,
                    feed_xml=resp.text,
                    dedup_window_days=config.global_cfg.dedup_window_days,
                )
                total_stats["feeds_ok"] += 1
                total_stats["ingested"] += feed_stats["ingested"]
                total_stats["duplicate_url"] += feed_stats["duplicate_url"]
                total_stats["duplicate_title"] += feed_stats["duplicate_title"]
            except Exception as exc:
                total_stats["feeds_failed"] += 1
                total_stats["feed_errors"][src.name] = str(exc)
                log_kv(
                    logger,
                    logging.ERROR,
                    "feed_ingest_failed",
                    source=src.name,
                    url=src.feed_url,
                    error=str(exc),
                )
    finally:
        if owns_client:
            client.close()

    return total_stats
