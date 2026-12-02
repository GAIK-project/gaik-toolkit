"""A provider that refuses a request as over its limit or out of capacity is a 503
that names the model, never a 500 or a result (2026-12-02: Gemini 3.8 Flash on
Vertex AI ``eu`` answered every call with 429 RESOURCE_EXHAUSTED)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from api.routers import classifier as classifier_route
from api.utils import model_settings as settings
from api.utils.errors import (
    ProviderTextError,
    component_error,
    error_status,
    is_provider_busy,
)
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

VERTEX_429 = (
    "429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'Resource exhausted. "
    "Please try again later.', 'status': 'RESOURCE_EXHAUSTED'}}"
)
_REQUEST = httpx.Request("POST", "https://provider.test/v1/chat")


def _vertex_429():
    errors = pytest.importorskip("google.genai.errors")
    return errors.ClientError(
        429,
        {"error": {"code": 429, "message": "Resource exhausted.", "status": "RESOURCE_EXHAUSTED"}},
    )


def _openai_429():
    openai = pytest.importorskip("openai")
    return openai.RateLimitError(
        "Rate limit reached", response=httpx.Response(429, request=_REQUEST), body=None
    )


def _anthropic_529():
    anthropic = pytest.importorskip("anthropic")
    return anthropic.APIStatusError(
        "Overloaded", response=httpx.Response(529, request=_REQUEST), body=None
    )


@pytest.mark.parametrize("make", [_vertex_429, _openai_429, _anthropic_529])
def test_the_providers_own_busy_errors_are_known(make):
    exc = make()
    assert is_provider_busy(exc)
    assert error_status(exc) == 503


def test_a_busy_error_is_found_under_what_a_component_raised_from_it():
    try:
        try:
            raise _vertex_429()
        except Exception as inner:
            raise ValueError(f"Extraction failed: {inner}") from inner
    except ValueError as exc:
        wrapped = exc
    assert is_provider_busy(wrapped)
    # The component's own ValueError quotes the provider: the busy message replaces it.
    message = component_error(wrapped)
    assert "RESOURCE_EXHAUSTED" not in message
    assert "over its provider's request limit" in message


def test_other_errors_are_not_busy():
    openai = pytest.importorskip("openai")
    refused = openai.BadRequestError(
        "Bad request", response=httpx.Response(400, request=_REQUEST), body=None
    )

    class CodedError(Exception):
        code = 429  # a status outside a provider SDK's errors is not a model's

    assert not is_provider_busy(refused)
    assert not is_provider_busy(CodedError())
    # A crawled site's or a storage service's 429 is not the model's either.
    site = httpx.HTTPStatusError(
        "Too Many Requests", request=_REQUEST, response=httpx.Response(429, request=_REQUEST)
    )
    assert not is_provider_busy(site)
    assert not is_provider_busy(RuntimeError(VERTEX_429))  # text alone is not read
    # The demo's own 503 keeps its own meaning.
    assert not is_provider_busy(HTTPException(503, "Not configured"))
    assert error_status(RuntimeError("boom")) == 500


@pytest.mark.parametrize(
    "text, status",
    [
        (VERTEX_429, 429),
        ("Error code: 529 - {'type': 'error'}", 529),
        ("503 UNAVAILABLE. {'error': {}}", 503),
        ("Connection error.", None),
        ("Invoice 429 has no total", None),
    ],
)
def test_the_status_an_error_text_begins_with(text, status):
    # What a component kept of a provider's error (gaik's DocumentClassifier).
    error = ProviderTextError(f" {text}")
    assert error.status_code == status
    assert is_provider_busy(error) == (status in {429, 503, 529})


def test_the_message_names_the_picked_server_model_without_the_provider_text():
    chosen = settings.ServerModel("vertex", "gemini-3.8-flash", "Gemini 3.8 Flash", staff=True)
    token = settings._server_model.set(chosen)
    try:
        detail = settings.provider_error_detail(_vertex_429())
    finally:
        settings._server_model.reset(token)
    assert detail.startswith("Gemini 3.8 Flash is over its provider's request limit")
    assert "pick another model" in detail and "error id" in detail
    assert "RESOURCE_EXHAUSTED" not in detail


def test_on_the_users_own_key_the_message_points_at_their_quota():
    token = settings._settings.set(settings.RequestModelSettings("openai", "m", "user-key-123"))
    try:
        detail = settings.provider_error_detail(_openai_429())
    finally:
        settings._settings.reset(token)
    assert detail.startswith("Your model provider refused the request")
    assert "user-key-123" not in detail


def test_a_routes_500_from_a_busy_provider_goes_out_as_503():
    from api import main

    @main.app.post("/test-busy-provider")
    async def busy():
        try:
            raise _vertex_429()
        except Exception as exc:
            raise HTTPException(500, settings.provider_error_detail(exc)) from exc

    @main.app.post("/test-busy-unhandled")
    async def unhandled():
        raise _vertex_429()

    @main.app.post("/test-other-500")
    async def other():
        raise HTTPException(500, "Something else")

    client = TestClient(main.app, raise_server_exceptions=False)
    try:
        handled = client.post("/test-busy-provider")
        loose = client.post("/test-busy-unhandled")
        plain = client.post("/test-other-500")
    finally:
        del main.app.router.routes[-3:]
    for response in (handled, loose):
        assert response.status_code == 503
        assert "over its provider's request limit" in response.json()["detail"]
        assert "RESOURCE_EXHAUSTED" not in response.text
    assert plain.status_code == 500 and plain.json() == {"detail": "Something else"}


# --- /classify: gaik's DocumentClassifier answers a failed call as "unknown" -----

_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
    "0000000c4944415408d763f8ffff3f0005fe02fea7d6a5640000000049454e44ae426082"
)


def _classify(monkeypatch, answer: dict):
    class FakeClassifier:
        def __init__(self, config):
            pass

        def classify(self, file_or_dir, classes, parser=None):
            return {Path(file_or_dir).name: answer}

    monkeypatch.setattr(
        "gaik.software_components.doc_classifier.DocumentClassifier", FakeClassifier
    )
    monkeypatch.setattr(classifier_route, "get_api_config", lambda: {"model": "m"})
    app = FastAPI()
    app.include_router(classifier_route.router, prefix="/classify")
    return TestClient(app).post(
        "/classify",
        files={"file": ("scan.png", _PNG, "image/png")},
        data={"classes": "invoice,receipt"},
    )


def test_a_busy_provider_is_no_unknown_class(monkeypatch):
    # What the component returns on a 429, its text cut to 100 characters.
    reasoning = f"Classification error: {VERTEX_429[:100]}"
    response = _classify(
        monkeypatch, {"class": "unknown", "confidence": 0.0, "reasoning": reasoning}
    )
    assert response.status_code == 503
    assert "classification" not in response.json()
    assert "over its provider's request limit" in response.json()["detail"]
    assert "RESOURCE_EXHAUSTED" not in response.text


def test_another_failed_call_is_an_error_with_an_id(monkeypatch):
    answer = {
        "class": "unknown",
        "confidence": 0.0,
        "reasoning": "Classification error: Connection error.",
    }
    response = _classify(monkeypatch, answer)
    assert response.status_code == 500
    assert "error id" in response.json()["detail"]
    assert "Connection error" not in response.text


def test_a_document_the_model_called_unknown_is_still_a_result(monkeypatch):
    answer = {"class": "unknown", "confidence": 0.4, "reasoning": "Fits none of the classes."}
    response = _classify(monkeypatch, answer)
    assert response.status_code == 200
    assert response.json()["classification"] == "unknown"
    assert response.json()["reasoning"] == "Fits none of the classes."
