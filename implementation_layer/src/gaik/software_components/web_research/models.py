"""Data models of the web research component: the request, the evidence and the result."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator

Mode = Literal["searxng", "openai", "claude"]
TimeRange = Literal["day", "week", "month", "year"]
EvidenceStatus = Literal["verified", "not_found", "page_unavailable"]

_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")


def clean_domain(value: str) -> str:
    """``https://www.Kela.fi/path`` -> ``kela.fi``; a bare domain is lowercased."""
    text = value.strip().lower()
    if "://" in text:
        text = urlsplit(text).hostname or ""
    text = text.split("/")[0].split(":")[0].strip(".")
    if text.startswith("www."):
        text = text[4:]
    return text


def host_in_domains(url: str, domains: list[str]) -> bool:
    """Whether the URL's host is one of ``domains`` or a subdomain of one."""
    host = (urlsplit(url).hostname or "").lower().strip(".")
    if not host:
        return False
    return any(host == d or host.endswith(f".{d}") for d in domains)


class ResearchRequest(BaseModel):
    """What to find on the web and where to look.

    Attributes:
        instructions: What the research should find out, in plain language.
        domains: Sites to search and read (``kela.fi`` also allows ``www.kela.fi``).
            Required unless ``urls`` are given or ``allow_any_domain`` is set; the
            hosts of ``urls`` are added to it.
        urls: Pages that are read in any case.
        country: Two-letter country code (``FI``) for localized results.
        city, region, timezone: Optional finer location, used by the native modes.
        search_language: Language code of the search results (``fi``, ``en``).
        output_language: Language of the document; by default the instructions'.
        time_range: Only results from the last day, week, month or year.
        max_searches: Most searches one run makes.
        max_sources: Most pages one run reads and cites.
        allow_any_domain: Search the whole public web. Off by default.
    """

    instructions: str = Field(min_length=3, max_length=8000)
    domains: list[str] = Field(default_factory=list, max_length=100)
    urls: list[str] = Field(default_factory=list, max_length=20)
    country: str | None = None
    city: str | None = None
    region: str | None = None
    timezone: str | None = None
    search_language: str | None = None
    output_language: str | None = None
    time_range: TimeRange | None = None
    max_searches: int = Field(default=5, ge=1, le=30)
    max_sources: int = Field(default=8, ge=1, le=40)
    allow_any_domain: bool = False

    @field_validator("domains")
    @classmethod
    def _domains(cls, value: list[str]) -> list[str]:
        out: list[str] = []
        for item in value:
            domain = clean_domain(item)
            if not _DOMAIN.match(domain):
                raise ValueError(f"not a domain: {item!r}")
            if domain not in out:
                out.append(domain)
        return out

    @field_validator("urls")
    @classmethod
    def _urls(cls, value: list[str]) -> list[str]:
        for url in value:
            parts = urlsplit(url.strip())
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise ValueError(f"not an http(s) URL: {url!r}")
        return [url.strip() for url in value]

    @field_validator("country")
    @classmethod
    def _country(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", value):
            raise ValueError("country must be a two-letter code such as FI")
        return value

    @field_validator("search_language", "output_language")
    @classmethod
    def _language(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?", value):
            raise ValueError("language must be a code such as fi, en or en-GB")
        return value

    @model_validator(mode="after")
    def _scope(self) -> ResearchRequest:
        for url in self.urls:
            host = clean_domain(url)
            if not self.allow_any_domain and not host_in_domains(url, self.domains):
                self.domains.append(host)
        if not self.domains and not self.allow_any_domain:
            raise ValueError(
                "give the domains to search (domains=[...]) or pages to read (urls=[...]); "
                "allow_any_domain=True searches the whole web"
            )
        if self.allow_any_domain and self.domains:
            # Domains still steer the search; reading stays open to any public host.
            pass
        return self

    def where(self) -> str:
        """One line saying where the research looked."""
        parts = []
        if self.domains:
            parts.append("sites: " + ", ".join(self.domains))
        elif self.allow_any_domain:
            parts.append("the whole web")
        if self.urls:
            parts.append(f"{len(self.urls)} given page(s)")
        if self.country:
            parts.append(f"country {self.country}")
        if self.search_language:
            parts.append(f"language {self.search_language}")
        if self.time_range:
            parts.append(f"last {self.time_range}")
        return "; ".join(parts)


@dataclass
class Claim:
    """A claim a search mode found, with the quote and page it rests on (unchecked)."""

    statement: str
    url: str
    quote: str | None = None


@dataclass
class FetchedPage:
    """Page text that a quote is checked against."""

    url: str
    final_url: str
    title: str | None
    text: str
    fetched_at: str
    via: Literal["web_scraper", "web_fetch"] = "web_scraper"


@dataclass
class Discovery:
    """What a search mode returns before the shared fetch, verify and write steps."""

    claims: list[Claim] = field(default_factory=list)
    consulted: list[str] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    pages: dict[str, FetchedPage] = field(default_factory=dict)
    fallback_pages: dict[str, FetchedPage] = field(default_factory=dict)
    draft_answer: str | None = None
    warnings: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)


class Source(BaseModel):
    """A page the document cites or tried to cite."""

    id: int
    url: str
    final_url: str | None = None
    title: str | None = None
    fetched_at: str | None = None
    via: str | None = None
    available: bool = True
    error: str | None = None


class Evidence(BaseModel):
    """A quote and whether gaik found it on the page it fetched."""

    id: int
    source_id: int
    claim: str
    quote: str
    status: EvidenceStatus
    context: str | None = None
    grounded: bool = Field(
        default=False, description="The quote came from the grounding call, not the search."
    )


class Finding(BaseModel):
    """A statement of the document and the verified evidence it rests on."""

    statement: str
    evidence: list[int]


class WebResearchResult(BaseModel):
    """The research document and everything needed to check it."""

    title: str
    request: ResearchRequest
    mode: Mode
    model: str
    provider: str
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    duration_s: float = 0.0
    summary: str = ""
    findings: list[Finding] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    queries: list[str] = Field(default_factory=list)
    consulted: list[str] = Field(default_factory=list)
    not_answered: list[str] = Field(default_factory=list)
    disagreements: list[str] = Field(default_factory=list)
    draft_answer: str | None = None
    warnings: list[str] = Field(default_factory=list)
    usage: dict[str, int] = Field(default_factory=dict)

    # ------------------------------------------------------------------ lookups

    def source(self, source_id: int) -> Source:
        return next(s for s in self.sources if s.id == source_id)

    def verified_evidence(self) -> list[Evidence]:
        return [e for e in self.evidence if e.status == "verified"]

    def unverified_evidence(self) -> list[Evidence]:
        return [e for e in self.evidence if e.status != "verified"]

    def _source_numbers(self, finding: Finding) -> list[int]:
        by_id = {e.id: e for e in self.evidence}
        numbers: list[int] = []
        for eid in finding.evidence:
            sid = by_id[eid].source_id
            if sid not in numbers:
                numbers.append(sid)
        return numbers

    # ------------------------------------------------------------------ output

    def to_markdown(self) -> str:
        """The research document: findings with numbered citations and quotes."""
        by_id = {e.id: e for e in self.evidence}
        lines = [f"# {self.title}", ""]
        lines.append(f"**Request:** {self.request.instructions.strip()}")
        lines.append("")
        lines.append(f"**Searched:** {self.request.where()}")
        lines.append(
            f"**Method:** {self.mode} mode, {self.provider} {self.model}; "
            f"{len(self.queries)} searches, {len(self.sources)} pages; {self.created_at[:10]}"
        )
        lines.append(
            "Every quote below was found by code in the text of the cited page "
            "as fetched on that date."
        )
        lines.append("")
        if self.summary:
            lines += ["## Summary", "", self.summary.strip(), ""]
        lines += ["## Findings", ""]
        if not self.findings:
            lines += ["No finding could be backed by a quote from the pages read.", ""]
        for number, finding in enumerate(self.findings, 1):
            cites = "".join(f"[{n}]" for n in self._source_numbers(finding))
            lines.append(f"{number}. {finding.statement.strip()} {cites}")
            for eid in finding.evidence:
                ev = by_id[eid]
                lines.append(f'   > "{_plain(ev.quote)}" [{ev.source_id}]')
            lines.append("")
        if self.not_answered:
            lines += ["## Not answered by the sources", ""]
            lines += [f"- {item}" for item in self.not_answered]
            lines.append("")
        if self.disagreements:
            lines += ["## Where sources disagree", ""]
            lines += [f"- {item}" for item in self.disagreements]
            lines.append("")
        unverified = self.unverified_evidence()
        if unverified:
            lines += [
                "## Not verified",
                "",
                "These claims came from the search but their quote was not found on the "
                "page, or the page could not be read. They are not part of the findings.",
                "",
            ]
            for ev in unverified:
                reason = (
                    "page not readable" if ev.status == "page_unavailable" else "quote not found"
                )
                lines.append(f"- {ev.claim.strip()} [{ev.source_id}] ({reason})")
            lines.append("")
        lines += ["## Sources", ""]
        for s in self.sources:
            title = s.title or s.final_url or s.url
            url = s.final_url or s.url
            note = f", fetched {s.fetched_at[:10]}" if s.fetched_at else ""
            if not s.available:
                note += f"; not readable: {s.error}" if s.error else "; not readable"
            lines.append(f"[{s.id}] {title}. <{url}>{note}")
        lines.append("")
        if self.warnings:
            lines += ["## Notes", ""] + [f"- {w}" for w in self.warnings] + [""]
        return "\n".join(lines).rstrip() + "\n"

    def to_source_document(self) -> str:
        """One concise Markdown source file of the verified findings, for Report Writer.

        Holds the request, where and when the research looked, each finding with its
        verified quotes and numbered citations, and the list of cited pages. Unverified
        claims and the native answer are left out, so every quote in the file stands on
        a web page gaik fetched. Hand it to a report like any other source file, or
        save it with :meth:`save_source_document`.
        """
        by_id = {e.id: e for e in self.evidence}
        cited: list[int] = []
        for finding in self.findings:
            for sid in self._source_numbers(finding):
                if sid not in cited:
                    cited.append(sid)
        number = {sid: n for n, sid in enumerate(cited, 1)}
        lines = [f"# Web research: {self.title}", ""]
        lines.append(f"Question: {self.request.instructions.strip()}")
        lines.append(f"Searched: {self.request.where()}; on {self.created_at[:10]}")
        lines.append(
            "Each quote below was found word for word on the cited page as fetched on that date."
        )
        lines.append("")
        if self.summary:
            lines += ["## Summary", "", self.summary.strip(), ""]
        lines += ["## Findings", ""]
        if not self.findings:
            lines += ["The pages searched gave no verified answer.", ""]
        for finding in self.findings:
            cites = "".join(f"[{number[s]}]" for s in self._source_numbers(finding))
            lines.append(f"- {finding.statement.strip()} {cites}")
            for eid in finding.evidence:
                ev = by_id[eid]
                lines.append(f'  > "{_plain(ev.quote)}" [{number[ev.source_id]}]')
        lines.append("")
        if self.not_answered:
            lines += ["## Not found on the searched sites", ""]
            lines += [f"- {item}" for item in self.not_answered] + [""]
        if cited:
            lines += ["## Sources", ""]
            for sid in cited:
                s = self.source(sid)
                url = s.final_url or s.url
                lines.append(
                    f"[{number[sid]}] {s.title or url}. {url} (fetched {(s.fetched_at or '')[:10]})"
                )
        return "\n".join(lines).rstrip() + "\n"

    def source_document_name(self) -> str:
        """A file name for :meth:`to_source_document`: ``web_research_<title>.md``."""
        slug = re.sub(r"[^a-z0-9]+", "_", self.title.lower()).strip("_")[:50] or "results"
        return f"web_research_{slug}.md"

    def save_source_document(self, directory: str | Path) -> Path:
        """Write :meth:`to_source_document` into ``directory`` and return its path."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / self.source_document_name()
        path.write_text(self.to_source_document(), encoding="utf-8")
        return path

    def to_model_text(self) -> str:
        """The verified findings as text for another prompt (no unverified claims)."""
        by_id = {e.id: e for e in self.evidence}
        out = [f"Web research: {self.title}"]
        for finding in self.findings:
            out.append(f"- {finding.statement}")
            for eid in finding.evidence:
                ev = by_id[eid]
                src = self.source(ev.source_id)
                out.append(f'  quote: "{_plain(ev.quote)}" ({src.final_url or src.url})')
        return "\n".join(out)

    def to_json(self, indent: int | None = 2) -> str:
        return self.model_dump_json(indent=indent)

    def save(self, path: str | Path) -> Path:
        """Write the result as JSON (``.json``) or the document as Markdown (other)."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        text = self.to_json() if path.suffix.lower() == ".json" else self.to_markdown()
        path.write_text(text, encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: str | Path) -> WebResearchResult:
        return cls.model_validate_json(Path(path).read_text(encoding="utf-8"))

    def to_docx(self, path: str | Path) -> Path:
        """The document as Word; needs pypandoc and the Pandoc binary."""
        import tempfile

        from gaik.software_components._pandoc import markdown_file_to_docx

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="gaik_web_research_") as tmp:
            md = Path(tmp) / f"{path.stem}.md"
            md.write_text(self.to_markdown(), encoding="utf-8")
            return markdown_file_to_docx(md, path)

    def save_sources(self, directory: str | Path) -> list[Path]:
        """Write one Markdown source file per page with verified evidence, for Report Writer.

        Each file holds the page's title, URL and fetch date, then each verified quote
        with the paragraph around it, so KnowledgeCurator's quote check finds the
        words in the file. Unverified claims are never written. A
        ``web_sources.json`` manifest lists the files with their URLs.

        Returns:
            The paths of the source files (not the manifest), to list in a
            ``ReportSpec``'s sources (for example under ``secondary``).
        """
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        manifest = []
        paths: list[Path] = []
        verified = self.verified_evidence()
        for s in self.sources:
            items = [e for e in verified if e.source_id == s.id]
            if not items:
                continue
            url = s.final_url or s.url
            name = f"web_{s.id:02d}_{_slug(url)}.md"
            body = [f"# {s.title or url}", "", f"Source: {url}"]
            if s.fetched_at:
                body.append(f"Fetched: {s.fetched_at}")
            body += [
                "",
                f"Passages from this page found for: {self.request.instructions.strip()}",
                "",
            ]
            seen: set[str] = set()
            for ev in items:
                passage = (ev.context or ev.quote).strip()
                if passage in seen:
                    continue
                seen.add(passage)
                body += [passage, ""]
            file = directory / name
            file.write_text("\n".join(body).rstrip() + "\n", encoding="utf-8")
            paths.append(file)
            manifest.append(
                {"file": name, "url": url, "title": s.title, "fetched_at": s.fetched_at}
            )
        (directory / "web_sources.json").write_text(
            json.dumps(
                {"request": self.request.instructions, "mode": self.mode, "sources": manifest},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return paths


_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)\s]*\)")


def _plain(text: str) -> str:
    """Markdown links shown as their text: ``[a form](https://...)`` -> ``a form``."""
    return _MD_LINK.sub(r"\1", text).strip()


def _slug(url: str) -> str:
    parts = urlsplit(url)
    text = f"{parts.hostname or ''}{parts.path}".lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:60] or "page"
