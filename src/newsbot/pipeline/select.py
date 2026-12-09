"""Article filtering, scoring, and top-N selection per source (FR-3)."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from newsbot.config import AppConfig
from newsbot.logging_setup import log_kv
from newsbot.store.db import Database

logger = logging.getLogger(__name__)


def score_article(
    *,
    title: str,
    summary: str,
    published_at: str | None,
    keywords: list[str],
    now: datetime | None = None,
) -> tuple[float, int]:
    """Compute (total_score, keyword_match_count) for an article."""
    haystack = f"{title} {summary}".lower()
    matched = sum(1 for kw in keywords if kw.lower() in haystack)

    recency_bonus = 0.0
    if published_at:
        try:
            pub_dt = datetime.fromisoformat(published_at)
            if pub_dt.tzinfo is None:
                pub_dt = pub_dt.replace(tzinfo=timezone.utc)
            ref_now = now or datetime.now(timezone.utc)
            age_hours = max(0.0, (ref_now - pub_dt).total_seconds() / 3600.0)
            recency_bonus = max(0.0, 1.0 - (age_hours / 168.0))
        except ValueError:
            recency_bonus = 0.0

    return float(matched) + recency_bonus, matched


def run_select(
    *,
    db: Database,
    config: AppConfig,
    run_id: int,
) -> dict[str, int]:
    """Filter, score, and select top-N discovered articles per source."""
    stats = {"selected": 0, "skipped_no_match": 0, "skipped_rank_cutoff": 0}
    discovered = db.get_articles_by_status("discovered")
    if not discovered:
        return stats

    source_category = {src.name: src.category for src in config.sources}
    by_source: dict[str, list[Any]] = defaultdict(list)
    for row in discovered:
        by_source[row["source_name"]].append(row)

    now = datetime.now(timezone.utc)

    for source_name, rows in by_source.items():
        cat_name = source_category.get(source_name, "")
        cat_cfg = config.categories.get(cat_name)
        keywords = cat_cfg.keywords if cat_cfg else []

        candidates: list[tuple[float, Any]] = []
        for row in rows:
            score, matched = score_article(
                title=row["title"],
                summary=row["rss_summary"],
                published_at=row["published_at"],
                keywords=keywords,
                now=now,
            )
            if keywords and matched == 0:
                db.update_article_status(
                    row["id"],
                    status="skipped",
                    run_id=run_id,
                    skip_reason="no_keyword_match",
                    score=score,
                )
                stats["skipped_no_match"] += 1
            else:
                candidates.append((score, row))

        # Rank descending by score, then by id ascending for determinism
        candidates.sort(key=lambda item: (-item[0], item[1]["id"]))
        max_per_run = rows[0]["source_max_per_run"]

        for idx, (score, row) in enumerate(candidates):
            if idx < max_per_run:
                db.update_article_status(
                    row["id"],
                    status="selected",
                    run_id=run_id,
                    score=score,
                )
                stats["selected"] += 1
            else:
                db.update_article_status(
                    row["id"],
                    status="skipped",
                    run_id=run_id,
                    skip_reason="rank_cutoff",
                    score=score,
                )
                stats["skipped_rank_cutoff"] += 1

    log_kv(
        logger,
        logging.INFO,
        "selection_complete",
        selected=stats["selected"],
        skipped_no_match=stats["skipped_no_match"],
        skipped_rank_cutoff=stats["skipped_rank_cutoff"],
    )
    return stats
