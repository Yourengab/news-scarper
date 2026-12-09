"""Plain-text daily email newsletter generator."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from newsbot.config import AppConfig
from newsbot.logging_setup import log_kv
from newsbot.notify import send_notification
from newsbot.store.db import Database

logger = logging.getLogger(__name__)


def _format_published_date(published_at: str | None) -> str:
    if not published_at:
        return "Unknown"
    try:
        dt = datetime.fromisoformat(published_at)
        return dt.strftime("%d %B %Y")
    except ValueError:
        return published_at


def format_newsletter(
    *,
    run_id: int,
    run_status: str,
    stats: dict[str, Any],
    articles: list[Any],
    run_timestamp: str | None = None,
) -> tuple[str, str]:
    """Build (subject, plain_text_body) for a pipeline run."""
    subject = f"Newsbot Daily Briefing - Run #{run_id}"
    ts = run_timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")

    ingest_stats = stats.get("ingest", {})
    select_stats = stats.get("select", {})
    fetch_stats = stats.get("fetch", {})
    extract_stats = stats.get("extract", {})
    summarize_stats = stats.get("summarize", {})

    feeds_ok = int(ingest_stats.get("feeds_ok", 0))
    feeds_failed = int(ingest_stats.get("feeds_failed", 0))
    feeds_processed = feeds_ok + feeds_failed
    discovered = int(ingest_stats.get("ingested", 0))
    selected = int(select_stats.get("selected", 0))
    fetched = int(fetch_stats.get("scraped", 0))
    extracted = int(extract_stats.get("extracted_full", 0)) + int(
        extract_stats.get("extracted_rss", 0)
    )
    summarized = int(summarize_stats.get("success", 0)) + int(
        summarize_stats.get("reused", 0)
    )
    summarize_failed = int(summarize_stats.get("failed", 0))
    summarize_fallback = int(summarize_stats.get("fallback", 0))

    lines = [
        "NEWSBOT DAILY BRIEFING",
        "",
        f"Run ID: {run_id}",
        f"Status: {run_status.upper()}",
        f"Timestamp: {ts}",
        "",
        "PIPELINE STATISTICS",
        "",
        f"RSS feeds processed: {feeds_processed}",
        f"Successful feeds: {feeds_ok}",
        f"Failed feeds: {feeds_failed}",
        f"Articles discovered: {discovered}",
        f"Articles selected: {selected}",
        f"Articles fetched: {fetched}",
        f"Articles extracted: {extracted}",
        f"Articles summarized: {summarized}",
        f"AI summarization failures: {summarize_failed}",
        f"Articles using fallback summaries: {summarize_fallback}",
        "",
        "---",
        "",
    ]

    if not articles:
        lines.append("No articles were available for this run.")
    else:
        for idx, row in enumerate(articles, start=1):
            summary_text = (row["ai_summary"] or row["rss_summary"] or "Ringkasan tidak tersedia.").strip()
            pub_date = _format_published_date(row["published_at"])
            lines.extend(
                [
                    f"{idx}. {row['title']}",
                    "",
                    f"Source: {row['source_name']}",
                    f"Published: {pub_date}",
                    "",
                    summary_text,
                    "",
                    "Read original article:",
                    row["url_canonical"],
                    "",
                    "---",
                    "",
                ]
            )

    return subject, "\n".join(lines).rstrip() + "\n"


def send_newsletter_for_run(
    *,
    db: Database,
    config: AppConfig,
    run_id: int,
    run_status: str,
    stats: dict[str, Any],
) -> bool:
    """Generate and send the newsletter for a completed full run. Never raises."""
    if db.is_newsletter_sent(run_id):
        log_kv(logger, logging.INFO, "newsletter_already_sent", run_id=run_id)
        return True

    articles = db.get_extracted_articles_for_run(run_id)
    log_kv(
        logger,
        logging.INFO,
        "newsletter_generation_started",
        run_id=run_id,
        article_count=len(articles),
    )

    subject, body = format_newsletter(
        run_id=run_id,
        run_status=run_status,
        stats=stats,
        articles=articles,
    )

    sent = send_notification(config.notifications, subject, body)
    if sent:
        db.record_newsletter_delivery(run_id, "sent")
        log_kv(logger, logging.INFO, "newsletter_email_sent", run_id=run_id)
        return True

    db.record_newsletter_delivery(run_id, "failed", error="send_notification returned False")
    log_kv(logger, logging.WARNING, "newsletter_email_failed", run_id=run_id)
    return False
