"""Plain-text and HTML daily email newsletter generator with categorization."""

from __future__ import annotations

import logging
import re
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape
from premailer import transform

from newsbot.config import AppConfig, CategoryConfig
from newsbot.logging_setup import log_kv
from newsbot.notify import send_notification
from newsbot.store.db import Database

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent / "templates"

CATEGORY_ORDER = (
    "Bali Culture & Research",
    "Global Economy & AI",
    "AI & Machine Learning",
    "Investment & Financial Markets",
    "Emerging Technology",
    "Science & Research",
    "Business & Economy",
    "Technology",
    "General News",
    "Other",
)

_SPECIFIC_CATEGORIES = frozenset(
    {
        "Bali Culture & Research",
        "Global Economy & AI",
        "AI & Machine Learning",
        "Investment & Financial Markets",
        "Emerging Technology",
    }
)

_CONFIG_CATEGORY_MAP: dict[str, str] = {
    "ai_ml": "AI & Machine Learning",
    "global_economy_ai": "Global Economy & AI",
    "investment_markets": "Investment & Financial Markets",
    "emerging_tech": "Emerging Technology",
    "bali_culture_research": "Bali Culture & Research",
    "tech": "Technology",
    "riset": "Science & Research",
    "bisnis": "Business & Economy",
    "berita_umum": "General News",
}

_BUILTIN_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "AI & Machine Learning": (
        "artificial intelligence",
        "large language model",
        "llm",
        "generative ai",
        "ai agent",
        "machine learning",
        "deep learning",
        "computer vision",
        "neural network",
        "gpt",
        "claude",
        "gemini",
        "ollama",
        "multimodal",
        "ai regulation",
    ),
    "Global Economy & AI": (
        "macroeconomic",
        "ekonomi makro",
        "federal reserve",
        "central bank",
        "bank sentral",
        "interest rate",
        "suku bunga",
        "inflation",
        "inflasi",
        "gdp",
        "imf",
        "world bank",
    ),
    "Investment & Financial Markets": (
        "stock",
        "saham",
        "equity",
        "bond",
        "obligasi",
        "etf",
        "crypto",
        "cryptocurrency",
        "bitcoin",
        "commodity",
        "komoditas",
        "venture capital",
        "startup funding",
        "ipo",
        "pasar modal",
        "investasi",
    ),
    "Emerging Technology": (
        "cybersecurity",
        "ransomware",
        "malware",
        "vulnerability",
        "zero-day",
        "cve",
        "semiconductor",
        "chip",
        "quantum computing",
        "cloud computing",
        "robotics",
        "open source",
        "software engineering",
    ),
    "Science & Research": (
        "arxiv",
        "benchmark",
        "transformer",
        "reinforcement learning",
        "fine-tuning",
        "research paper",
        "penelitian",
        "riset",
    ),
    "Business & Economy": (
        "earnings",
        "revenue",
        "merger",
        "acquisition",
        "bisnis",
        "business",
        "perusahaan",
    ),
    "Technology": (
        "python",
        "rust",
        "linux",
        "database",
        "software",
        "hardware",
        "teknologi",
        "technology",
    ),
    "General News": (
        "pemerintah",
        "kebijakan",
        "infrastruktur",
        "energi",
        "berita",
        "politik",
    ),
}

_BALI_CULTURE_TERMS = (
    "tradisi",
    "adat",
    "ritual",
    "aksara",
    "sastra",
    "lontar",
    "manuskrip",
    "warisan",
    "heritage",
    "arsitektur",
    "subak",
    "antropologi",
    "sosiologi",
    "pelestarian",
    "budaya",
    "culture",
    "cultural",
    "tari",
    "seni",
    "penelitian",
    "riset",
    "jurnal",
    "kajian",
    "komodifikasi",
)

_AI_TERMS = ("ai", "artificial intelligence", "llm", "generative ai", "machine learning", "automation")
_ECONOMY_TERMS = (
    "economy",
    "ekonomi",
    "macroeconomic",
    "productivity",
    "produktivitas",
    "labor",
    "tenaga kerja",
    "employment",
    "inflation",
    "inflasi",
    "interest rate",
    "suku bunga",
    "gdp",
    "central bank",
    "federal reserve",
)


def _has_keyword(haystack: str, keyword: str) -> bool:
    """Match keyword using word boundaries to avoid partial-word false positives."""
    kw = keyword.strip().lower()
    if not kw:
        return False
    return re.search(rf"\b{re.escape(kw)}\b", haystack) is not None


def classify_article(
    *,
    title: str,
    rss_summary: str,
    ai_summary: str,
    config_categories: dict[str, CategoryConfig] | None = None,
) -> str:
    """Classify an article into a newsletter category with specificity rules."""
    haystack = f"{title} {rss_summary} {ai_summary}".lower()
    scores: dict[str, int] = {cat: 0 for cat in CATEGORY_ORDER if cat != "Other"}

    # 1. Config-driven keyword matching (skip bali_culture_research here; handled with strict rule below)
    if config_categories:
        for cfg_name, cfg_cat in config_categories.items():
            target_cat = _CONFIG_CATEGORY_MAP.get(cfg_name.lower())
            if not target_cat or target_cat == "Bali Culture & Research":
                continue
            for kw in cfg_cat.keywords:
                if _has_keyword(haystack, kw):
                    scores[target_cat] += 2

    # 2. Built-in keyword matching
    for cat, keywords in _BUILTIN_CATEGORY_KEYWORDS.items():
        for kw in keywords:
            if _has_keyword(haystack, kw):
                scores[cat] += 1

    # 3. Combination rule: Bali Culture & Research requires Bali + cultural/research relevance
    has_bali = _has_keyword(haystack, "bali") or _has_keyword(haystack, "balinese")
    if has_bali:
        culture_hits = sum(1 for term in _BALI_CULTURE_TERMS if _has_keyword(haystack, term))
        if culture_hits > 0:
            scores["Bali Culture & Research"] += 4 + culture_hits

    # 4. Combination rule: Global Economy & AI requires both economy and AI signals
    has_ai = any(_has_keyword(haystack, t) for t in _AI_TERMS)
    has_econ = any(_has_keyword(haystack, t) for t in _ECONOMY_TERMS)
    if has_ai and has_econ:
        scores["Global Economy & AI"] += 5

    # 5. Prioritize specific categories over general categories
    best_cat = max(
        scores,
        key=lambda c: (scores[c] + (1 if c in _SPECIFIC_CATEGORIES and scores[c] > 0 else 0), -CATEGORY_ORDER.index(c)),
    )
    if scores[best_cat] > 0:
        return best_cat
    return "Other"


WITA_TZ = ZoneInfo("Asia/Makassar")


def _format_wita_timestamp(ts_str: str | None = None) -> str:
    """Format an ISO timestamp (or current time) in Asia/Makassar (WITA)."""
    if not ts_str:
        return datetime.now(WITA_TZ).isoformat(timespec="seconds")
    try:
        dt = datetime.fromisoformat(ts_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(WITA_TZ).isoformat(timespec="seconds")
    except ValueError:
        return ts_str


def _format_published_date(published_at: str | None) -> str:
    if not published_at:
        return "Unknown"
    try:
        dt = datetime.fromisoformat(published_at)
        if dt.tzinfo is not None:
            dt = dt.astimezone(WITA_TZ)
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
    ts = _format_wita_timestamp(run_timestamp)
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
    ts = _format_wita_timestamp(run_timestamp)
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

    ts = _format_wita_timestamp()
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
