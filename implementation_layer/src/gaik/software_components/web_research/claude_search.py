"""``claude`` mode: Claude's native ``web_search`` and ``web_fetch`` server tools.

One Messages conversation on an ``Anthropic`` or ``AnthropicFoundry`` client. A
paused turn (``pause_turn``) is sent back as the API asks, with the container id
of dynamic filtering. Claims come from the answer's citations, whose
``cited_text`` is copied from the page, and from ``FACT`` lines in the text.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from .models import Claim, Discovery, FetchedPage, ResearchRequest, host_in_domains
from .openai_search import _get, parse_fact_lines
from .prompts import NATIVE_INSTRUCTIONS, request_text

MAX_RESUMES = 4

TOOL_VERSIONS = {
    # The Claude API: dynamic filtering versions.
    "anthropic": ("web_search_20260318", "web_fetch_20260318"),
    # Foundry deployments hosted on Azure offer only the basic versions.
    "anthropic_foundry": ("web_search_20250305", "web_fetch_20250910"),
}


def claude_tools(
    request: ResearchRequest, provider: str, *, use_web_fetch: bool, versions=None
) -> list[dict]:
    search_type, fetch_type = versions or TOOL_VERSIONS.get(provider, TOOL_VERSIONS["anthropic"])
    search: dict[str, Any] = {
        "type": search_type,
        "name": "web_search",
        "max_uses": request.max_searches,
    }
    if request.domains and not request.allow_any_domain:
        search["allowed_domains"] = request.domains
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
        search["user_location"] = {"type": "approximate", **location}
    tools = [search]
    if use_web_fetch:
        fetch: dict[str, Any] = {
            "type": fetch_type,
            "name": "web_fetch",
            "max_uses": request.max_sources,
            "citations": {"enabled": True},
        }
        if request.domains and not request.allow_any_domain:
            fetch["allowed_domains"] = request.domains
        tools.append(fetch)
    return tools


def _dump(block: Any) -> dict:
    if isinstance(block, dict):
        return block
    if hasattr(block, "model_dump"):
        return block.model_dump(mode="json", exclude_none=True)
    return dict(block.__dict__)


def parse_messages(responses: list[Any], request: ResearchRequest) -> Discovery:
    found = Discovery()
    text_parts: list[str] = []
    citation_claims: list[Claim] = []
    fetched: dict[str, str] = {}
    usage: dict[str, int] = {}
    now = datetime.now(UTC).isoformat(timespec="seconds")
    for response in responses:
        u = _get(response, "usage")
        if u is not None:
            for key in ("input_tokens", "output_tokens"):
                usage[key] = usage.get(key, 0) + int(_get(u, key, 0) or 0)
            server = _get(u, "server_tool_use")
            if server is not None:
                for key in ("web_search_requests", "web_fetch_requests"):
                    usage[key] = usage.get(key, 0) + int(_get(server, key, 0) or 0)
        for raw in _get(response, "content", []) or []:
            block = _dump(raw)
            kind = block.get("type")
            if kind == "server_tool_use" and block.get("name") == "web_search":
                query = (block.get("input") or {}).get("query")
                if query:
                    found.queries.append(query)
            elif kind == "web_search_tool_result":
                content = block.get("content")
                if isinstance(content, dict) and content.get("type", "").endswith("error"):
                    found.warnings.append(f"web search error: {content.get('error_code')}")
                    continue
                for result in content or []:
                    if isinstance(result, dict) and result.get("url"):
                        found.consulted.append(result["url"])
            elif kind == "web_fetch_tool_result":
                content = block.get("content") or {}
                if content.get("type", "").endswith("error"):
                    found.warnings.append(f"web fetch error: {content.get('error_code')}")
                    continue
                url = content.get("url")
                source = (content.get("content") or {}).get("source") or {}
                data = source.get("data") if source.get("type") == "text" else None
                if url:
                    found.consulted.append(url)
                    if data:
                        fetched[url] = data
            elif kind == "text":
                text = block.get("text") or ""
                text_parts.append(text)
                for citation in block.get("citations") or []:
                    quote = (citation.get("cited_text") or "").strip()
                    url = citation.get("url")
                    if not url and citation.get("type") == "char_location":
                        url = next((u for u, d in fetched.items() if quote and quote in d), None)
                    if url and quote and text.strip():
                        citation_claims.append(Claim(statement=text.strip(), url=url, quote=quote))
    # Citations split a sentence into several text blocks, so the blocks join with no
    # separator; a FACT line glued to the model's narration gets its own line.
    answer = re.sub(r"(?<!\n)FACT:", "\nFACT:", "".join(text_parts)).strip()
    found.draft_answer = answer or None
    line_claims = parse_fact_lines(answer)
    # Citation quotes are copied by the API from the page; FACT lines are the model's own.
    found.claims = citation_claims + [
        c
        for c in line_claims
        if (c.url, c.quote) not in {(x.url, x.quote) for x in citation_claims}
    ]
    for url, data in fetched.items():
        found.fallback_pages[url] = FetchedPage(
            url=url, final_url=url, title=None, text=data, fetched_at=now, via="web_fetch"
        )
    found.consulted = list(dict.fromkeys(found.consulted))
    if request.domains and not request.allow_any_domain:
        outside = [c for c in found.claims if not host_in_domains(c.url, request.domains)]
        for claim in outside:
            found.warnings.append(f"dropped a citation outside the allowed sites: {claim.url}")
        found.claims = [c for c in found.claims if c not in outside]
    found.usage = usage
    return found


def run_claude_search(
    client: Any,
    model: str,
    provider: str,
    request: ResearchRequest,
    *,
    max_tokens: int = 16000,
    use_web_fetch: bool = True,
    native_options: dict | None = None,
) -> Discovery:
    options = dict(native_options or {})
    versions = options.pop("tool_versions", None)
    messages: list[dict] = [{"role": "user", "content": request_text(request)}]
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": NATIVE_INSTRUCTIONS,
        "tools": claude_tools(request, provider, use_web_fetch=use_web_fetch, versions=versions),
    }
    kwargs.update(options)
    responses = []
    container_id = None
    budget_exhausted = False
    for _ in range(MAX_RESUMES + 1):
        call = dict(kwargs, messages=messages)
        if container_id:
            call["container"] = container_id
        response = client.messages.create(**call)
        responses.append(response)
        container = _get(response, "container")
        if container is not None and _get(container, "id"):
            container_id = _get(container, "id")
        if _get(response, "stop_reason") != "pause_turn":
            break
        # Each resume is a new API request. Only grant the unused tool budget.
        usage = _get(_get(response, "usage"), "server_tool_use")
        remaining = []
        for tool in kwargs["tools"]:
            name = tool.get("name")
            if name in ("web_search", "web_fetch") and "max_uses" in tool:
                used = int(_get(usage, f"{name}_requests", 0) or 0)
                left = tool["max_uses"] - used
                if left <= 0:
                    continue
                tool = {**tool, "max_uses": left}
            remaining.append(tool)
        if not remaining:
            budget_exhausted = True
            break
        kwargs["tools"] = remaining
        messages = [*messages, {"role": "assistant", "content": _get(response, "content")}]
    found = parse_messages(responses, request)
    stop = _get(responses[-1], "stop_reason")
    if budget_exhausted:
        found.warnings.append("stopped at the tool budget while the search was paused")
    elif stop == "pause_turn":
        found.warnings.append("the search was still paused after the resume limit")
    elif stop == "refusal":
        found.warnings.append("the model declined the request")
    elif stop == "max_tokens":
        found.warnings.append("the answer was cut at max_tokens")
    return found
