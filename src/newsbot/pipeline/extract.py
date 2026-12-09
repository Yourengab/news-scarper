"""Article text extraction with trafilatura and RSS summary fallback (FR-5)."""

from __future__ import annotations

import hashlib
import logging

import trafilatura

from newsbot.config import AppConfig
from newsbot.logging_setup import log_kv
from newsbot.store.db import Database

logger = logging.getLogger(__name__)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def run_extract(
    *,
    db: Database,
    config: AppConfig,
    run_id: int,
) -> dict[str, int]:
    """Extract main text from scraped articles, falling back to RSS summary."""
    stats = {"extracted_full": 0, "extracted_rss": 0, "failed_no_content": 0}
    scraped = db.get_articles_by_status("scraped")
    min_chars = config.global_cfg.min_content_chars

    for row in scraped:
        html_raw = row["html_raw"] or ""
        extracted = trafilatura.extract(html_raw) if html_raw else None

        if extracted and len(extracted.strip()) >= min_chars:
            text = extracted.strip()
            db.save_article_content(row["id"], text)
            db.update_article_status(
                row["id"],
                status="extracted",
                run_id=run_id,
                content_source="full",
                content_hash=_sha256(text),
            )
            stats["extracted_full"] += 1
            continue

        rss_summary = (row["rss_summary"] or "").strip()
        if rss_summary:
            db.save_article_content(row["id"], rss_summary)
            db.update_article_status(
                row["id"],
                status="extracted",
                run_id=run_id,
                content_source="rss_summary",
                content_hash=_sha256(rss_summary),
            )
            stats["extracted_rss"] += 1
            continue

        db.update_article_status(
            row["id"],
            status="failed",
            run_id=run_id,
            content_source="none",
            last_error="no_content",
        )
        stats["failed_no_content"] += 1
        log_kv(logger, logging.WARNING, "extract_no_content", article_id=row["id"])

    log_kv(
        logger,
        logging.INFO,
        "extract_complete",
        extracted_full=stats["extracted_full"],
        extracted_rss=stats["extracted_rss"],
        failed_no_content=stats["failed_no_content"],
    )
    return stats
