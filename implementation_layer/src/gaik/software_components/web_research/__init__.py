"""Web Research

Researches a question on the web and returns a document whose every quote was
found, by code, on the page it cites. Three ways to find pages:

- ``searxng``: any gaik model drives a search loop over a SearXNG instance and
  reads pages with ``WebScraper``;
- ``openai``: OpenAI's native ``web_search`` tool (OpenAI or Azure);
- ``claude``: Claude's native ``web_search`` and ``web_fetch`` tools (Claude API or
  Foundry).

Whatever the mode, gaik then fetches each cited page with ``WebScraper``, checks
each quote against the page text and writes the findings only from quotes that
passed. ``WebResearchResult.save_sources()`` writes those pages as source files
for the Report Writer.

Main Classes:
    - WebResearcher: Runs the research
    - ResearchRequest: What to find and where to look
    - WebResearchResult: The document, its evidence and sources
    - SearXNGClient: A client for SearXNG's JSON API

Example:
    >>> from gaik.software_components.web_research import ResearchRequest, WebResearcher
    >>> researcher = WebResearcher(mode="searxng", searxng_url="http://localhost:8888")
    >>> result = researcher.run(ResearchRequest(
    ...     instructions="What is the general housing allowance and who can get it?",
    ...     domains=["kela.fi"],
    ... ))
    >>> print(result.to_markdown())
"""

from .models import (
    Claim,
    Evidence,
    FetchedPage,
    Finding,
    ResearchRequest,
    Source,
    WebResearchResult,
)
from .researcher import WebResearcher, WebResearchError
from .searxng import SearchHit, SearchPage, SearXNGClient, SearXNGError
from .verify import IndexedPage, find_quote

__all__ = [
    "WebResearcher",
    "WebResearchError",
    "ResearchRequest",
    "WebResearchResult",
    "Finding",
    "Evidence",
    "Source",
    "Claim",
    "FetchedPage",
    "SearXNGClient",
    "SearXNGError",
    "SearchHit",
    "SearchPage",
    "IndexedPage",
    "find_quote",
]

__version__ = "0.1.0"
