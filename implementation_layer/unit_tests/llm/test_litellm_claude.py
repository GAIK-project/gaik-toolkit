"""LiteLLM sends a plain Claude name what gaik's Claude connector sends."""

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


def claude(model: str = "claude-opus-5-5", service: str = "anthropic", **config) -> LiteLLMProvider:
    return LiteLLMProvider({"model": model, "litellm_provider": service, **config})


@pytest.mark.parametrize("service", ["anthropic", "azure_ai"])
def test_an_effort_the_model_takes_goes_as_output_config_without_thinking(calls, service):
    claude(service=service).chat(USER, reasoning_effort="high")

    assert calls[0]["output_config"] == {"effort": "high"}
    assert "reasoning_effort" not in calls[0]
    assert "thinking" not in calls[0]


def test_an_effort_the_model_lacks_is_dropped(calls):
    claude("claude-opus-4-5").chat(USER, reasoning_effort="max")
    claude("claude-haiku-4-5").chat(USER, reasoning_effort="low")

    assert all("output_config" not in c and "reasoning_effort" not in c for c in calls)


def test_the_configured_effort_is_sent_as_output_config_too(calls):
    claude(reasoning_effort="medium").chat(USER)

    assert calls[0]["output_config"] == {"effort": "medium"}


def test_sampling_options_are_dropped_where_claude_refuses_them(calls):
    claude("claude-opus-5-5").chat(USER, temperature=0, top_p=0.5)
    claude("claude-sonnet-4-6").chat(USER, temperature=0)

    assert "temperature" not in calls[0] and "top_p" not in calls[0]
    assert calls[1]["temperature"] == 0


def test_the_output_limit_is_the_configs_or_16000_not_litellms_default(calls):
    claude().chat(USER)
    claude(max_tokens=4000).chat(USER)
    claude().chat(USER, max_completion_tokens=300)

    assert [c["max_tokens"] for c in calls] == [16000, 4000, 300]
    assert "max_completion_tokens" not in calls[2]


def test_two_token_limits_are_refused():
    with pytest.raises(ValueError, match="only one token limit"):
        claude().chat(USER, max_tokens=10, max_output_tokens=20)


def test_a_prefixed_claude_model_keeps_litellms_own_handling(calls):
    LiteLLMProvider({"model": "anthropic/claude-opus-5-5", "api_key": "k"}).chat(
        USER, reasoning_effort="high", temperature=0
    )

    assert calls[0]["reasoning_effort"] == "high"
    assert calls[0]["temperature"] == 0
    assert "output_config" not in calls[0] and "max_tokens" not in calls[0]


def test_a_streamed_reply_gets_the_same_options(monkeypatch):
    seen: list[dict] = []

    def completion(**kwargs):
        seen.append(kwargs)
        return iter([])

    monkeypatch.setattr(litellm_provider.litellm, "completion", completion)

    list(claude().chat_stream(USER, reasoning_effort="low", temperature=0))

    assert seen[0]["output_config"] == {"effort": "low"}
    assert "temperature" not in seen[0]
    assert seen[0]["max_tokens"] == 16000
