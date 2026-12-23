"""``searxng`` mode: any gaik model searches SearXNG and reads pages in a loop.

The loop uses structured output (``chat_parsed``) instead of native tool calling,
so it runs on every gaik provider. Each turn the model picks one action: search,
read or finish. Code carries out the action within the budget: it searches only
through SearXNG, reads only URLs that came from the results or the request and
lie inside the request's domains, and stops at the search, page and time limits.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from gaik.software_components.source_material import SourceMaterial, source_material_messages

from .models import Claim, Discovery, FetchedPage, ResearchRequest, host_in_domains
from .prompts import LOOP_SYSTEM, NOTES_SYSTEM, NextStep, PageNotes, request_text
from .searxng import SearchHit, SearXNGClient, SearXNGError

EventCallback = Callable[[str, str], None]

MAX_SITE_FILTERS = 3
MAX_HITS_SHOWN = 30
SITES_PER_QUERY = 4


def _site_queries(query: str, domains: list[str]) -> list[str]:
    """Queries that keep the search engines on the allowed sites.

    Up to three domains get one ``site:`` query each. More domains are grouped, four to a
    query, as ``(site:a OR site:b ...)``: a plain query mostly returns other sites, which
    the domain filter then drops. Not every SearXNG engine honours ``site:``; results are
    filtered by domain anyway.
    """
    if not domains or "site:" in query:
        return [query]
    if len(domains) <= MAX_SITE_FILTERS:
        return [f"{query} site:{d}" for d in domains]
    groups = [domains[i : i + SITES_PER_QUERY] for i in range(0, len(domains), SITES_PER_QUERY)]
    return [f"{query} (" + " OR ".join(f"site:{d}" for d in group) + ")" for group in groups]


class SearXNGResearchLoop:
    def __init__(
        self,
        llm,
        searxng: SearXNGClient,
        fetch: Callable[[str], FetchedPage],
        *,
        chat_options: dict | None = None,
        max_chars_per_page: int = 12000,
        deadline: float,
        on_event: EventCallback | None = None,
    ):
        self.llm = llm
        self.searxng = searxng
        self.fetch = fetch
        self.chat_options = chat_options or {}
        self.max_chars_per_page = max_chars_per_page
        self.deadline = deadline
        self.on_event = on_event or (lambda kind, detail: None)

    def run(self, request: ResearchRequest) -> Discovery:
        found = Discovery()
        hits: dict[str, SearchHit] = {}
        read: set[str] = set()
        searches = 0
        notes: list[str] = []

        def allowed(url: str) -> bool:
            return request.allow_any_domain or host_in_domains(url, request.domains)

        def read_page(url: str) -> None:
            read.add(url)
            self.on_event("read", url)
            try:
                page = self.fetch(url)
            except Exception as exc:  # noqa: BLE001 - recorded, the loop goes on
                found.warnings.append(f"could not read {url}: {exc}")
                notes.append(f"- {url}: could not be read")
                return
            found.pages[url] = page
            found.consulted.append(page.final_url)
            facts = self._notes(request, page)
            for fact in facts.facts:
                found.claims.append(Claim(statement=fact.statement, url=url, quote=fact.quote))
            notes.append(f"- {url}: {len(facts.facts)} fact(s)")
            notes.extend(f"    * {f.statement}" for f in facts.facts[:8])

        for url in request.urls[: request.max_sources]:
            if time.monotonic() > self.deadline:
                break
            read_page(url)

        max_steps = request.max_searches + request.max_sources + 3
        for _ in range(max_steps):
            if time.monotonic() > self.deadline:
                found.warnings.append("stopped at the time limit")
                break
            budget = (
                f"Searches left: {request.max_searches - searches}. "
                f"Pages left to read: {request.max_sources - len(read)}."
            )
            step = self._next_step(request, hits, read, notes, budget)
            if step.action == "finish":
                break
            if step.action == "search":
                if searches >= request.max_searches or not (step.query or "").strip():
                    notes.append("- (no searches left)" if searches else "- (empty query)")
                    if searches >= request.max_searches and len(read) >= request.max_sources:
                        break
                    continue
                query = step.query.strip()
                found.queries.append(query)
                self.on_event("search", query)
                new = 0
                for q in _site_queries(query, request.domains):
                    if searches >= request.max_searches or time.monotonic() > self.deadline:
                        break
                    searches += 1
                    found.usage["web_search_calls"] = searches
                    try:
                        page = self.searxng.search(
                            q, language=request.search_language, time_range=request.time_range
                        )
                    except SearXNGError as exc:
                        found.warnings.append(str(exc))
                        continue
                    if page.unresponsive_engines:
                        found.warnings.append(
                            "SearXNG engines that did not answer: "
                            + ", ".join(sorted(set(page.unresponsive_engines)))
                        )
                    for hit in page.hits:
                        if allowed(hit.url) and hit.url not in hits:
                            hits[hit.url] = hit
                            new += 1
                notes.append(f"- searched {query!r}: {new} new result(s) on the allowed sites")
                continue
            # read
            urls = [u.strip() for u in step.urls if u.strip()][:3]
            accepted = 0
            for url in urls:
                if len(read) >= request.max_sources:
                    break
                if url in read:
                    continue
                if url not in hits and url not in request.urls:
                    notes.append(f"- refused {url}: not in the search results")
                    continue
                if not allowed(url):
                    notes.append(f"- refused {url}: outside the allowed sites")
                    continue
                accepted += 1
                read_page(url)
            if not accepted and len(read) >= request.max_sources:
                break
            if searches >= request.max_searches and len(read) >= request.max_sources:
                break
        found.warnings = list(dict.fromkeys(found.warnings))
        return found

    # ------------------------------------------------------------------ model calls

    def _next_step(self, request, hits, read, notes, budget) -> NextStep:
        listing = []
        for i, hit in enumerate(list(hits.values())[:MAX_HITS_SHOWN], 1):
            done = " (already read)" if hit.url in read else ""
            listing.append(f"{i}. {hit.title}\n   {hit.url}{done}\n   {hit.snippet[:300]}")
        material = SourceMaterial()
        user = (
            f"{request_text(request)}\n\n{budget}\n\n"
            "Progress so far:\n" + ("\n".join(notes) if notes else "(nothing yet)") + "\n\n"
            "Search results (data):\n"
            + material.wrap("\n".join(listing) if listing else "(no results yet)", label="results")
        )
        return self.llm.chat_parsed(
            source_material_messages(LOOP_SYSTEM, user), NextStep, **self.chat_options
        )

    def _notes(self, request: ResearchRequest, page: FetchedPage) -> PageNotes:
        material = SourceMaterial()
        text = page.text[: self.max_chars_per_page]
        user = f"{request_text(request)}\n\nThe page {page.final_url}:\n\n" + material.wrap(
            text, label=page.final_url
        )
        return self.llm.chat_parsed(
            source_material_messages(NOTES_SYSTEM, user), PageNotes, **self.chat_options
        )
