"""A small client for SearXNG's JSON search API.

SearXNG must allow the JSON format in its ``settings.yml``::

    search:
      formats: [html, json]

otherwise it answers ``403 Forbidden``. The client never takes its URL from a
research request: the operator sets it (``searxng_url`` or ``SEARXNG_URL``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import httpx

DEFAULT_TIMEOUT_SECONDS = 20.0


class SearXNGError(RuntimeError):
    """SearXNG could not be reached or refused the request."""


@dataclass
class SearchHit:
    """One search result."""

    url: str
    title: str
    snippet: str
    engines: list[str] = field(default_factory=list)
    published: str | None = None


@dataclass
class SearchPage:
    """The results of one query."""

    query: str
    hits: list[SearchHit]
    unresponsive_engines: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)


class SearXNGClient:
    """Searches a SearXNG instance.

    Args:
        base_url: The instance, e.g. ``http://localhost:8888``. Defaults to the
            ``SEARXNG_URL`` environment variable.
        timeout_seconds: Timeout of one request.
        engines: Optional engine list passed to SearXNG (comma separated there).
        categories: SearXNG categories, ``general`` by default.
        transport: An httpx transport, for tests.
    """

    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        engines: list[str] | None = None,
        categories: str = "general",
        transport: httpx.BaseTransport | None = None,
    ):
        base_url = (base_url or os.getenv("SEARXNG_URL") or "").strip().rstrip("/")
        if not base_url:
            raise ValueError("SearXNG needs a URL: pass searxng_url or set SEARXNG_URL")
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("the SearXNG URL must start with http:// or https://")
        self.base_url = base_url
        self.engines = engines
        self.categories = categories
        # A local SearXNG is often reached directly, not through the proxy.
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            transport=transport,
            headers={"Accept": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> SearXNGClient:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def search(
        self,
        query: str,
        *,
        language: str | None = None,
        time_range: str | None = None,
        page: int = 1,
        safesearch: int = 1,
    ) -> SearchPage:
        """Run one query and return its results in SearXNG's ranking order."""
        params: dict[str, str | int] = {
            "q": query,
            "format": "json",
            "categories": self.categories,
            "pageno": page,
            "safesearch": safesearch,
        }
        if language:
            params["language"] = language
        if time_range:
            params["time_range"] = time_range
        if self.engines:
            params["engines"] = ",".join(self.engines)
        try:
            response = self._client.get(f"{self.base_url}/search", params=params)
        except httpx.HTTPError as exc:
            raise SearXNGError(f"SearXNG at {self.base_url} could not be reached: {exc}") from exc
        if response.status_code == 403:
            raise SearXNGError(
                "SearXNG refused the JSON format (403): add 'json' to search.formats "
                "in its settings.yml"
            )
        if response.status_code == 429:
            raise SearXNGError("SearXNG's limiter refused the request (429)")
        if response.status_code >= 400:
            raise SearXNGError(f"SearXNG answered HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise SearXNGError("SearXNG did not answer with JSON") from exc
        hits = []
        seen: set[str] = set()
        for item in data.get("results") or []:
            url = (item.get("url") or "").strip()
            if not url.startswith(("http://", "https://")) or url in seen:
                continue
            seen.add(url)
            engines = item.get("engines") or ([item["engine"]] if item.get("engine") else [])
            hits.append(
                SearchHit(
                    url=url,
                    title=(item.get("title") or "").strip(),
                    snippet=(item.get("content") or "").strip(),
                    engines=list(engines),
                    published=item.get("publishedDate"),
                )
            )
        unresponsive = [
            str(entry[0]) if isinstance(entry, list | tuple) and entry else str(entry)
            for entry in data.get("unresponsive_engines") or []
        ]
        return SearchPage(
            query=query,
            hits=hits,
            unresponsive_engines=unresponsive,
            suggestions=[str(s) for s in data.get("suggestions") or []],
        )
