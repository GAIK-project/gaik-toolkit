"""``openai`` mode: OpenAI's native ``web_search`` tool in the Responses API.

One Responses call on an ``OpenAI`` or ``AzureOpenAI`` client. The model searches
and opens pages itself; gaik reads its facts, quotes and cited URLs, and the
shared steps then check every quote against the page as gaik fetches it.
"""

from __future__ import annotations

import re
from typing import Any

from .models import Claim, Discovery, ResearchRequest, host_in_domains
from .prompts import NATIVE_INSTRUCTIONS, request_text

_FACT_LINE = re.compile(
    r"FACT:\s*(?P<fact>.+?)\s*\|\s*QUOTE:\s*[\"\u201c\u201d]?(?P<quote>.+?)[\"\u201c\u201d]?\s*"
    r"\|\s*URL:\s*(?P<url>\S+)",
    re.IGNORECASE,
)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _clean_url(url: str) -> str:
    url = url.strip().strip("<>()[]").rstrip(".,;")
    # Responses add ?utm_source=openai to cited links; keep the page's own URL.
    url = re.sub(r"[?&]utm_source=openai$", "", url)
    return url


def parse_fact_lines(text: str) -> list[Claim]:
    """Claims written as ``FACT: ... | QUOTE: "..." | URL: ...`` lines."""
    claims = []
    for line in text.splitlines():
        match = _FACT_LINE.search(line.replace("**", ""))
        if not match:
            continue
        url = _clean_url(match.group("url"))
        md_link = re.match(r"\[[^\]]*\]\((\S+?)\)", match.group("url"))
        if md_link:
            url = _clean_url(md_link.group(1))
        claims.append(
            Claim(
                statement=match.group("fact").strip(),
                quote=match.group("quote").strip().strip('"'),
                url=url,
            )
        )
    return claims


def openai_tools(request: ResearchRequest, tool_type: str = "web_search") -> list[dict]:
    tool: dict[str, Any] = {"type": tool_type}
    if request.domains and not request.allow_any_domain:
        tool["filters"] = {"allowed_domains": request.domains[:100]}
    location = {
        key: value
        for key, value in (
            ("country", request.country),
            ("city", request.city),
            ("region", request.region),
            ("timezone", request.timezone),
        )
        if value
    }
    if location:
        tool["user_location"] = {"type": "approximate", **location}
    return [tool]


def parse_response(response: Any, request: ResearchRequest) -> Discovery:
    """Queries, consulted sources, claims and the answer text of a Responses result."""
    found = Discovery()
    text_parts: list[str] = []
    cited: list[str] = []
    for item in _get(response, "output", []) or []:
        kind = _get(item, "type")
        if kind == "web_search_call":
            action = _get(item, "action") or {}
            query = _get(action, "query")
            if query:
                found.queries.append(query)
            for query in _get(action, "queries") or []:
                if query not in found.queries:
                    found.queries.append(query)
            for source in _get(action, "sources") or []:
                url = _get(source, "url")
                if url:
                    found.consulted.append(_clean_url(url))
            url = _get(action, "url")
            if url:
                found.consulted.append(_clean_url(url))
        elif kind == "message":
            for part in _get(item, "content", []) or []:
                if _get(part, "type") != "output_text":
                    continue
                text_parts.append(_get(part, "text") or "")
                for note in _get(part, "annotations", []) or []:
                    if _get(note, "type") == "url_citation" and _get(note, "url"):
                        cited.append(_clean_url(_get(note, "url")))
    text = "\n".join(text_parts)
    found.draft_answer = text or None
    found.claims = parse_fact_lines(text)
    if not found.claims and text:
        found.warnings.append("the answer had no FACT lines; only its citations could be used")
    for url in cited:
        if url not in found.consulted:
            found.consulted.append(url)
    found.consulted = list(dict.fromkeys(found.consulted))
    if request.domains and not request.allow_any_domain:
        outside = [c for c in found.claims if not host_in_domains(c.url, request.domains)]
        for claim in outside:
            found.warnings.append(f"dropped a citation outside the allowed sites: {claim.url}")
        found.claims = [c for c in found.claims if c not in outside]
    usage = _get(response, "usage")
    if usage is not None:
        found.usage = {
            "input_tokens": int(_get(usage, "input_tokens", 0) or 0),
            "output_tokens": int(_get(usage, "output_tokens", 0) or 0),
        }
    found.usage["web_search_calls"] = sum(
        1 for item in _get(response, "output", []) or [] if _get(item, "type") == "web_search_call"
    )
    return found


def run_openai_search(
    client: Any,
    model: str,
    request: ResearchRequest,
    *,
    native_options: dict | None = None,
) -> Discovery:
    options = dict(native_options or {})
    tool_type = options.pop("tool_type", "web_search")
    kwargs: dict[str, Any] = {
        "model": model,
        "instructions": NATIVE_INSTRUCTIONS,
        "input": request_text(request),
        "tools": openai_tools(request, tool_type),
        "include": ["web_search_call.action.sources"],
        # Responses counts searches and opens against one tool budget.
        "max_tool_calls": min(
            request.max_searches, options.pop("max_tool_calls", request.max_searches)
        ),
    }
    kwargs.update(options)
    response = client.responses.create(**kwargs)
    return parse_response(response, request)
