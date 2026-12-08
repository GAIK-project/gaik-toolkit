"""LiteLLM sends a plain Claude name what gaik's Claude connector sends."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import Annotated

import httpx
import pytest
from pydantic import BaseModel, Field, ValidationError

pytest.importorskip("litellm")

from gaik.software_components.llm import litellm_provider  # noqa: E402
from gaik.software_components.llm.base import FIT_TO_BOUNDS  # noqa: E402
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


# --- Structured answers -------------------------------------------------------


class Verdict(BaseModel):
    """A verdict and why."""

    reasoning: Annotated[str, FIT_TO_BOUNDS] = Field(max_length=10)
    score: Annotated[float, FIT_TO_BOUNDS] = Field(ge=0, le=1)
    label: str = Field(max_length=4)


def answering(monkeypatch, *replies, finish="stop"):
    """litellm.completion answers each call with the next reply's JSON text."""
    seen: list[dict] = []
    queue = list(replies)

    def completion(**kwargs):
        seen.append(kwargs)
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return SimpleNamespace(
            model=kwargs["model"],
            usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish)],
        )

    monkeypatch.setattr(litellm_provider.litellm, "completion", completion)
    return seen


def test_claude_gets_the_strict_schema_with_its_bounds_in_words(monkeypatch):
    seen = answering(monkeypatch, {"reasoning": "ok", "score": 0.5, "label": "yes"})

    result = claude().chat_parsed(USER, response_format=Verdict)

    assert result == Verdict(reasoning="ok", score=0.5, label="yes")
    sent = seen[0]["response_format"]["json_schema"]
    assert sent["strict"] is True and sent["name"] == "Verdict"
    reasoning = sent["schema"]["properties"]["reasoning"]
    assert "maxLength" not in reasoning
    assert "At most 10 characters." in reasoning["description"]
    assert sent["schema"]["additionalProperties"] is False
    assert seen[0]["max_tokens"] == 16000


def test_an_answer_breaking_only_a_dropped_bound_on_a_marked_field_is_fitted(monkeypatch, caplog):
    answering(monkeypatch, {"reasoning": "x" * 25, "score": 1.4, "label": "yes"})

    with caplog.at_level(logging.WARNING):
        result = claude().chat_parsed(USER, response_format=Verdict)

    assert result.reasoning == "x" * 10 and result.score == 1
    assert "fitted to them: reasoning, score" in caplog.text


def test_a_callers_field_is_never_fitted(monkeypatch):
    answering(monkeypatch, {"reasoning": "ok", "score": 0.5, "label": "toolong"})

    with pytest.raises(ValidationError):
        claude().chat_parsed(USER, response_format=Verdict)


def test_a_cut_off_answer_is_an_error(monkeypatch):
    answering(monkeypatch, '{"reasoning": "o', finish="length")

    with pytest.raises(ValueError, match="cut off at the output limit"):
        claude().chat_parsed(USER, response_format=Verdict)


def test_an_answer_that_is_not_json_names_the_schema(monkeypatch):
    answering(monkeypatch, "")

    with pytest.raises(ValueError, match="did not answer with 'Verdict'"):
        claude().chat_parsed(USER, response_format=Verdict)


def _bad_request(message):
    return litellm_provider.litellm.BadRequestError(
        message=message, model="claude-opus-5-5", llm_provider="anthropic"
    )


def test_a_schema_refused_in_strict_form_is_sent_as_it_is_once(monkeypatch):
    seen = answering(
        monkeypatch,
        _bad_request("output_format.schema: For 'number' type, minimum is not supported"),
        {"reasoning": "ok", "score": 0.5, "label": "yes"},
    )

    claude().chat_parsed(USER, response_format=Verdict)

    retry = seen[1]["response_format"]["json_schema"]
    assert retry["strict"] is False
    assert retry["schema"]["properties"]["reasoning"]["maxLength"] == 10


def test_a_plain_answer_to_the_retry_is_not_fitted(monkeypatch):
    answering(
        monkeypatch,
        _bad_request("strict mode cannot express this schema"),
        {"reasoning": "x" * 25, "score": 0.5, "label": "yes"},
    )

    with pytest.raises(ValidationError):
        claude().chat_parsed(USER, response_format=Verdict)


def test_another_bad_request_is_not_retried(monkeypatch):
    seen = answering(monkeypatch, _bad_request("max_tokens: too large"))

    with pytest.raises(litellm_provider.litellm.BadRequestError):
        claude().chat_parsed(USER, response_format=Verdict)
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("service", "url"),
    [
        ("anthropic", "https://api.anthropic.com/v1/messages"),
        ("azure_ai", "https://res1.services.ai.azure.com/anthropic/v1/messages"),
    ],
)
def test_the_request_litellm_sends_claude(monkeypatch, service, url):
    """Through LiteLLM's own request building, with the HTTP call stubbed."""
    from litellm.llms.custom_httpx.http_handler import HTTPHandler

    sent: dict = {}

    def post(self, url, data=None, json=None, **kwargs):
        import json as json_module

        sent["url"] = url
        sent["body"] = json_module.loads(data) if isinstance(data, str | bytes) else json
        body = {
            "id": "m",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": '{"reasoning": "ok", "score": 1, "label": "y"}'}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 3, "output_tokens": 2},
        }
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setattr(HTTPHandler, "post", post)
    base = {"base_url": "https://res1.services.ai.azure.com"} if service == "azure_ai" else {}

    result = claude(service=service, api_key="k", max_retries=0, **base).chat_parsed(
        USER, response_format=Verdict, reasoning_effort="low", temperature=0
    )

    assert result.label == "y"
    assert sent["url"] == url
    body = sent["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["max_tokens"] == 16000
    assert body["output_config"]["effort"] == "low"
    assert "thinking" not in body and "temperature" not in body
    schema = body.get("output_format", {}).get("schema") or body["tools"][0]["input_schema"]
    assert "maxLength" not in schema["properties"]["reasoning"]


# --- Images -------------------------------------------------------------------


def _png_with_text() -> bytes:
    import io

    from PIL import Image
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text("Comment", "home address: secret street 1")
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), "white").save(buffer, format="PNG", pnginfo=info)
    return buffer.getvalue()


def _image_message(url: str) -> list[dict]:
    return [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Read it"},
                {"type": "image_url", "image_url": {"url": url}},
            ],
        }
    ]


def test_an_image_goes_to_claude_without_its_metadata(calls):
    import base64

    raw = _png_with_text()
    url = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")

    claude().chat(_image_message(url))

    sent = calls[0]["messages"][0]["content"][1]["image_url"]["url"]
    assert sent.startswith("data:image/png;base64,")
    assert b"secret street" in raw
    assert b"secret street" not in base64.b64decode(sent.split(",", 1)[1])


def test_an_image_url_is_refused_and_never_fetched(calls):
    with pytest.raises(ValueError, match="data:image"):
        claude().chat(_image_message("https://example.org/receipt.png"))

    assert calls == []


def test_a_prefixed_model_keeps_litellms_own_image_handling(calls):
    LiteLLMProvider({"model": "anthropic/claude-opus-5-5", "api_key": "k"}).chat(
        _image_message("https://example.org/receipt.png")
    )

    assert calls[0]["messages"][0]["content"][1]["image_url"]["url"].startswith("https://")
