"""Web discovery for Bali cultural URLs via search, RSS, sitemap, and links."""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import feedparser
import httpx

from newsbot.logging_setup import log_kv
from newsbot.pipeline.normalize import canonicalize_url

logger = logging.getLogger(__name__)

DEFAULT_CULTURAL_QUERIES: tuple[str, ...] = (
    "tradisi adat budaya bali",
    "banten upakara bali",
    "gamelan seni tari bali",
    "lontar aksara sastra bali",
    "subak arsitektur tradisional bali",
)

_DDG_HTML_URL = "https://html.duckduckgo.com/html/"
_HREF_RE = re.compile(r'href=["\'](https?://[^"\']+|/l/\?[^"\']+)["\']', re.IGNORECASE)


@dataclass(frozen=True)
class DiscoveredURL:
    url: str
    method: str  # search | rss | sitemap | link
    source_hint: str


def _extract_ddg_target(href: str) -> str | None:
    if href.startswith("/l/?"):
        qs = parse_qs(urlparse(href).query)
        uddg = qs.get("uddg")
        if uddg:
            return unquote(uddg[0])
        return None
    if href.startswith("http"):
        return href
    return None


def discover_from_search(
    *,
    queries: list[str] | tuple[str, ...] = DEFAULT_CULTURAL_QUERIES,
    limit_per_query: int = 10,
    user_agent: str = "newsbot/1.0",
    client: httpx.Client | None = None,
) -> list[DiscoveredURL]:
    """Discover URLs using DuckDuckGo HTML search."""
    owns_client = client is None
    if owns_client:
        client = httpx.Client(headers={"User-Agent": user_agent}, timeout=15.0, follow_redirects=True)

    results: list[DiscoveredURL] = []
    seen: set[str] = set()
    try:
        for query in queries:
            try:
                resp = client.get(_DDG_HTML_URL, params={"q": query})
                resp.raise_for_status()
                count = 0
                for match in _HREF_RE.finditer(resp.text):
                    target = _extract_ddg_target(match.group(1))
                    if not target or "duckduckgo.com" in target:
                        continue
                    canon = canonicalize_url(target)
                    if not canon or canon in seen:
                        continue
                    seen.add(canon)
                    results.append(DiscoveredURL(url=canon, method="search", source_hint=query))
                    count += 1
                    if count >= limit_per_query:
                        break
            except Exception as exc:
                log_kv(logger, logging.WARNING, "cultural_search_failed", query=query, error=str(exc))
    finally:
        if owns_client:
            client.close()
    return results


def discover_from_rss(
    *,
    feed_urls: list[str],
    user_agent: str = "newsbot/1.0",
    client: httpx.Client | None = None,
) -> list[DiscoveredURL]:
    """Discover URLs from RSS/Atom feeds."""
    owns_client = client is None
    if owns_client:
        client = httpx.Client(headers={"User-Agent": user_agent}, timeout=15.0, follow_redirects=True)

    results: list[DiscoveredURL] = []
    seen: set[str] = set()
    try:
        for feed_url in feed_urls:
            try:
                resp = client.get(feed_url)
                resp.raise_for_status()
                parsed = feedparser.parse(resp.text)
                for entry in parsed.entries:
                    link = (entry.get("link") or "").strip()
                    if not link:
                        continue
                    canon = canonicalize_url(link)
                    if canon and canon not in seen:
                        seen.add(canon)
                        results.append(DiscoveredURL(url=canon, method="rss", source_hint=feed_url))
            except Exception as exc:
                log_kv(logger, logging.WARNING, "cultural_rss_discovery_failed", url=feed_url, error=str(exc))
    finally:
        if owns_client:
            client.close()
    return results


def discover_from_sitemap(
    *,
    sitemap_url: str,
    limit: int = 30,
    user_agent: str = "newsbot/1.0",
    client: httpx.Client | None = None,
) -> list[DiscoveredURL]:
    """Discover URLs from an XML sitemap."""
    owns_client = client is None
    if owns_client:
        client = httpx.Client(headers={"User-Agent": user_agent}, timeout=15.0, follow_redirects=True)

    results: list[DiscoveredURL] = []
    try:
        resp = client.get(sitemap_url)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        for loc in root.iter():
            if loc.tag.endswith("loc") and loc.text:
                canon = canonicalize_url(loc.text.strip())
                if canon:
                    results.append(DiscoveredURL(url=canon, method="sitemap", source_hint=sitemap_url))
                if len(results) >= limit:
                    break
    except Exception as exc:
        log_kv(logger, logging.WARNING, "cultural_sitemap_failed", url=sitemap_url, error=str(exc))
    finally:
        if owns_client:
            client.close()
    return results


def discover_links_from_page(
    *,
    page_url: str,
    same_domain_only: bool = True,
    limit: int = 20,
    user_agent: str = "newsbot/1.0",
    client: httpx.Client | None = None,
) -> list[DiscoveredURL]:
    """Discover outbound or same-domain links from an HTML page."""
    owns_client = client is None
    if owns_client:
        client = httpx.Client(headers={"User-Agent": user_agent}, timeout=15.0, follow_redirects=True)

    results: list[DiscoveredURL] = []
    seen: set[str] = set()
    base_domain = urlparse(page_url).netloc.lower()
    try:
        resp = client.get(page_url)
        resp.raise_for_status()
        for match in re.finditer(r'href=["\']([^"\'#]+)["\']', resp.text, re.IGNORECASE):
            abs_url = urljoin(page_url, match.group(1).strip())
            parsed = urlparse(abs_url)
            if parsed.scheme not in ("http", "https"):
                continue
            if same_domain_only and parsed.netloc.lower() != base_domain:
                continue
            canon = canonicalize_url(abs_url)
            if canon and canon not in seen:
                seen.add(canon)
                results.append(DiscoveredURL(url=canon, method="link", source_hint=page_url))
            if len(results) >= limit:
                break
    except Exception as exc:
        log_kv(logger, logging.WARNING, "cultural_link_discovery_failed", url=page_url, error=str(exc))
    finally:
        if owns_client:
            client.close()
    return results
