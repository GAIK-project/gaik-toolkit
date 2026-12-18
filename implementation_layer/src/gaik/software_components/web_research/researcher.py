"""WebResearcher: three ways to find pages, one way to check them."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urldefrag

from gaik.software_components.llm import create_llm_client, get_llm_config
from gaik.software_components.llm.base import usage_since
from gaik.software_components.source_material import SourceMaterial, source_material_messages
from gaik.software_components.web_scraper import ScrapeError, WebScraper

from .agent_loop import SearXNGResearchLoop
from .documents import fetch_pdf
from .models import (
    Discovery,
    Evidence,
    FetchedPage,
    Finding,
    Mode,
    ResearchRequest,
    Source,
    WebResearchResult,
    host_in_domains,
)
from .prompts import (
    GROUNDING_SYSTEM,
    PARSE_SYSTEM,
    WRITE_SYSTEM,
    Grounding,
    ParsedPrompt,
    WrittenDocument,
    request_text,
)
from .searxng import SearXNGClient
from .verify import IndexedPage, find_quote

logger = logging.getLogger(__name__)

EventCallback = Callable[[str, str], None]

_OPENAI_PROVIDERS = {"openai", "azure"}
_CLAUDE_PROVIDERS = {"anthropic", "anthropic_foundry"}


class WebResearchError(RuntimeError):
    """The research could not run; ``reason`` is a short machine-readable code."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


