"""Plain-text and HTML daily email newsletter generator with categorization."""

from __future__ import annotations

import logging
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from premailer import transform

from newsbot.config import AppConfig, CategoryConfig
from newsbot.logging_setup import log_kv
from newsbot.notify import send_notification
from newsbot.store.db import Database

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent / "templates"

CATEGORY_ORDER = (
    "Artificial Intelligence",
    "Cybersecurity",
    "Technology",
    "Science & Research",
    "Business & Economy",
    "Politics & Policy",
    "Other",
)

_BUILTIN_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Artificial Intelligence": (
        "ai",
        "artificial intelligence",
        "llm",
        "gpt",
        "claude",
        "gemini",
        "ollama",
        "machine learning",
        "deep learning",
        "neural",
        "agent",
        "multimodal",
        "generative",
    ),
    "Cybersecurity": (
        "cybersecurity",
        "security",
        "ransomware",
        "malware",
        "vulnerability",
        "cve",
        "breach",
        "hack",
        "zero-day",
        "phishing",
        "encryption",
    ),
    "Science & Research": (
        "research",
        "riset",
        "arxiv",
        "paper",
        "study",
        "benchmark",
        "transformer",
        "reinforcement learning",
        "fine-tuning",
        "quantum",
        "physics",
        "biology",
    ),
    "Business & Economy": (
        "business",
        "bisnis",
        "economy",
        "ekonomi",
        "market",
        "earnings",
        "inflation",
        "investment",
        "startup",
        "merger",
        "acquisition",
        "funding",
        "ipo",
        "revenue",
    ),
    "Politics & Policy": (
        "politics",
        "policy",
        "kebijakan",
        "pemerintah",
        "regulation",
        "regulasi",
        "law",
        "senate",
        "election",
        "parliament",
        "menteri",
        "undang-undang",
    ),
    "Technology": (
        "technology",
        "teknologi",
        "python",
        "rust",
        "linux",
        "open source",
        "cloud",
        "database",
        "software",
        "hardware",
        "chip",
        "semiconductor",
        "digital",
    ),
}

_CONFIG_CATEGORY_MAP: dict[str, str] = {
    "tech": "Technology",
    "riset": "Science & Research",
    "bisnis": "Business & Economy",
    "berita_umum": "Politics & Policy",
}


def classify_article(
    *,
    title: str,
    rss_summary: str,
    ai_summary: str,
    config_categories: dict[str, CategoryConfig] | None = None,
) -> str:
    """Classify an article into a newsletter category using keyword matching."""
    haystack = f"{title} {rss_summary} {ai_summary}".lower()

    scores: dict[str, int] = {cat: 0 for cat in CATEGORY_ORDER if cat != "Other"}

    # Prioritize keywords from config.yaml categories
    if config_categories:
        for cfg_name, cfg_cat in config_categories.items():
            target_cat = _CONFIG_CATEGORY_MAP.get(cfg_name.lower())
            if not target_cat:
                continue
            for kw in cfg_cat.keywords:
                if kw.lower() in haystack:
                    scores[target_cat] += 2

    # Built-in keyword matching
    for cat, keywords in _BUILTIN_CATEGORY_KEYWORDS.items():
        for kw in keywords:
            if kw in haystack:
                scores[cat] += 1

    best_cat = max(scores, key=lambda c: scores[c])
    if scores[best_cat] > 0:
        return best_cat
    return "Other"


def _format_published_date(published_at: str | None) -> str:
    if not published_at:
        return "Unknown"
    try:
        dt = datetime.fromisoformat(published_at)
        return dt.strftime("%d %B %Y")
    except ValueError:
        return published_at


def _extract_summary_stats(stats: dict[str, Any]) -> dict[str, int]:
    ingest_stats = stats.get("ingest", {})
    select_stats = stats.get("select", {})
    fetch_stats = stats.get("fetch", {})
    extract_stats = stats.get("extract", {})
    summarize_stats = stats.get("summarize", {})

    feeds_ok = int(ingest_stats.get("feeds_ok", 0))
    feeds_failed = int(ingest_stats.get("feeds_failed", 0))
    return {
        "feeds_processed": feeds_ok + feeds_failed,
        "feeds_ok": feeds_ok,
        "feeds_failed": feeds_failed,
        "discovered": int(ingest_stats.get("ingested", 0)),
        "selected": int(select_stats.get("selected", 0)),
        "fetched": int(fetch_stats.get("scraped", 0)),
        "extracted": int(extract_stats.get("extracted_full", 0))
        + int(extract_stats.get("extracted_rss", 0)),
        "summarized": int(summarize_stats.get("success", 0))
        + int(summarize_stats.get("reused", 0)),
        "summarize_failed": int(summarize_stats.get("failed", 0)),
        "summarize_fallback": int(summarize_stats.get("fallback", 0)),
    }


