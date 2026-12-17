"""Prompts and structured-output schemas of the web research component."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from gaik.software_components.source_material import with_source_material_instruction

# ---------------------------------------------------------------- searxng loop

LOOP_SYSTEM = with_source_material_instruction(
    "You are a careful web researcher. You answer a research request by searching "
    "the web with a search engine and reading pages, one step at a time. Each turn "
    "choose exactly one action:\n"
    "- search: give one focused search query (keywords, not a sentence; write it in "
    "the language the sources are likely written in).\n"
    "- read: give up to 3 URLs from the search results to read in full. Prefer "
    "official and primary sources and pages whose snippet suggests they answer the "
    "request.\n"
    "- finish: when the notes answer the request, or nothing more is likely to be found.\n"
    "Do not read a page twice. Do not invent URLs: only URLs listed in the results or "
    "in the request can be read."
)


class NextStep(BaseModel):
    """The research loop's next action."""

    reasoning: str = Field(description="One or two sentences on why this action is next.")
    action: Literal["search", "read", "finish"]
    query: str | None = Field(default=None, description="The search query, for action search.")
    urls: list[str] = Field(
        default_factory=list, description="URLs to read, for action read (at most 3)."
    )


NOTES_SYSTEM = with_source_material_instruction(
    "You take notes from one web page for a research request. List each fact on the "
    "page that helps answer the request. For every fact give a short statement in your "
    "own words and a verbatim quote copied exactly from the page (one or two "
    "sentences, at most 300 characters) that supports it. Copy the quote character "
    "for character; do not fix typos, translate or shorten it with ellipses. If the "
    "page has nothing relevant, return no facts."
)


class PageFact(BaseModel):
    statement: str = Field(description="The fact, in your own words.")
    quote: str = Field(description="A verbatim quote from the page supporting the fact.")


class PageNotes(BaseModel):
    facts: list[PageFact] = Field(default_factory=list)


# ---------------------------------------------------------------- shared steps

GROUNDING_SYSTEM = with_source_material_instruction(
    "You check a claim against one web page. If the page supports the claim, return "
    "the shortest passage copied verbatim from the page (at most 300 characters) that "
    "supports it, character for character. If the page does not support the claim, "
    "return null."
)


class Grounding(BaseModel):
    passage: str | None = Field(
        default=None, description="Verbatim supporting passage from the page, or null."
    )


WRITE_SYSTEM = (
    "You write the findings of a web research request. You get the request and a "
    "numbered list of quotes, each verified to appear on the web page it cites. Write "
    "findings that answer the request using only these quotes: every finding lists the "
    "numbers of the quotes it rests on, and says nothing the quotes do not support. "
    "Merge quotes that say the same thing into one finding. Keep figures, dates and "
    "names exactly as quoted. Then list what the request asked for that no quote "
    "answers, and note where quotes disagree. Write in the requested output language."
)


class WrittenFinding(BaseModel):
    statement: str
    evidence: list[int] = Field(description="Numbers of the quotes this finding rests on.")


class WrittenDocument(BaseModel):
    title: str = Field(description="A short title for the research document.")
    summary: str = Field(description="Two to four sentences answering the request.")
    findings: list[WrittenFinding] = Field(default_factory=list)
    not_answered: list[str] = Field(default_factory=list)
    disagreements: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- prompt parsing

PARSE_SYSTEM = (
    "You turn a user's web research prompt into a structured request. Copy the "
    "research question and every instruction on content into 'instructions'. Put "
    "the sites to search into 'domains' (bare domains such as kela.fi) and full page "
    "addresses into 'urls'. Set country (two-letter code), search_language, "
    "output_language and time_range only when the prompt says or clearly implies "
    "them. Never invent domains."
)


class ParsedPrompt(BaseModel):
    instructions: str
    domains: list[str] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    country: str | None = None
    search_language: str | None = None
    output_language: str | None = None
    time_range: Literal["day", "week", "month", "year"] | None = None


# ---------------------------------------------------------------- native modes

NATIVE_INSTRUCTIONS = (
    "Research the request below on the web and answer it. Report each fact as its "
    "own line in exactly this form:\n"
    'FACT: <the fact in your own words> | QUOTE: "<verbatim sentence copied from the '
    "page>\" | URL: <the page's URL>\n"
    "Copy each quote character for character from the page (at most 300 characters). "
    "Use only pages on the allowed sites. After the facts you may add a short "
    "summary."
)


def request_text(request) -> str:
    """The request as text for a model."""
    lines = [f"Research request: {request.instructions.strip()}"]
    if request.domains:
        lines.append("Allowed sites: " + ", ".join(request.domains))
    if request.urls:
        lines.append("Pages to read: " + ", ".join(request.urls))
    if request.country:
        lines.append(f"Country: {request.country}")
    if request.search_language:
        lines.append(f"Search language: {request.search_language}")
    if request.time_range:
        lines.append(f"Only recent material, from the last {request.time_range}.")
    lines.append(
        "Output language: " + (request.output_language or "the language of the research request")
    )
    return "\n".join(lines)
