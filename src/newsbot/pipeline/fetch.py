"""Robots-aware HTTP fetcher with per-domain rate limiting and retries (FR-4)."""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from newsbot.config import AppConfig
from newsbot.logging_setup import log_kv
from newsbot.store.db import Database

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class RobotsCache:
    """Caches robots.txt parsers per scheme+netloc."""

    def __init__(self, client: httpx.Client, user_agent: str) -> None:
        self._client = client
        self._user_agent = user_agent
        self._parsers: dict[str, RobotFileParser | None] = {}

    def is_allowed(self, url: str) -> bool:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._parsers:
            rp = RobotFileParser()
            robots_url = f"{origin}/robots.txt"
            try:
                resp = self._client.get(robots_url, timeout=10.0)
                if resp.status_code == 200:
                    rp.parse(resp.text.splitlines())
                    self._parsers[origin] = rp
                else:
                    # If robots.txt is missing/4xx/5xx, allow by convention
                    self._parsers[origin] = None
            except Exception:
                self._parsers[origin] = None

        cached = self._parsers[origin]
        if cached is None:
            return True
        return cached.can_fetch(self._user_agent, url)


def _respect_rate_limit(
    last_request_at: dict[str, float],
    domain: str,
    delay_seconds: float,
) -> None:
    now = time.monotonic()
    prev = last_request_at.get(domain)
    if prev is not None:
        elapsed = now - prev
        if elapsed < delay_seconds:
            time.sleep(delay_seconds - elapsed)
    last_request_at[domain] = time.monotonic()


def fetch_articles(
    *,
    db: Database,
    config: AppConfig,
    run_id: int,
    articles: list[Any] | None = None,
    client: httpx.Client | None = None,
    sleep_fn: Any = time.sleep,
) -> dict[str, int]:
    """Fetch HTML for selected (or provided) articles."""
    stats = {"scraped": 0, "skipped_robots": 0, "failed": 0}
    target_articles = articles if articles is not None else db.get_articles_by_status("selected")
    if not target_articles:
        return stats

    owns_client = client is None
    if owns_client:
        client = httpx.Client(
            headers={"User-Agent": config.global_cfg.user_agent},
            timeout=config.global_cfg.timeout_seconds,
            follow_redirects=True,
        )

    robots = RobotsCache(client, config.global_cfg.user_agent)
    last_request_at: dict[str, float] = {}
    max_retries = config.global_cfg.max_retries

    try:
        for row in target_articles:
            url = row["url_canonical"]
            domain = urlparse(url).netloc
            delay = float(row["source_delay_seconds"] or config.global_cfg.default_delay_seconds)

            if not robots.is_allowed(url):
                db.update_article_status(
                    row["id"],
                    status="skipped",
                    run_id=run_id,
                    skip_reason="robots",
                )
                stats["skipped_robots"] += 1
                log_kv(logger, logging.INFO, "fetch_skipped_robots", article_id=row["id"], url=url)
                continue

            html_text: str | None = None
            last_error: str | None = None

            for attempt in range(1, max_retries + 1):
                _respect_rate_limit(last_request_at, domain, delay)
                start_ms = time.monotonic()
                status_code: int | None = None
                try:
                    resp = client.get(url)
                    status_code = resp.status_code
                    duration_ms = int((time.monotonic() - start_ms) * 1000)

                    if status_code == 200:
                        db.log_fetch_attempt(
                            article_id=row["id"],
                            attempt=attempt,
                            status_code=status_code,
                            duration_ms=duration_ms,
                        )
                        html_text = resp.text
                        break

                    last_error = f"HTTP {status_code}"
                    db.log_fetch_attempt(
                        article_id=row["id"],
                        attempt=attempt,
                        status_code=status_code,
                        duration_ms=duration_ms,
                        error=last_error,
                    )
                    if status_code not in RETRYABLE_STATUS_CODES:
                        break
                except httpx.TimeoutException as exc:
                    duration_ms = int((time.monotonic() - start_ms) * 1000)
                    last_error = f"Timeout: {exc}"
                    db.log_fetch_attempt(
                        article_id=row["id"],
                        attempt=attempt,
                        status_code=None,
                        duration_ms=duration_ms,
                        error=last_error,
                    )
                except Exception as exc:
                    duration_ms = int((time.monotonic() - start_ms) * 1000)
                    last_error = str(exc)
                    db.log_fetch_attempt(
                        article_id=row["id"],
                        attempt=attempt,
                        status_code=None,
                        duration_ms=duration_ms,
                        error=last_error,
                    )
                    break

                if attempt < max_retries:
                    sleep_fn(2 ** (attempt - 1))

            if html_text is not None:
                db.update_article_status(
                    row["id"],
                    status="scraped",
                    run_id=run_id,
                    html_raw=html_text,
                )
                stats["scraped"] += 1
            else:
                db.update_article_status(
                    row["id"],
                    status="failed",
                    run_id=run_id,
                    last_error=last_error or "fetch_failed",
                    increment_retry=True,
                )
                stats["failed"] += 1
                log_kv(
                    logger,
                    logging.WARNING,
                    "fetch_failed",
                    article_id=row["id"],
                    url=url,
                    error=last_error,
                )
    finally:
        if owns_client:
            client.close()

    log_kv(
        logger,
        logging.INFO,
        "fetch_complete",
        scraped=stats["scraped"],
        skipped_robots=stats["skipped_robots"],
        failed=stats["failed"],
    )
    return stats