def _group_articles_by_category(
    articles: list[Any],
    config_categories: dict[str, CategoryConfig] | None = None,
) -> OrderedDict[str, list[dict[str, Any]]]:
    buckets: dict[str, list[dict[str, Any]]] = {cat: [] for cat in CATEGORY_ORDER}
    for row in articles:
        summary_text = (
            row["ai_summary"] or row["rss_summary"] or "Ringkasan tidak tersedia."
        ).strip()
        cat = classify_article(
            title=row["title"],
            rss_summary=row["rss_summary"] or "",
            ai_summary=row["ai_summary"] or "",
            config_categories=config_categories,
        )
        buckets[cat].append(
            {
                "title": row["title"],
                "source_name": row["source_name"],
                "published_display": _format_published_date(row["published_at"]),
                "summary_text": summary_text,
                "url_canonical": row["url_canonical"],
            }
        )
    return OrderedDict((cat, items) for cat, items in buckets.items() if items)


def format_newsletter(
    *,
    run_id: int,
    run_status: str,
    stats: dict[str, Any],
    articles: list[Any],
    run_timestamp: str | None = None,
    config_categories: dict[str, CategoryConfig] | None = None,
) -> tuple[str, str]:
    """Build (subject, plain_text_body) for a pipeline run."""
    subject = f"Newsbot Daily Briefing - Run #{run_id}"
    ts = run_timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")
    s = _extract_summary_stats(stats)
    grouped = _group_articles_by_category(articles, config_categories=config_categories)

    lines = [
        "NEWSBOT DAILY BRIEFING",
        "",
        f"Run ID: {run_id}",
        f"Status: {run_status.upper()}",
        f"Timestamp: {ts}",
        "",
        "PIPELINE STATISTICS",
        "",
        f"RSS feeds processed: {s['feeds_processed']}",
        f"Successful feeds: {s['feeds_ok']}",
        f"Failed feeds: {s['feeds_failed']}",
        f"Articles discovered: {s['discovered']}",
        f"Articles selected: {s['selected']}",
        f"Articles fetched: {s['fetched']}",
        f"Articles extracted: {s['extracted']}",
        f"Articles summarized: {s['summarized']}",
        f"AI summarization failures: {s['summarize_failed']}",
        f"Articles using fallback summaries: {s['summarize_fallback']}",
        "",
        "---",
        "",
    ]

    if not grouped:
        lines.append("No articles were available for this run.")
    else:
        idx = 1
        for category, items in grouped.items():
            lines.extend([f"[{category.upper()}]", ""])
            for item in items:
                lines.extend(
                    [
                        f"{idx}. {item['title']}",
                        "",
                        f"Source: {item['source_name']}",
                        f"Published: {item['published_display']}",
                        "",
                        item["summary_text"],
                        "",
                        "Read original article:",
                        item["url_canonical"],
                        "",
                        "---",
                        "",
                    ]
                )
                idx += 1

    return subject, "\n".join(lines).rstrip() + "\n"


def format_newsletter_html(
    *,
    run_id: int,
    run_status: str,
    stats: dict[str, Any],
    articles: list[Any],
    run_timestamp: str | None = None,
    config_categories: dict[str, CategoryConfig] | None = None,
) -> str:
    """Render Jinja2 HTML newsletter and inline CSS with premailer."""
    subject = f"Newsbot Daily Briefing - Run #{run_id}"
    ts = run_timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")
    s = _extract_summary_stats(stats)
    grouped = _group_articles_by_category(articles, config_categories=config_categories)

    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template("newsletter.html.j2")
    raw_html = template.render(
        subject=subject,
        run_id=run_id,
        run_status=run_status,
        run_timestamp=ts,
        stats=s,
        grouped_articles=grouped,
    )
    return transform(raw_html)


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

    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    subject, body = format_newsletter(
        run_id=run_id,
        run_status=run_status,
        stats=stats,
        articles=articles,
        run_timestamp=ts,
        config_categories=config.categories,
    )
    html_body = format_newsletter_html(
        run_id=run_id,
        run_status=run_status,
        stats=stats,
        articles=articles,
        run_timestamp=ts,
        config_categories=config.categories,
    )

    sent = send_notification(config.notifications, subject, body, html_body=html_body)
    if sent:
        db.record_newsletter_delivery(run_id, "sent")
        log_kv(logger, logging.INFO, "newsletter_email_sent", run_id=run_id)
        return True

    db.record_newsletter_delivery(run_id, "failed", error="send_notification returned False")
    log_kv(logger, logging.WARNING, "newsletter_email_failed", run_id=run_id)
    return False
