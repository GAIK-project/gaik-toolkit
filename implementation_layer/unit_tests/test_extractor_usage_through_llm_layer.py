"""A structured answer through gaik's LLM layer reports its tokens."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import BaseModel

pytest.importorskip("litellm")

from gaik.observability.providers import openai_usage_to_dict  # noqa: E402
from gaik.software_components.extractor.schema import _parse_with  # noqa: E402
from gaik.software_components.llm import create_llm_client, litellm_provider  # noqa: E402


class Name(BaseModel):
    name: str


def _answers(monkeypatch, *replies):
    queue = list(replies)

    def completion(**kwargs):
        text, prompt, completion_tokens = queue.pop(0)
        usage = SimpleNamespace(
            model_dump=lambda: {
                "prompt_tokens": prompt,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt + completion_tokens,
            }
        )
        message = SimpleNamespace(content=text, tool_calls=None)
        return SimpleNamespace(
            model=kwargs["model"],
            usage=usage,
            choices=[SimpleNamespace(message=message, finish_reason="stop")],
        )

    monkeypatch.setattr(litellm_provider.litellm, "completion", completion)


def _client():
    return create_llm_client(
        {"provider": "litellm", "model": "gemini-3-flash", "litellm_provider": "gemini"}
    )


def test_the_tokens_of_one_answer_are_reported(monkeypatch):
    _answers(monkeypatch, ('{"name": "Aino"}', 120, 8))

    resp = _parse_with(
        client=_client(),
        model="gemini-3-flash",
        messages=[{"role": "user", "content": "Name?"}],
        response_format=Name,
    )

    assert resp.choices[0].message.parsed == Name(name="Aino")
    assert openai_usage_to_dict(resp) == {
        "input_tokens": 120,
        "output_tokens": 8,
        "thinking_tokens": 0,
        "total_tokens": 128,
    }


def test_each_answer_reports_only_its_own_tokens(monkeypatch):
    client = _client()
    _answers(monkeypatch, ('{"name": "Aino"}', 100, 5), ('{"name": "Eino"}', 40, 3))
    messages = [{"role": "user", "content": "Name?"}]

    _parse_with(client=client, model="gemini-3-flash", messages=messages, response_format=Name)
    second = _parse_with(
        client=client, model="gemini-3-flash", messages=messages, response_format=Name
    )

    assert openai_usage_to_dict(second)["total_tokens"] == 43


def test_a_count_given_under_both_names_is_counted_once():
    from gaik.software_components.extractor.schema import _usage_object

    usage = _usage_object(
        {"prompt_tokens": 100, "input_tokens": 100, "completion_tokens": 20, "output_tokens": 20}
    )

    assert usage.total_tokens == 120


def test_pricing_takes_an_llm_layer_clients_provider_and_openai_for_the_sdk():
    from gaik.software_components.extractor.schema import _pricing_provider

    assert _pricing_provider(_client()) == "litellm"
    assert _pricing_provider(SimpleNamespace(provider="openai")) == "openai"
    assert _pricing_provider(object()) == "openai"
