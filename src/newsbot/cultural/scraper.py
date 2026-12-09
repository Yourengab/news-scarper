"""Public web page scraper for Bali cultural content using httpx and trafilatura."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
import trafilatura

from newsbot.logging_setup import log_kv
from newsbot.pipeline.fetch import RETRYABLE_STATUS_CODES, RobotsCache, _respect_rate_limit
from newsbot.pipeline.normalize import canonicalize_url

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScrapedPage:
    url: str
    domain: str
    title: str
    published_at: str | None
    content: str


class CulturalScraper:
    """Fetches public web pages respecting robots.txt, rate limits, and retries."""

    def __init__(
        self,
        *,
        user_agent: str = "newsbot/1.0",
        timeout_seconds: float = 20.0,
        delay_seconds: float = 3.0,
        max_retries: int = 3,
        min_content_chars: int = 200,
        client: httpx.Client | None = None,
        sleep_fn: Any = time.sleep,
    ) -> None:
        self.user_agent = user_agent
        self.delay_seconds = delay_seconds
        self.max_retries = max_retries
        self.min_content_chars = min_content_chars
        self._sleep = sleep_fn
        self._owns_client = client is None
        self._client = client or httpx.Client(
            headers={"User-Agent": user_agent},
            timeout=timeout_seconds,
            follow_redirects=True,
        )
        self._robots = RobotsCache(self._client, user_agent)
        self._last_request_at: dict[str, float] = {}
        self._seen_urls: set[str] = set()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> CulturalScraper:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def scrape(self, url: str) -> ScrapedPage | None:
        """Fetch and extract main text from a public URL. Returns None on skip/failure."""
        canon = canonicalize_url(url)
        if not canon or canon in self._seen_urls:
            return None
        self._seen_urls.add(canon)

        if not self._robots.is_allowed(canon):
            log_kv(logger, logging.INFO, "cultural_scrape_robots_disallowed", url=canon)
            return None

        domain = urlparse(canon).netloc.lower()
        html_text: str | None = None

        for attempt in range(1, self.max_retries + 1):
            _respect_rate_limit(self._last_request_at, domain, self.delay_seconds)
            try:
                resp = self._client.get(canon)
                if resp.status_code == 200:
                    html_text = resp.text
                    break
                if resp.status_code not in RETRYABLE_STATUS_CODES:
                    log_kv(
                        logger,
                        logging.WARNING,
                        "cultural_scrape_http_error",
                        url=canon,
                        status_code=resp.status_code,
                    )
                    return None
            except httpx.TimeoutException as exc:
                log_kv(
                    logger,
                    logging.WARNING,
                    "cultural_scrape_timeout",
                    url=canon,
                    attempt=attempt,
                    error=str(exc),
                )
            except Exception as exc:
                log_kv(
                    logger,
                    logging.WARNING,
                    "cultural_scrape_error",
                    url=canon,
                    error=str(exc),
                )
                return None

            if attempt < self.max_retries:
                self._sleep(2 ** (attempt - 1))

        if not html_text:
            return None

        extracted = trafilatura.extract(html_text)
        if not extracted or len(extracted.strip()) < self.min_content_chars:
            return None

        meta = trafilatura.extract_metadata(html_text)
        title = (meta.title if meta and meta.title else "").strip() or canon
        published_at = meta.date if meta and meta.date else None

        return ScrapedPage(
            url=canon,
            domain=domain,
            title=title,
            published_at=published_at,
            content=extracted.strip(),
        )
