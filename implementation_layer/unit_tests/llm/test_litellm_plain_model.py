"""LiteLLM takes a plain model name when ``litellm_provider`` names the service."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

pytest.importorskip("litellm")

from gaik.software_components.llm import litellm_provider  # noqa: E402
from gaik.software_components.llm.litellm_provider import LiteLLMProvider  # noqa: E402

USER = [{"role": "user", "content": "hi"}]


@pytest.fixture
def calls(monkeypatch):
    seen: list[dict] = []

    def completion(**kwargs):
        seen.append(kwargs)
        return SimpleNamespace(
            model=kwargs["model"],
            usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")],
        )

    monkeypatch.setattr(litellm_provider.litellm, "completion", completion)
    return seen


def test_a_plain_model_goes_to_the_named_service_under_its_own_name(calls):
    provider = LiteLLMProvider({"model": "gemini-test", "litellm_provider": "vertex_ai"})

    provider.chat(USER)

    assert calls[0]["model"] == "gemini-test"
    assert calls[0]["custom_llm_provider"] == "vertex_ai"


def test_a_prefixed_model_names_its_own_service(calls):
    provider = LiteLLMProvider({"model": "gemini-test", "litellm_provider": "vertex_ai"})

    provider.chat(USER, model="azure/gpt-test")

    assert calls[0]["model"] == "azure/gpt-test"
    assert "custom_llm_provider" not in calls[0]


def test_a_prefixed_model_without_litellm_provider_works_as_before(calls):
    LiteLLMProvider({"model": "azure/gpt-test", "api_key": "k"}).chat(USER)

    assert calls[0]["model"] == "azure/gpt-test"
    assert "custom_llm_provider" not in calls[0]


def test_a_plain_model_without_litellm_provider_is_refused():
    with pytest.raises(ValueError, match="litellm_provider"):
        LiteLLMProvider({"model": "gemini-test"})


def test_a_vertex_model_logs_the_host_of_its_location(monkeypatch):
    logged = []
    monkeypatch.setattr(litellm_provider, "log_endpoint", lambda p, h: logged.append((p, h)))

    LiteLLMProvider(
        {"model": "gemini-test", "litellm_provider": "vertex_ai", "vertex_location": "eu"}
    )

    assert logged == [("litellm", "aiplatform.eu.rep.googleapis.com")]


class _Line(BaseModel):
    name: str
    price: float | None = None


class _Receipt(BaseModel):
    lines: list[_Line]


def _parsed_calls(monkeypatch):
    seen: list[dict] = []

    def completion(**kwargs):
        seen.append(kwargs)
        return SimpleNamespace(
            model=kwargs["model"],
            usage=None,
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content='{"lines": [{"name": "tea"}]}'),
                    finish_reason="stop",
                )
            ],
        )

    monkeypatch.setattr(litellm_provider.litellm, "completion", completion)
    return seen


def test_gemini_gets_the_cleaned_schema_gaik_sends_it(monkeypatch):
    seen = _parsed_calls(monkeypatch)
    provider = LiteLLMProvider({"model": "gemini-test", "litellm_provider": "vertex_ai"})

    result = provider.chat_parsed(USER, _Receipt)

    sent = seen[0]["response_format"]
    assert sent["type"] == "json_schema"
    schema = json.dumps(sent["json_schema"]["schema"])
    assert "$defs" not in schema and "$ref" not in schema and '"title"' not in schema
    assert result.lines[0].name == "tea"


def test_other_services_get_the_pydantic_model_as_before(monkeypatch):
    seen = _parsed_calls(monkeypatch)

    LiteLLMProvider({"model": "azure/gpt-test", "api_key": "k"}).chat_parsed(USER, _Receipt)

    assert seen[0]["response_format"] is _Receipt


def _embedding_calls(monkeypatch):
    seen: list[dict] = []

    def embedding(**kwargs):
        seen.append(kwargs)
        return SimpleNamespace(data=[{"index": 0, "embedding": [0.5]}])

    monkeypatch.setattr(litellm_provider.litellm, "embedding", embedding)
    return seen


def test_a_plain_embedding_model_goes_to_the_named_service(monkeypatch):
    seen = _embedding_calls(monkeypatch)
    provider = LiteLLMProvider(
        {
            "model": "gemini-test",
            "litellm_provider": "vertex_ai",
            "embedding_model": "gemini-embedding-001",
        }
    )

    assert provider.embed(["hi"]) == [[0.5]]
    assert seen[0]["model"] == "gemini-embedding-001"
    assert seen[0]["custom_llm_provider"] == "vertex_ai"


def test_a_prefixed_embedding_model_names_its_own_service(monkeypatch):
    seen = _embedding_calls(monkeypatch)
    provider = LiteLLMProvider(
        {
            "model": "gemini-test",
            "litellm_provider": "vertex_ai",
            "embedding_model": "vertex_ai/gemini-embedding-001",
        }
    )

    provider.embed(["hi"])

    assert "custom_llm_provider" not in seen[0]


def test_a_prefixed_gemini_model_keeps_litellms_own_schema_handling(monkeypatch):
    seen = _parsed_calls(monkeypatch)

    LiteLLMProvider({"model": "vertex_ai/gemini-test"}).chat_parsed(USER, _Receipt)

    assert seen[0]["response_format"] is _Receipt


def test_a_non_gemini_model_on_vertex_keeps_litellms_own_schema_handling(monkeypatch):
    seen = _parsed_calls(monkeypatch)
    provider = LiteLLMProvider({"model": "claude-test", "litellm_provider": "vertex_ai"})

    provider.chat_parsed(USER, _Receipt)

    assert seen[0]["response_format"] is _Receipt
