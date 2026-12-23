"""Offline tests for the web research component.

A scripted fake model, ``httpx.MockTransport`` pages on ``*.test`` hosts and recorded
native answers: no test reaches the network or a provider.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

pytest.importorskip("trafilatura")
pytest.importorskip("protego")

from gaik.software_components.web_research import (  # noqa: E402
    IndexedPage,
    ResearchRequest,
    SearXNGClient,
    WebResearcher,
    WebResearchResult,
    find_quote,
)
from gaik.software_components.web_research.claude_search import (  # noqa: E402
    claude_tools,
    parse_messages,
)
from gaik.software_components.web_research.openai_search import (  # noqa: E402
    openai_tools,
    parse_fact_lines,
    parse_response,
)
from gaik.software_components.web_research.prompts import (  # noqa: E402
    Grounding,
    NextStep,
    PageFact,
    PageNotes,
    WrittenDocument,
    WrittenFinding,
)

HTML = {"content-type": "text/html; charset=utf-8"}
FILLER = " ".join(["Benefits are paid monthly to the applicant's bank account."] * 6)
ALLOWANCE = (
    "The general housing allowance is meant for low-income households. "
    "The amount is 80 percent of the difference between reasonable housing costs "
    "and the basic deductible. "
    "Students living in rented accommodation can also get it."
)
PAGES = {
    "https://www.agency.test/allowance": (
        "<html><head><title>Housing allowance</title></head><body><main>"
        "<h1>Housing allowance</h1>"
        f"<p>{ALLOWANCE}</p><p>{FILLER}</p></main></body></html>"
    ),
    "https://www.agency.test/apply": (
        "<html><head><title>How to apply</title></head><body><main>"
        "<h1>How to apply</h1>"
        "<p>You can apply for the allowance online in the e-service at any time of year.</p>"
        f"<p>{FILLER}</p></main></body></html>"
    ),
}


def pdf_bytes(text: str) -> bytes:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def page_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://www.agency.test/guide.pdf":
            body = pdf_bytes("You cannot get the allowance if you own your home.")
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=body)
        if url in PAGES:
            return httpx.Response(200, headers=HTML, content=PAGES[url].encode())
        return httpx.Response(404, headers=HTML, content=b"<html>missing</html>")

    return httpx.MockTransport(handler)


SEARX_RESULTS = {
    "results": [
        {
            "url": "https://www.agency.test/allowance",
            "title": "Housing allowance",
            "content": "The general housing allowance is meant for low-income households.",
            "engines": ["duckduckgo"],
        },
        {
            "url": "https://elsewhere.test/blog",
            "title": "A blog",
            "content": "Opinions",
            "engine": "bing",
        },
    ],
    "unresponsive_engines": [["google", "timeout"]],
}


def searx_transport(seen: list) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.url.params))
        return httpx.Response(200, json=SEARX_RESULTS)

    return httpx.MockTransport(handler)


class FakeLLM:
    """Answers ``chat_parsed`` from a script, one queue per response model."""

    provider = "fake"
    model = "fake-model"
    raw = None

    def __init__(self, script: dict):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls: list[tuple[type, list]] = []

    def chat_parsed(self, messages, response_format, **kwargs):
        self.calls.append((response_format, messages))
        queue = self.script.get(response_format)
        if not queue:
            raise AssertionError(f"no scripted answer for {response_format.__name__}")
        answer = queue.pop(0)
        return answer(messages) if callable(answer) else answer


CONFIG = {"provider": "openai", "model": "fake-model", "api_key": "x"}


def researcher(mode="searxng", llm=None, native=None, seen=None, **kwargs):
    return WebResearcher(
        CONFIG
        if mode != "claude"
        else {"provider": "anthropic", "model": "claude-test", "api_key": "x"},
        mode=mode,
        llm=llm,
        native_client=native,
        searxng_client=SearXNGClient(
            "http://searx.test", transport=searx_transport(seen if seen is not None else [])
        )
        if mode == "searxng"
        else None,
        scraper_options={
            "allow_private_networks": True,
            "delay_seconds": 0,
            "respect_robots": False,
            "transport": page_transport(),
        },
        **kwargs,
    )


def writer_from_verified(messages):
    text = messages[-1]["content"]
    ids = [int(line.split(".")[0]) for line in text.splitlines() if line[:1].isdigit()]
    return WrittenDocument(
        title="Housing allowance",
        summary="Low-income households can get it.",
        findings=[
            WrittenFinding(statement="It is for low-income households.", evidence=ids[:1]),
            WrittenFinding(statement="Invented with no quote.", evidence=[999]),
        ],
        not_answered=["Exact amounts per city"],
    )


# ------------------------------------------------------------------ request


def test_request_normalizes_domains_and_adds_url_hosts():
    req = ResearchRequest(
        instructions="Who can get the allowance?",
        domains=["https://www.Agency.test/path", "agency.test"],
        urls=["https://other.test/page"],
        country="fi",
    )
    assert req.domains == ["agency.test", "other.test"]
    assert req.country == "FI"


def test_request_needs_a_scope():
    with pytest.raises(ValidationError):
        ResearchRequest(instructions="Anything at all")
    assert ResearchRequest(instructions="Anything at all", allow_any_domain=True).domains == []


@pytest.mark.parametrize("bad", [{"domains": ["not a domain"]}, {"country": "FIN"}])
def test_request_refuses_bad_values(bad):
    with pytest.raises(ValidationError):
        ResearchRequest(instructions="Question here", **{"domains": ["a.test"], **bad})


# ------------------------------------------------------------------ quote check

PAGE_TEXT = "Intro.\n\nThe amount is 80 % of the “reasonable” housing costs—not more.\n\nEnd."


@pytest.mark.parametrize(
    "quote",
    [
        "The amount is 80 % of the “reasonable” housing costs",
        'the amount is 80% of the "reasonable" housing costs - not more',
        "The amount is 80 %\nof the reasonable housing costs",
    ],
)
def test_quote_found_despite_spacing_case_and_typography(quote):
    match = find_quote(IndexedPage.of(PAGE_TEXT), quote)
    assert match is not None
    assert match.context.startswith("The amount is 80 %")
    assert "Intro" not in match.context


@pytest.mark.parametrize("quote", ["The amount is 90 % of the costs", "amount is", ""])
def test_paraphrase_or_short_quote_is_not_found(quote):
    assert find_quote(IndexedPage.of(PAGE_TEXT), quote) is None


# ------------------------------------------------------------------ searxng mode


def test_searxng_loop_verifies_quotes_and_refuses_off_site_reads():
    seen: list = []
    llm = FakeLLM(
        {
            NextStep: [
                NextStep(reasoning="start", action="search", query="housing allowance"),
                NextStep(
                    reasoning="read",
                    action="read",
                    urls=["https://elsewhere.test/blog", "https://www.agency.test/allowance"],
                ),
                NextStep(reasoning="done", action="finish"),
            ],
            PageNotes: [
                PageNotes(
                    facts=[
                        PageFact(
                            statement="For low-income households.",
                            quote=(
                                "The general housing allowance is meant for low-income households."
                            ),
                        ),
                        PageFact(statement="Paid weekly.", quote="It is paid every week in cash."),
                    ]
                )
            ],
            Grounding: [Grounding(passage=None)],
            WrittenDocument: [writer_from_verified],
        }
    )
    req = ResearchRequest(
        instructions="Who can get the housing allowance?", domains=["agency.test"], max_searches=2
    )
    result = researcher(llm=llm, seen=seen).run(req)

    assert seen and seen[0]["q"] == "housing allowance site:agency.test"
    assert seen[0]["format"] == "json"
    assert result.queries == ["housing allowance"]
    assert [s.url for s in result.sources] == ["https://www.agency.test/allowance"]
    statuses = {e.claim: e.status for e in result.evidence}
    assert statuses == {"For low-income households.": "verified", "Paid weekly.": "not_found"}
    assert [f.statement for f in result.findings] == ["It is for low-income households."]
    assert any("without a verified quote" in w for w in result.warnings)
    assert any("google" in w for w in result.warnings)
    md = result.to_markdown()
    assert '> "The general housing allowance is meant for low-income households." [1]' in md
    assert "## Not verified" in md and "Paid weekly." in md
    assert "https://www.agency.test/allowance" in md


def test_searxng_counts_each_site_query_against_the_run_budget():
    seen = []
    llm = FakeLLM(
        {
            NextStep: [
                NextStep(reasoning="start", action="search", query="housing"),
                NextStep(reasoning="again", action="search", query="allowance"),
                NextStep(reasoning="done", action="finish"),
            ]
        }
    )
    req = ResearchRequest(
        instructions="Who can apply?", domains=["agency.test", "a.test", "b.test"], max_searches=2
    )
    result = researcher(llm=llm, seen=seen).run(req)
    assert len(seen) == result.usage["web_search_calls"] == 2


def test_searxng_loop_reads_given_urls_and_stops_at_budget():
    llm = FakeLLM(
        {
            NextStep: [NextStep(reasoning="x", action="search", query="q")] * 10,
            PageNotes: [PageNotes(facts=[])],
            WrittenDocument: [],
        }
    )
    req = ResearchRequest(
        instructions="How to apply?",
        urls=["https://www.agency.test/apply"],
        max_searches=1,
        max_sources=1,
    )
    result = researcher(llm=llm).run(req)
    assert result.queries == ["q"]
    assert result.findings == []
    assert result.not_answered == ["How to apply?"]


# ------------------------------------------------------------------ openai mode

OPENAI_RESPONSE = {
    "output": [
        {
            "type": "web_search_call",
            "action": {
                "type": "search",
                "query": "housing allowance",
                "sources": [{"type": "url", "url": "https://www.agency.test/allowance"}],
            },
        },
        {
            "type": "message",
            "content": [
                {
                    "type": "output_text",
                    "text": (
                        'FACT: Students can get it. | QUOTE: "Students living in rented '
                        'accommodation can also get it." | URL: '
                        "https://www.agency.test/allowance?utm_source=openai\n"
                        'FACT: Off site. | QUOTE: "Something said elsewhere today." | URL: '
                        "https://elsewhere.test/x\n"
                        "Summary: students qualify."
                    ),
                    "annotations": [
                        {"type": "url_citation", "url": "https://www.agency.test/allowance"}
                    ],
                }
            ],
        },
    ],
    "usage": {"input_tokens": 100, "output_tokens": 50},
}


def test_openai_tools_carry_domains_and_location():
    req = ResearchRequest(instructions="Question?", domains=["agency.test"], country="FI")
    (tool,) = openai_tools(req)
    assert tool["filters"] == {"allowed_domains": ["agency.test"]}
    assert tool["user_location"] == {"type": "approximate", "country": "FI"}


def test_openai_response_parsing_drops_off_site_claims():
    req = ResearchRequest(instructions="Question?", domains=["agency.test"])
    found = parse_response(OPENAI_RESPONSE, req)
    assert found.queries == ["housing allowance"]
    assert [c.url for c in found.claims] == ["https://www.agency.test/allowance"]
    assert any("elsewhere.test" in w for w in found.warnings)
    assert found.usage["web_search_calls"] == 1


def test_fact_lines_accept_markdown_links_and_curly_quotes():
    (claim,) = parse_fact_lines(
        "1. **FACT:** A thing. | QUOTE: “A quoted sentence here.” | URL: [x](https://a.test/p)"
    )
    assert claim.url == "https://a.test/p"
    assert claim.quote == "A quoted sentence here."


def test_openai_mode_end_to_end_with_recorded_answer():
    calls = []
    native = SimpleNamespace(
        responses=SimpleNamespace(create=lambda **kw: calls.append(kw) or OPENAI_RESPONSE)
    )
    llm = FakeLLM({WrittenDocument: [writer_from_verified]})
    req = ResearchRequest(instructions="Can students get it?", domains=["agency.test"])
    result = researcher("openai", llm=llm, native=native).run(req)
    assert calls[0]["max_tool_calls"] == req.max_searches
    assert calls[0]["tools"][0]["type"] == "web_search"
    assert calls[0]["include"] == ["web_search_call.action.sources"]
    assert result.evidence[0].status == "verified"
    assert result.draft_answer.startswith("FACT:")
    assert result.findings


# ------------------------------------------------------------------ claude mode


def claude_message(content, stop="end_turn", container=None):
    return {
        "content": content,
        "stop_reason": stop,
        "container": container,
        "usage": {
            "input_tokens": 10,
            "output_tokens": 5,
            "server_tool_use": {"web_search_requests": 1},
        },
    }


PAUSED = claude_message(
    [
        {"type": "server_tool_use", "name": "web_search", "input": {"query": "asumistuki"}},
        {
            "type": "web_search_tool_result",
            "content": [{"type": "web_search_result", "url": "https://www.agency.test/apply"}],
        },
    ],
    stop="pause_turn",
    container={"id": "cont_1"},
)
DONE = claude_message(
    [
        {
            "type": "text",
            "text": "You can apply online at any time.",
            "citations": [
                {
                    "type": "web_search_result_location",
                    "url": "https://www.agency.test/apply",
                    "cited_text": "You can apply for the allowance online in the e-service",
                }
            ],
        },
        {
            "type": "web_search_tool_result",
            "content": {"type": "web_search_tool_result_error", "error_code": "max_uses_exceeded"},
        },
    ]
)


def test_claude_tools_by_platform():
    req = ResearchRequest(instructions="Question?", domains=["agency.test"])
    api = claude_tools(req, "anthropic", use_web_fetch=True)
    foundry = claude_tools(req, "anthropic_foundry", use_web_fetch=False)
    assert [t["type"] for t in api] == ["web_search_20260318", "web_fetch_20260318"]
    assert api[0]["allowed_domains"] == ["agency.test"]
    assert [t["type"] for t in foundry] == ["web_search_20250305"]


def test_claude_parsing_reads_citations_and_errors():
    req = ResearchRequest(instructions="Question?", domains=["agency.test"])
    found = parse_messages([PAUSED, DONE], req)
    assert found.queries == ["asumistuki"]
    assert found.claims[0].quote.startswith("You can apply")
    assert any("max_uses_exceeded" in w for w in found.warnings)
    assert found.usage["web_search_requests"] == 2


def test_claude_mode_resumes_paused_turn_with_container():
    calls = []
    answers = iter([PAUSED, DONE])
    native = SimpleNamespace(
        messages=SimpleNamespace(create=lambda **kw: calls.append(kw) or next(answers))
    )
    llm = FakeLLM({WrittenDocument: [writer_from_verified]})
    req = ResearchRequest(instructions="How to apply?", domains=["agency.test"])
    result = researcher("claude", llm=llm, native=native).run(req)
    assert len(calls) == 2
    assert calls[0]["tools"][0]["max_uses"] == req.max_searches
    assert calls[1]["tools"][0]["max_uses"] == req.max_searches - 1
    assert calls[1]["container"] == "cont_1"
    assert calls[1]["messages"][-1]["role"] == "assistant"
    assert result.evidence[0].status == "verified"
    assert result.sources[0].title == "How to apply"


def test_claude_stops_when_paused_without_a_remaining_tool_budget():
    calls = []
    native = SimpleNamespace(
        messages=SimpleNamespace(create=lambda **kw: calls.append(kw) or PAUSED)
    )
    req = ResearchRequest(instructions="How to apply?", domains=["agency.test"], max_searches=1)
    result = researcher("claude", native=native, use_web_fetch=False).run(req)
    assert len(calls) == 1
    assert any("tool budget" in w for w in result.warnings)


def test_modes_check_their_provider():
    with pytest.raises(ValueError):
        WebResearcher({"provider": "anthropic", "model": "m", "api_key": "x"}, mode="openai")
    with pytest.raises(ValueError):
        WebResearcher(CONFIG, mode="claude")


# ------------------------------------------------------------------ output


def test_save_load_and_report_writer_sources(tmp_path):
    llm = FakeLLM({WrittenDocument: [writer_from_verified]})
    native = SimpleNamespace(responses=SimpleNamespace(create=lambda **kw: OPENAI_RESPONSE))
    req = ResearchRequest(instructions="Can students get it?", domains=["agency.test"])
    result = researcher("openai", llm=llm, native=native).run(req)

    path = result.save(tmp_path / "r.json")
    assert WebResearchResult.load(path) == result

    files = result.save_sources(tmp_path / "web")
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    assert "Source: https://www.agency.test/allowance" in text
    assert "Students living in rented accommodation can also get it." in text
    manifest = json.loads((tmp_path / "web" / "web_sources.json").read_text(encoding="utf-8"))
    assert manifest["sources"][0]["file"] == files[0].name
    model_text = result.to_model_text()
    assert "Students living in rented accommodation can also get it." in model_text
    assert "Off site" not in model_text


def test_unverified_claims_never_reach_report_writer_sources(tmp_path):
    llm = FakeLLM(
        {
            NextStep: [
                NextStep(reasoning="s", action="search", query="q"),
                NextStep(reasoning="r", action="read", urls=["https://www.agency.test/allowance"]),
                NextStep(reasoning="f", action="finish"),
            ],
            PageNotes: [
                PageNotes(
                    facts=[PageFact(statement="Weekly.", quote="Paid every week in cash to all.")]
                )
            ],
            Grounding: [Grounding(passage="This passage is not on the page at all.")],
            WrittenDocument: [],
        }
    )
    req = ResearchRequest(instructions="How often is it paid?", domains=["agency.test"])
    result = researcher(llm=llm).run(req)
    assert result.evidence[0].status == "not_found"
    assert result.save_sources(tmp_path) == []


def test_cited_pdf_is_read_and_its_quote_verified():
    response = {
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": (
                            'FACT: Owners cannot get it. | QUOTE: "You cannot get the allowance '
                            'if you own your home." | URL: https://www.agency.test/guide.pdf'
                        ),
                        "annotations": [],
                    }
                ],
            }
        ]
    }
    native = SimpleNamespace(responses=SimpleNamespace(create=lambda **kw: response))
    llm = FakeLLM({WrittenDocument: [writer_from_verified]})
    req = ResearchRequest(instructions="Can owners get it?", domains=["agency.test"])
    result = researcher("openai", llm=llm, native=native).run(req)
    assert result.sources[0].available
    assert result.evidence[0].status == "verified"


def test_cited_pages_over_the_limit_are_listed_not_dropped():
    lines = "\n".join(
        f'FACT: Fact {i}. | QUOTE: "Some words quoted here {i}." | URL: https://www.agency.test/p{i}'
        for i in range(3)
    )
    response = {
        "output": [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": lines, "annotations": []}],
            }
        ]
    }
    native = SimpleNamespace(responses=SimpleNamespace(create=lambda **kw: response))
    llm = FakeLLM({WrittenDocument: []})
    req = ResearchRequest(instructions="Anything?", domains=["agency.test"], max_sources=1)
    result = researcher("openai", llm=llm, native=native, grounding=False).run(req)
    assert [s.available for s in result.sources] == [False, False, False]
    assert result.sources[2].error == "over the max_sources limit"
    assert len(result.unverified_evidence()) == 3


def test_claude_narration_does_not_swallow_the_first_fact():
    req = ResearchRequest(instructions="Question?", domains=["agency.test"])
    message = claude_message(
        [
            {
                "type": "text",
                "text": "Let me fetch the page.FACT: A fact. | QUOTE: ",
            },
            {
                "type": "text",
                "text": '"A sentence copied from the page." | URL: https://www.agency.test/apply',
            },
        ]
    )
    found = parse_messages([message], req)
    assert [c.statement for c in found.claims] == ["A fact."]


def test_quotes_show_markdown_links_as_text():
    from gaik.software_components.web_research.models import _plain

    assert _plain("apply [on a form](https://a.test/x#y) or online") == "apply on a form or online"


def test_source_document_holds_only_verified_findings(tmp_path):
    llm = FakeLLM({WrittenDocument: [writer_from_verified]})
    native = SimpleNamespace(responses=SimpleNamespace(create=lambda **kw: OPENAI_RESPONSE))
    req = ResearchRequest(instructions="Can students get it?", domains=["agency.test"])
    result = researcher("openai", llm=llm, native=native).run(req)
    doc = result.to_source_document()
    assert doc.startswith("# Web research: Housing allowance")
    assert '> "Students living in rented accommodation can also get it." [1]' in doc
    assert "[1] Housing allowance. https://www.agency.test/allowance" in doc
    assert "Invented with no quote" not in doc and "FACT:" not in doc
    path = result.save_source_document(tmp_path)
    assert path.name == "web_research_housing_allowance.md"


def test_many_domains_are_searched_in_site_groups():
    from gaik.software_components.web_research.agent_loop import _site_queries

    assert _site_queries("radon", ["a.fi", "b.fi"]) == ["radon site:a.fi", "radon site:b.fi"]
    queries = _site_queries("radon", ["a.fi", "b.fi", "c.fi", "d.fi", "e.fi"])
    assert queries == [
        "radon (site:a.fi OR site:b.fi OR site:c.fi OR site:d.fi)",
        "radon (site:e.fi)",
    ]
    assert _site_queries("radon site:x.fi", ["a.fi"]) == ["radon site:x.fi"]
    assert _site_queries("radon", []) == ["radon"]


def test_a_word_hyphenated_at_a_line_end_still_matches():
    from gaik.software_components.web_research.verify import IndexedPage, find_quote

    page = IndexedPage.of("Ilma virtaa ryö-\nmintätilaan ulkoa, ja tila kuivuu.")
    match = find_quote(page, "Ilma virtaa ryömintätilaan ulkoa")
    assert match is not None
    assert "ryö-\nmintätilaan" in match.excerpt
    assert find_quote(IndexedPage.of("a well-known risk here"), "a well-known risk") is not None


def test_page_anchors_of_one_file_make_one_source():
    lines = "\n".join(
        f'FACT: Fact {i}. | QUOTE: "Some words quoted here {i}." '
        f"| URL: https://www.agency.test/guide.pdf#page={i}"
        for i in range(3)
    )
    response = {
        "output": [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": lines, "annotations": []}],
            }
        ]
    }
    native = SimpleNamespace(responses=SimpleNamespace(create=lambda **kw: response))
    llm = FakeLLM({WrittenDocument: []})
    req = ResearchRequest(instructions="Anything?", domains=["agency.test"], max_sources=1)
    result = researcher("openai", llm=llm, native=native, grounding=False).run(req)
    assert [s.url for s in result.sources] == ["https://www.agency.test/guide.pdf"]


def test_researcher_closes_owned_searxng_client_only():
    closed: list[str] = []
    with WebResearcher(CONFIG, mode="searxng", searxng_url="http://searx.test") as owned:
        orig_close = owned._searxng.close
        owned._searxng.close = lambda: (closed.append("owned"), orig_close())
    assert closed == ["owned"]

    external = SearXNGClient("http://searx.test")
    orig_ext_close = external.close
    external.close = lambda: (closed.append("external"), orig_ext_close())
    try:
        with WebResearcher(CONFIG, mode="searxng", searxng_client=external):
            pass
        assert closed == ["owned"]
    finally:
        orig_ext_close()


def test_to_docx_does_not_leave_or_overwrite_sibling_markdown(tmp_path, monkeypatch):
    from gaik.software_components import _pandoc

    existing_md = tmp_path / "report.md"
    existing_md.write_text("keep me", encoding="utf-8")
    seen_md: list[str] = []

    def fake_convert(md_path, docx_path):
        seen_md.append(md_path.read_text(encoding="utf-8"))
        docx_path.write_bytes(b"PK")
        return docx_path

    monkeypatch.setattr(_pandoc, "markdown_file_to_docx", fake_convert)
    res = WebResearchResult(
        title="Housing allowance",
        request=ResearchRequest(instructions="Who can get it?", domains=["agency.test"]),
        mode="openai",
        model="m",
        provider="openai",
    )
    out = res.to_docx(tmp_path / "report.docx")
    assert out == tmp_path / "report.docx" and out.is_file()
    assert existing_md.read_text(encoding="utf-8") == "keep me"
    assert seen_md and seen_md[0].startswith("# Housing allowance")
