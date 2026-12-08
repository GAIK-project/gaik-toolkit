"""LiteLLM takes a plain model name when ``litellm_provider`` names the service."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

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
