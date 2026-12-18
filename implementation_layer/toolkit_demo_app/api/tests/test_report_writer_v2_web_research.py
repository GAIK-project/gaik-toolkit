"""Report Writer v2's optional web search: it runs with the normalize stage and adds one
normalized source document; the examples carry ready-to-run settings.

A fake ReportWriter and a fake WebResearcher stand in for gaik's, so no test searches the
web or calls a model.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from api.routers import report_writer_v2 as route
from fastapi import FastAPI
from fastapi.testclient import TestClient
from gaik.software_modules.report_writer import ReportSpec

pytest.importorskip("gaik.software_components.web_research")
import gaik.software_components.web_research as web_research  # noqa: E402
from gaik.software_components.source_normalizer import NormalizedSources  # noqa: E402

CONFIG = {"provider": "fake", "model": "fake-model"}
SPEC = {
    "title": "Demo report",
    "sections": [{"id": "summary", "title": "Summary"}],
    "sources": {"primary": ["notes.txt"]},
}
SOURCES = [("notes.txt", b"Meeting notes")]
WEB = {"instructions": "Who can get the housing allowance?", "domains": ["kela.fi"]}
CALLS: list[dict] = []


class FakeWriter:
    def __init__(self, config):
        assert config is CONFIG

    def normalize(self, spec, workspace: Path, *, progress_callback):
        progress_callback("Normalizing notes.txt (1/1)")
        sources = NormalizedSources.from_texts({"notes.txt": "Meeting notes"}, "primary")
        sources.save(workspace / "normalized")
        return SimpleNamespace(
            usage={"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}
        )

    def curate(self, spec, workspace: Path, *, progress_callback):
        raise AssertionError("not called")


class FakeResult:
    findings = [object(), object()]
    sources = [object()]
    usage = {
        "input_tokens": 4,
        "output_tokens": 2,
        "web_search_calls": 1,
        "llm_prompt_tokens": 6,
        "llm_completion_tokens": 4,
        "llm_total_tokens": 10,
    }

    def source_document_name(self):
        return "web_research_housing.md"

    def to_source_document(self):
        return "# Web research: Housing\n"


class FakeResearcher:
    def __init__(self, config, **kwargs):
        CALLS.append({"config": config, **kwargs})

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        CALLS.append({"closed": True})

    def run(self, request, on_event):
        CALLS.append({"request": request})
        on_event("search", "housing allowance")
        on_event("verify", "ignored")
        return FakeResult()


@pytest.fixture
def client(monkeypatch):
    CALLS.clear()
    for name in ("WEB_RESEARCH_MODE", "SEARXNG_URL", "WEB_RESEARCH_ALLOWED_DOMAINS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(route, "_gaik", lambda: (FakeWriter, ReportSpec))
    monkeypatch.setattr(route, "get_api_config", lambda: CONFIG)
    monkeypatch.setattr(web_research, "WebResearcher", FakeResearcher)
    app = FastAPI()
    app.include_router(route.router, prefix="/report-writer-v2")
    return TestClient(app)


def _run(client, web=WEB, stage="normalize", artifacts=None):
    data = {"stage": stage, "spec": json.dumps(SPEC)}
    if web is not None:
        data["web_research"] = web if isinstance(web, str) else json.dumps(web)
    uploads = [("files", f) for f in SOURCES] if stage == "normalize" else []
    return client.post(
        "/report-writer-v2/run",
        data=data,
        files=[
            ("artifacts", ("artifacts.json", json.dumps(artifacts or {}).encode())),
            *uploads,
        ],
    )


def _events(response):
    assert response.status_code == 200, response.text
    out = []
    for block in response.text.split("\n\n"):
        if block.startswith("event: "):
            head, data = block.split("\n", 1)
            out.append((head.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return out


def test_off_by_default(client):
    assert client.get("/report-writer-v2/web-research").json()["enabled"] is False
    response = _run(client)
    assert response.status_code == 503
    assert not CALLS


def test_normalize_without_web_search_searches_nothing(client, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    for web in (None, ""):
        kind, result = _events(_run(client, web=web))[-1]
        assert kind == "result"
        assert [k for k in result["artifacts"] if k.endswith(".md")] == ["normalized/01_notes.md"]
    assert not CALLS


def test_web_search_adds_a_normalized_source(client, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    settings = client.get("/report-writer-v2/web-research").json()
    assert settings["enabled"] is True and settings["mode"] == "searxng"

    events = _events(_run(client))
    messages = [e[1]["message"] for e in events if e[0] == "progress"]
    assert messages[:3] == [
        "Normalizing notes.txt (1/1)",
        "Web search: kela.fi",
        "Searching housing allowance",
    ]
    assert "saved as web_research_housing.md" in messages[-1]
    kind, result = events[-1]
    assert kind == "result"
    artifacts = result["artifacts"]
    assert artifacts["normalized/02_web_research_housing.md"] == "# Web research: Housing\n"
    manifest = json.loads(artifacts["normalized/sources.json"])
    assert manifest[1] == {
        "id": "02_web_research_housing",
        "file": "web_research_housing.md",
        "source_class": "secondary",
        "source_type": "web",
        "tool": "WebResearcher (searxng)",
    }
    assert result["usage"] == {
        "prompt_tokens": 13,
        "completion_tokens": 8,
        "total_tokens": 21,
        "web_search_calls": 1,
    }
    assert CALLS[0]["config"] is CONFIG and CALLS[0]["mode"] == "searxng"
    assert CALLS[0]["searxng_url"] == "http://searxng:8080"
    assert CALLS[-1] == {"closed": True}
    request = CALLS[1]["request"]
    assert request.domains == ["kela.fi"] and request.max_searches == 4


@pytest.mark.parametrize(
    "web",
    [
        {"instructions": "Who can get it?", "domains": []},
        {"instructions": "short", "domains": ["kela.fi"]},
        {"instructions": "Who can get the housing allowance?", "domains": ["not a domain"]},
        "not json",
    ],
)
def test_needs_domains_and_instructions(client, monkeypatch, web):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    response = _run(client, web=web)
    assert response.status_code == 400
    assert not CALLS


def test_web_search_runs_only_with_normalize(client, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    response = _run(client, stage="curate")
    assert response.status_code == 400 and "normalize" in response.json()["detail"]


def test_allowed_domains_bound_what_users_search(client, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    monkeypatch.setenv("WEB_RESEARCH_ALLOWED_DOMAINS", "kela.fi, stat.fi")
    assert _run(client, web={**WEB, "domains": ["www.kela.fi"]}).status_code == 200
    refused = _run(client, web={**WEB, "domains": ["example.com"]})
    assert refused.status_code == 400
    assert refused.json()["detail"] == (
        "These domains cannot be searched in this demo: example.com. Allowed: kela.fi, stat.fi"
    )


def test_native_mode_only_when_chosen(client, monkeypatch):
    monkeypatch.setenv("WEB_RESEARCH_MODE", "claude")
    assert client.get("/report-writer-v2/web-research").json()["mode"] == "claude"
    monkeypatch.setenv("WEB_RESEARCH_MODE", "bing")
    assert client.get("/report-writer-v2/web-research").json()["enabled"] is False


def test_disabled_when_gaik_lacks_web_research(client, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    monkeypatch.setattr(route, "_web_research_installed", lambda: False)
    assert client.get("/report-writer-v2/web-research").json()["enabled"] is False


def test_no_verified_results_adds_no_source_but_counts_usage(client, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    monkeypatch.setattr(FakeResult, "findings", [])
    events = _events(_run(client))
    kind, result = events[-1]
    assert kind == "result"
    assert len(json.loads(result["artifacts"]["normalized/sources.json"])) == 1
    assert result["usage"]["total_tokens"] == 21
    assert any("no verified results" in data["message"] for k, data in events if k == "progress")


def test_a_failing_search_fails_the_stage(client, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")

    class Failing(FakeResearcher):
        def run(self, request, on_event):
            raise ValueError("SearXNG at http://searxng:8080 could not be reached")

    monkeypatch.setattr(web_research, "WebResearcher", Failing)
    events = _events(_run(client))
    assert events[-1][0] == "error"


def test_both_examples_carry_a_ready_web_search(client):
    examples = client.get("/report-writer-v2/examples").json()["examples"]
    assert {e["id"] for e in examples} >= {"house_condition_assessment", "project_meeting"}
    for example in examples:
        web = example["web_research"]
        assert web is not None, example["id"]
        assert len(web["instructions"]) >= 10 and web["domains"]


def test_a_language_name_is_sent_as_its_code(client, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    assert _events(_run(client, web={**WEB, "output_language": "English"}))[-1][0] == "result"
    assert CALLS[1]["request"].output_language == "en"


def test_the_examples_web_searches_are_valid_requests(client):
    from gaik.software_components.web_research import ResearchRequest

    for example in client.get("/report-writer-v2/examples").json()["examples"]:
        ResearchRequest(**example["web_research"])


def test_the_user_picks_the_web_documents_class_and_search_language(client, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    web = {**WEB, "source_class": "primary", "search_language": "Finnish"}
    result = _events(_run(client, web=web))[-1][1]
    assert (
        json.loads(result["artifacts"]["normalized/sources.json"])[1]["source_class"] == "primary"
    )
    assert CALLS[1]["request"].search_language == "fi"
    assert _run(client, web={**WEB, "source_class": "tertiary"}).status_code == 400