class WebResearcher:
    """Researches a question on the web and returns a document whose quotes were checked.

    Args:
        config: An LLM config from ``get_llm_config()``; defaults to the environment's.
        mode: ``"searxng"`` (any gaik model drives a search loop over SearXNG),
            ``"openai"`` (OpenAI's native web search; provider openai or azure) or
            ``"claude"`` (Claude's native web search; provider anthropic or
            anthropic_foundry).
        model: Model or deployment name; overrides the config's.
        searxng_url: The SearXNG instance for ``searxng`` mode; defaults to
            ``SEARXNG_URL``.
        support_config: Config of the model that checks claims and writes the
            document; defaults to ``config``.
        chat_options: Extra keyword arguments for every ``chat_parsed`` call.
        native_options: Extra keyword arguments for the native search call
            (Responses or Messages API).
        scraper_options: Keyword arguments for :class:`WebScraper`.
        use_web_fetch: In ``claude`` mode, also give Claude the ``web_fetch`` tool.
            Its page text is used only for a page gaik's scraper cannot read.
        max_chars_per_page: Page text shown to a model, per page.
        max_quote_chars: Longest quote kept in the document.
        timeout_seconds: Time budget of the ``searxng`` loop.
        grounding: Give a claim whose quote was not found one more chance: the
            support model is asked for a verbatim passage of the page, which is
            checked in code the same way.
    """

    def __init__(
        self,
        config: dict | None = None,
        *,
        mode: Mode = "searxng",
        model: str | None = None,
        searxng_url: str | None = None,
        support_config: dict | None = None,
        chat_options: dict | None = None,
        native_options: dict | None = None,
        scraper_options: dict | None = None,
        use_web_fetch: bool = True,
        max_chars_per_page: int = 12000,
        max_quote_chars: int = 300,
        timeout_seconds: float = 300.0,
        grounding: bool = True,
        llm=None,
        support_llm=None,
        native_client=None,
        searxng_client: SearXNGClient | None = None,
    ):
        if mode not in ("searxng", "openai", "claude"):
            raise ValueError("mode must be 'searxng', 'openai' or 'claude'")
        self.config = dict(config) if config is not None else get_llm_config()
        if model:
            self.config["model"] = model
        self.mode: Mode = mode
        self.provider = self.config.get("provider", "openai")
        self.model = self.config.get("model", "")
        if mode == "openai" and self.provider not in _OPENAI_PROVIDERS:
            raise ValueError(f"openai mode needs provider openai or azure, not {self.provider!r}")
        if mode == "claude" and self.provider not in _CLAUDE_PROVIDERS:
            raise ValueError(
                f"claude mode needs provider anthropic or anthropic_foundry, not {self.provider!r}"
            )
        self.chat_options = chat_options or {}
        self.native_options = native_options or {}
        self.scraper_options = scraper_options or {}
        self.use_web_fetch = use_web_fetch
        self.max_chars_per_page = max_chars_per_page
        self.max_quote_chars = max_quote_chars
        self.timeout_seconds = timeout_seconds
        self.grounding = grounding
        self._llm = llm
        self._support_llm = support_llm
        self._support_config = support_config
        self._native_client = native_client
        self._searxng = searxng_client
        self._searxng_url = searxng_url
        self._owns_searxng = mode == "searxng" and searxng_client is None
        if self._owns_searxng:
            self._searxng = SearXNGClient(searxng_url)

    def close(self) -> None:
        """Close the SearXNG HTTP client if this researcher created it."""
        if self._owns_searxng and self._searxng is not None:
            self._searxng.close()

    def __enter__(self) -> WebResearcher:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # ------------------------------------------------------------------ clients

    @property
    def llm(self):
        if self._llm is None:
            self._llm = create_llm_client(self.config)
        return self._llm

    @property
    def support_llm(self):
        if self._support_llm is None:
            self._support_llm = (
                create_llm_client(self._support_config) if self._support_config else self.llm
            )
        return self._support_llm

    def _native(self):
        if self._native_client is not None:
            return self._native_client
        if self.mode == "openai":
            from gaik.software_components.config import create_openai_client

            self._native_client = create_openai_client(self.config)
        else:
            try:
                from gaik.software_components.llm.anthropic_provider import AnthropicProvider
            except ImportError as exc:
                raise ImportError(
                    "claude mode needs the 'llm-anthropic' extra: pip install 'gaik[llm-anthropic]'"
                ) from exc
            self._native_client = AnthropicProvider._build_client(self.config)
        return self._native_client

    # ------------------------------------------------------------------ public API

    def parse_prompt(self, prompt: str, **overrides: Any) -> ResearchRequest:
        """Turn a free-text prompt into a :class:`ResearchRequest` (one model call).

        Keyword overrides (``domains``, ``max_searches`` ...) win over what the model read.
        """
        parsed = self.support_llm.chat_parsed(
            [{"role": "system", "content": PARSE_SYSTEM}, {"role": "user", "content": prompt}],
            ParsedPrompt,
            **self.chat_options,
        )
        data = parsed.model_dump(exclude_none=True)
        data.update(overrides)
        return ResearchRequest(**data)

    def run(
        self,
        request: ResearchRequest | str,
        *,
        on_event: EventCallback | None = None,
    ) -> WebResearchResult:
        """Run the research and return the checked document.

        Args:
            request: A :class:`ResearchRequest`, or a prompt that :meth:`parse_prompt`
                turns into one.
            on_event: Called with ``(kind, detail)`` as the run goes: ``search``,
                ``read``, ``fetch``, ``verify``, ``write``.
        """
        emit = on_event or (lambda kind, detail: None)
        if isinstance(request, str):
            request = self.parse_prompt(request)
        started = time.monotonic()
        before = self._usage_snapshot()
        scraper = self._scraper(request)
        pages: dict[str, FetchedPage | str] = {}

        def fetch(url: str) -> FetchedPage:
            emit("fetch", url)
            return self._fetch(scraper, url)

        try:
            if self.mode == "searxng":
                loop = SearXNGResearchLoop(
                    self.llm,
                    self._searxng,
                    fetch,
                    chat_options=self.chat_options,
                    max_chars_per_page=self.max_chars_per_page,
                    deadline=started + self.timeout_seconds,
                    on_event=emit,
                )
                found = loop.run(request)
            elif self.mode == "openai":
                from .openai_search import run_openai_search

                emit("search", "OpenAI web_search")
                found = run_openai_search(
                    self._native(), self.model, request, native_options=self.native_options
                )
            else:
                from .claude_search import run_claude_search

                emit("search", "Claude web_search")
                found = run_claude_search(
                    self._native(),
                    self.model,
                    self.provider,
                    request,
                    max_tokens=int(self.config.get("max_tokens", 16000)),
                    use_web_fetch=self.use_web_fetch,
                    native_options=self.native_options,
                )
            pages.update(found.pages)
            result = self._check_and_write(request, found, pages, fetch, emit)
        finally:
            scraper.close()
        result.duration_s = round(time.monotonic() - started, 2)
        result.usage = {**found.usage}
        for key, value in usage_since(before, self._usage_snapshot()).items():
            result.usage[f"llm_{key}"] = value
        return result

    # ------------------------------------------------------------------ shared steps

    def _scraper(self, request: ResearchRequest) -> WebScraper:
        options = dict(self.scraper_options)
        # "recall" keeps blocks such as accordions and fact boxes that "balanced" drops;
        # a quote can only be verified against text the scraper kept.
        options.setdefault("extraction", "recall")
        if request.allow_any_domain:
            options.setdefault("allow_any_domain", True)
        else:
            options.setdefault("allowed_domains", request.domains)
        return WebScraper(**options)

    def _fetch(self, scraper: WebScraper, url: str) -> FetchedPage:
        try:
            page = scraper.scrape(url)
        except ScrapeError as exc:
            if "application/pdf" in exc.reason or "application/x-pdf" in exc.reason:
                return fetch_pdf(scraper, url)
            raise
        return FetchedPage(
            url=url,
            final_url=page.final_url,
            title=page.title,
            text=page.to_markdown(),
            fetched_at=page.fetched_at,
        )

    def _check_and_write(
        self,
        request: ResearchRequest,
        found: Discovery,
        pages: dict[str, FetchedPage | str],
        fetch: Callable[[str], FetchedPage],
        emit: EventCallback,
    ) -> WebResearchResult:
        warnings = list(found.warnings)
        # One page is one source: "doc.pdf#page=3" and "doc.pdf#page=7" cite the same file.
        for claim in found.claims:
            claim.url = urldefrag(claim.url).url
        pages = {urldefrag(url).url: page for url, page in pages.items()}
        found.fallback_pages = {urldefrag(u).url: p for u, p in found.fallback_pages.items()}
        # Sources: cited pages first, in order of first citation; at most max_sources.
        order: list[str] = []
        for claim in found.claims:
            if claim.url not in order:
                order.append(claim.url)
        over_limit = set(order[request.max_sources :])
        if over_limit:
            warnings.append(
                f"{len(over_limit)} cited page(s) beyond max_sources were not fetched; "
                "their claims are listed as not verified"
            )
        sources: list[Source] = []
        indexed: dict[str, IndexedPage | None] = {}
        for number, url in enumerate(order, 1):
            if url in over_limit:
                sources.append(
                    Source(id=number, url=url, available=False, error="over the max_sources limit")
                )
                indexed[url] = None
                continue
            if not request.allow_any_domain and not host_in_domains(url, request.domains):
                sources.append(
                    Source(id=number, url=url, available=False, error="outside the allowed sites")
                )
                indexed[url] = None
                continue
            page = pages.get(url)
            error = None
            if not isinstance(page, FetchedPage):
                try:
                    page = fetch(url)
                    pages[url] = page
                except ScrapeError as exc:
                    error = exc.reason
                except Exception as exc:  # noqa: BLE001 - one page must not stop the run
                    error = str(exc)
                if error and url in found.fallback_pages:
                    page = found.fallback_pages[url]
                    warnings.append(f"used Claude's web_fetch text for {url}: {error}")
                    error = None
            if error or not isinstance(page, FetchedPage):
                sources.append(Source(id=number, url=url, available=False, error=error))
                indexed[url] = None
                continue
            sources.append(
                Source(
                    id=number,
                    url=url,
                    final_url=page.final_url,
                    title=page.title,
                    fetched_at=page.fetched_at,
                    via=page.via,
                )
            )
            indexed[url] = IndexedPage.of(page.text)
        source_of = {s.url: s for s in sources}

        evidence: list[Evidence] = []
        for claim in found.claims:
            source = source_of.get(claim.url)
            if source is None:
                continue
            page = indexed.get(claim.url)
            emit("verify", claim.url)
            if page is None:
                evidence.append(
                    Evidence(
                        id=len(evidence) + 1,
                        source_id=source.id,
                        claim=claim.statement,
                        quote=claim.quote or "",
                        status="page_unavailable",
                    )
                )
                continue
            match = find_quote(page, claim.quote) if claim.quote else None
            grounded = False
            if match is None and self.grounding:
                passage = self._ground(claim.statement, page.text)
                if passage:
                    match = find_quote(page, passage)
                    grounded = match is not None
            if match is not None and len(match.excerpt) > self.max_quote_chars:
                warnings.append(f"a quote from [{source.id}] was longer than max_quote_chars")
                match = None
            evidence.append(
                Evidence(
                    id=len(evidence) + 1,
                    source_id=source.id,
                    claim=claim.statement,
                    quote=match.excerpt if match else (claim.quote or ""),
                    status="verified" if match else "not_found",
                    context=match.context if match else None,
                    grounded=grounded,
                )
            )
        evidence = _dedupe(evidence)

        emit("write", "")
        written = self._write(request, evidence)
        verified_ids = {e.id for e in evidence if e.status == "verified"}
        findings = []
        for item in written.findings:
            ids = [i for i in dict.fromkeys(item.evidence) if i in verified_ids]
            if ids and item.statement.strip():
                findings.append(Finding(statement=item.statement.strip(), evidence=ids))
        if len(findings) < len(written.findings):
            warnings.append(
                f"{len(written.findings) - len(findings)} written finding(s) without a verified "
                "quote were dropped"
            )
        return WebResearchResult(
            title=written.title or request.instructions[:80],
            request=request,
            mode=self.mode,
            model=self.model,
            provider=self.provider,
            summary=written.summary if findings else "",
            findings=findings,
            evidence=evidence,
            sources=sources,
            queries=found.queries,
            consulted=found.consulted,
            not_answered=written.not_answered,
            disagreements=written.disagreements,
            draft_answer=found.draft_answer,
            warnings=list(dict.fromkeys(warnings)),
        )

    def _ground(self, claim: str, page_text: str) -> str | None:
        material = SourceMaterial()
        user = f"Claim: {claim}\n\nThe page:\n\n" + material.wrap(
            page_text[: self.max_chars_per_page], label="page"
        )
        try:
            answer = self.support_llm.chat_parsed(
                source_material_messages(GROUNDING_SYSTEM, user), Grounding, **self.chat_options
            )
        except Exception as exc:  # noqa: BLE001 - the claim stays unverified
            logger.warning("grounding call failed: %s", exc)
            return None
        return answer.passage

    def _write(self, request: ResearchRequest, evidence: list[Evidence]) -> WrittenDocument:
        verified = [e for e in evidence if e.status == "verified"]
        if not verified:
            return WrittenDocument(
                title=request.instructions.strip().splitlines()[0][:80],
                summary="",
                findings=[],
                not_answered=[request.instructions.strip()],
            )
        material = SourceMaterial()
        listing = "\n".join(f'{e.id}. "{e.quote}" (source {e.source_id})' for e in verified)
        user = f"{request_text(request)}\n\nVerified quotes:\n\n" + material.wrap(
            listing, label="verified quotes"
        )
        return self.support_llm.chat_parsed(
            source_material_messages(WRITE_SYSTEM, user), WrittenDocument, **self.chat_options
        )

    def _usage_snapshot(self) -> dict[str, int]:
        total: dict[str, int] = {}
        for client in {id(c): c for c in (self._llm, self._support_llm) if c is not None}.values():
            counter = getattr(client, "usage", None)
            if counter is not None and hasattr(counter, "snapshot"):
                for k, v in counter.snapshot().items():
                    total[k] = total.get(k, 0) + v
        return total


def _dedupe(evidence: list[Evidence]) -> list[Evidence]:
    """One evidence item per (source, quote); ids stay stable for the writer."""
    seen: set[tuple[int, str]] = set()
    out = []
    for e in evidence:
        key = (e.source_id, e.quote.strip().lower())
        if key in seen and e.status == "verified":
            continue
        seen.add(key)
        out.append(e)
    return out
