"""Report Writer v2's optional web source: settings, checks and the streamed result.

A fake WebResearcher stands in for gaik's, so no test searches the web or calls a model.
"""

from __future__ import annotations

import json

import pytest
from api.routers import report_writer_v2 as route
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytest.importorskip("gaik.software_components.web_research")
import gaik.software_components.web_research as web_research  # noqa: E402

CONFIG = {"provider": "fake", "model": "fake-model"}
CALLS: list[dict] = []


class FakeResult:
    findings = [object(), object()]
    sources = []
    queries = ["housing allowance"]
    warnings = []
    usage = {"llm_total_tokens": 10}

    def source_document_name(self):
        return "web_research_housing.md"

    def to_source_document(self):
        return "# Web research: Housing\n"

    def verified_evidence(self):
        return [1, 2, 3]

    def unverified_evidence(self):
        return [4]


class FakeResearcher:
    def __init__(self, config, **kwargs):
        CALLS.append({"config": config, **kwargs})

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
    monkeypatch.setattr(route, "get_api_config", lambda: CONFIG)
    monkeypatch.setattr(web_research, "WebResearcher", FakeResearcher)
    app = FastAPI()
    app.include_router(route.router, prefix="/report-writer-v2")
    return TestClient(app)


BODY = {"instructions": "Who can get the housing allowance?", "domains": ["kela.fi"]}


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
    response = client.post("/report-writer-v2/web-research", json=BODY)
    assert response.status_code == 503
    assert not CALLS


def test_searxng_mode_streams_the_source_document(client, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    settings = client.get("/report-writer-v2/web-research").json()
    assert settings["enabled"] is True and settings["mode"] == "searxng"
    events = _events(client.post("/report-writer-v2/web-research", json=BODY))
    assert events[0] == ("progress", {"message": "Searching housing allowance"})
    kind, result = events[-1]
    assert kind == "result"
    assert result["file_name"] == "web_research_housing.md"
    assert result["markdown"].startswith("# Web research")
    assert (result["verified"], result["unverified"], result["findings"]) == (3, 1, 2)
    assert CALLS[0]["config"] is CONFIG and CALLS[0]["mode"] == "searxng"
    assert CALLS[0]["searxng_url"] == "http://searxng:8080"
    request = CALLS[1]["request"]
    assert request.domains == ["kela.fi"] and request.max_searches == 4


@pytest.mark.parametrize(
    "body",
    [
        {"instructions": "Who can get it?", "domains": []},
        {"instructions": "short", "domains": ["kela.fi"]},
        {"instructions": "Who can get the housing allowance?", "domains": ["not a domain"]},
    ],
)
def test_needs_domains_and_instructions(client, monkeypatch, body):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    response = client.post("/report-writer-v2/web-research", json=body)
    assert response.status_code in (400, 422)
    assert not CALLS


def test_allowed_domains_bound_what_users_search(client, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    monkeypatch.setenv("WEB_RESEARCH_ALLOWED_DOMAINS", "kela.fi, stat.fi")
    ok = client.post("/report-writer-v2/web-research", json={**BODY, "domains": ["www.kela.fi"]})
    assert ok.status_code == 200
    refused = client.post(
        "/report-writer-v2/web-research", json={**BODY, "domains": ["example.com"]}
    )
    assert refused.status_code == 400 and "example.com" in refused.json()["detail"]


def test_native_mode_only_when_chosen(client, monkeypatch):
    monkeypatch.setenv("WEB_RESEARCH_MODE", "claude")
    assert client.get("/report-writer-v2/web-research").json()["mode"] == "claude"
    monkeypatch.setenv("WEB_RESEARCH_MODE", "bing")
    assert client.get("/report-writer-v2/web-research").json()["enabled"] is False


def test_a_failing_search_streams_an_error(client, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")

    class Failing(FakeResearcher):
        def run(self, request, on_event):
            raise ValueError("SearXNG at http://searxng:8080 could not be reached")

    monkeypatch.setattr(web_research, "WebResearcher", Failing)
    events = _events(client.post("/report-writer-v2/web-research", json=BODY))
    assert events[-1][0] == "error" and "could not be reached" in events[-1][1]["message"]
