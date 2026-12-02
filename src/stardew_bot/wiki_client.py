"""Tier 2 fallback client for the Stardew Valley Wiki MediaWiki API."""

from __future__ import annotations

import logging
import re
from typing import Any

import requests

from stardew_bot.database import StardewItem, generate_wiki_url, normalize_key

logger = logging.getLogger(__name__)

WIKI_API_URL = "https://stardewvalleywiki.com/mediawiki/api.php"
_WHITESPACE_RE = re.compile(r"\s+")


def _clean_extract(raw_text: str, max_chars: int = 280) -> str:
    """Return a clean, concise first 1-2 sentences from a MediaWiki plain-text extract."""
    text = _WHITESPACE_RE.sub(" ", raw_text).strip()
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    clipped = text[:max_chars].rsplit(" ", 1)[0].rstrip(" ,;:")
    return f"{clipped}..."


class StardewWikiClient:
    """Polite MediaWiki API client with redirect resolution and SQLite caching."""

    def __init__(
        self,
        *,
        user_agent: str = "StardewValleyBot/2.0 (by u/Stardew-Valley-Bot)",
        timeout_seconds: float = 5.0,
        session: Any | None = None,
    ) -> None:
        self.user_agent = user_agent
        self.timeout_seconds = timeout_seconds
        self._session = session or requests.Session()

    def fetch_item(self, query: str) -> StardewItem | None:
        """Query Stardew Valley Wiki for an item summary (returns None if not found or disambiguation)."""
        cleaned = " ".join(query.strip().split())
        if not cleaned:
            return None

        params = {
            "action": "query",
            "format": "json",
            "formatversion": "2",
            "redirects": "1",
            "prop": "extracts|pageprops|info",
            "exintro": "1",
            "explaintext": "1",
            "exsentences": "2",
            "inprop": "url",
            "titles": cleaned,
        }

        try:
            response = self._session.get(
                WIKI_API_URL,
                params=params,
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            logger.warning("Stardew Wiki API request failed for %r: %s", cleaned, exc)
            return None

        pages = payload.get("query", {}).get("pages", [])
        if not pages:
            return None

        page = pages[0]
        if page.get("missing") or page.get("invalid"):
            return None

        # Skip disambiguation or non-main-namespace pages (e.g., Modding:, Talk:, File:)
        if page.get("ns", 0) != 0:
            return None
        pageprops = page.get("pageprops", {}) or {}
        if "disambiguation" in pageprops:
            return None

        title = str(page.get("title", cleaned)).strip()
        extract = _clean_extract(str(page.get("extract", "")))
        if not extract:
            return None

        fullurl = str(page.get("fullurl") or generate_wiki_url(title))
        return StardewItem(
            name=title,
            category="Wiki Lookup",
            season="",
            description=extract,
            trivia="",
            quick_facts="",
            aliases=(),
            source="wiki",
            custom_wiki_url=fullurl,
        )


def lookup_with_cache(
    query: str,
    *,
    wiki_client: StardewWikiClient,
    store: Any,
    ttl_seconds: int = 86400,
    now: float | None = None,
) -> StardewItem | None:
    """Resolve an item via SQLite wiki_cache first, falling back to live Wiki API."""
    norm_key = normalize_key(query)
    if not norm_key:
        return None

    found_in_cache, cached_item = store.get_wiki_cache(norm_key, ttl_seconds=ttl_seconds, now=now)
    if found_in_cache:
        return cached_item

    item = wiki_client.fetch_item(query)
    store.set_wiki_cache(norm_key, item, now=now)
    return item
