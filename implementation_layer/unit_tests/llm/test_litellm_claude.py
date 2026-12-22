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


def answering(monkeypatch, *replies, finish="tool_calls", tool=None):
    """litellm.completion answers each call with the next reply as a call of the
    tool it was offered (or of ``tool``); a string reply is plain text."""
    seen: list[dict] = []
    queue = list(replies)

    def completion(**kwargs):
        seen.append(kwargs)
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            message = SimpleNamespace(content=reply, tool_calls=None)
        else:
            name = tool or kwargs["tools"][0]["name"]
            call = SimpleNamespace(function=SimpleNamespace(name=name, arguments=json.dumps(reply)))
            message = SimpleNamespace(content=None, tool_calls=[call])
        return SimpleNamespace(
            model=kwargs["model"],
            usage=None,
            choices=[SimpleNamespace(message=message, finish_reason=finish)],
        )

    monkeypatch.setattr(litellm_provider.litellm, "completion", completion)
    return seen


GOOD = {"reasoning": "ok", "score": 0.5, "label": "yes"}


def test_claude_gets_the_strict_tool_with_its_bounds_in_words(monkeypatch):
    seen = answering(monkeypatch, GOOD)

    result = claude("claude-haiku-5-5").chat_parsed(USER, response_format=Verdict)

    assert result == Verdict(**GOOD)
    tool = seen[0]["tools"][0]
    assert tool["name"] == "Verdict" and tool["strict"] is True
    assert tool["description"] == "A verdict and why."
    reasoning = tool["input_schema"]["properties"]["reasoning"]
    assert "maxLength" not in reasoning
    assert "At most 10 characters." in reasoning["description"]
    assert tool["input_schema"]["additionalProperties"] is False
    assert seen[0]["tool_choice"] == {"type": "function", "function": {"name": "Verdict"}}
    assert "response_format" not in seen[0]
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
    answering(monkeypatch, GOOD, finish="length")

    with pytest.raises(ValueError, match="cut off at the output limit"):
        claude().chat_parsed(USER, response_format=Verdict)


def test_a_reply_without_the_tool_call_names_the_schema(monkeypatch):
    answering(monkeypatch, "Here is my verdict: yes", finish="stop")

    with pytest.raises(ValueError, match="did not answer with 'Verdict'"):
        claude().chat_parsed(USER, response_format=Verdict)


def test_a_call_of_another_tool_is_not_taken(monkeypatch):
    answering(monkeypatch, GOOD, tool="Other")

    with pytest.raises(ValueError, match="did not answer with 'Verdict'"):
        claude().chat_parsed(USER, response_format=Verdict)


def _bad_request(message):
    return litellm_provider.litellm.BadRequestError(
        message=message, model="claude-opus-5-5", llm_provider="anthropic"
    )


def test_a_schema_refused_in_strict_form_is_sent_once_more_as_a_plain_tool(monkeypatch):
    seen = answering(
        monkeypatch,
        _bad_request("tools.0.custom: For 'number' type, minimum is not supported"),
        GOOD,
    )

    claude().chat_parsed(USER, response_format=Verdict)

    retry = seen[1]["tools"][0]
    assert "strict" not in retry
    assert retry["input_schema"]["properties"]["reasoning"]["maxLength"] == 10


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
    "model", ["claude-opus-5-5", "claude-opus-5-6", "claude-sonnet-5-6", "claude-fable-5-2"]
)
@pytest.mark.parametrize(
    ("service", "url"),
    [
        ("anthropic", "https://api.anthropic.com/v1/messages"),
        ("azure_ai", "https://res1.services.ai.azure.com/anthropic/v1/messages"),
    ],
)
def test_the_request_litellm_sends_claude(monkeypatch, service, url, model):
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
            "content": [
                {
                    "type": "tool_use",
                    "id": "t1",
                    "name": "Verdict",
                    "input": {"reasoning": "ok", "score": 1, "label": "y"},
                }
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 3, "output_tokens": 2},
        }
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    for name in ("ANTHROPIC_API_BASE", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setattr(HTTPHandler, "post", post)
    base = {"base_url": "https://res1.services.ai.azure.com"} if service == "azure_ai" else {}
    system = [{"role": "system", "content": "Be brief."}, *USER]

    result = claude(model, service, api_key="k", max_retries=0, **base).chat_parsed(
        system, response_format=Verdict, reasoning_effort="low", temperature=0
    )

    assert result.label == "y"
    assert sent["url"] == url
    body = sent["body"]
    assert body["model"] == model
    assert body["max_tokens"] == 16000
    assert body["output_config"] == {"effort": "low"}
    assert "thinking" not in body and "temperature" not in body
    assert "output_format" not in body
    # These models refuse a forced tool: it is offered and asked for in the system prompt.
    assert body["tool_choice"] == {"type": "auto"}
    assert [part["text"] for part in body["system"]] == [
        "Be brief.",
        "Answer only by calling the Verdict tool.",
    ]
    (tool,) = body["tools"]
    assert tool["name"] == "Verdict" and tool["strict"] is True
    assert "maxLength" not in tool["input_schema"]["properties"]["reasoning"]


def test_an_answer_that_never_matched_the_schema_is_an_error(monkeypatch):
    """Claude 5.6's own stop reason, through LiteLLM's real response mapping. Every
    field here is optional, so Pydantic alone would accept the unfinished input."""
    from litellm.llms.custom_httpx.http_handler import HTTPHandler
    from pydantic import BaseModel

    class Notes(BaseModel):
        summary: str | None = None
        items: list[str] = []

    def answer(stop_reason):
        body = {
            "id": "m",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-5-6",
            "content": [{"type": "tool_use", "id": "t1", "name": "Notes", "input": {}}],
            "stop_reason": stop_reason,
            "usage": {"input_tokens": 3, "output_tokens": 2},
        }
        return lambda self, url, **kwargs: httpx.Response(
            200, json=body, request=httpx.Request("POST", url)
        )

    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    provider = claude("claude-sonnet-5-6", api_key="k", max_retries=0)

    monkeypatch.setattr(HTTPHandler, "post", answer("tool_use"))
    assert provider.chat_parsed(USER, response_format=Notes) == Notes()

    monkeypatch.setattr(HTTPHandler, "post", answer("schema_enforcement_failed"))
    with pytest.raises(ValueError, match="could not produce output matching the schema"):
        provider.chat_parsed(USER, response_format=Notes)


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


# --- Open fields and the plain-tool fallback, through LiteLLM's request building ---


class Open(BaseModel):
    """Labels and a count."""

    extra: dict[str, str]
    n: int


class Tree(BaseModel):
    name: str
    children: list[Tree] = Field(default_factory=list)


def _claude_http(monkeypatch, *replies):
    """Stub LiteLLM's HTTP call: each reply is an (status, body) pair, an error
    status raised as LiteLLM's own HTTP handler raises it."""
    from litellm.llms.custom_httpx import http_handler
    from litellm.llms.custom_httpx.http_handler import HTTPHandler

    bodies: list[dict] = []
    queue = list(replies)

    def post(self, url, data=None, json=None, **kwargs):
        import json as json_module

        bodies.append(json_module.loads(data) if isinstance(data, str | bytes) else json)
        status, body = queue.pop(0)
        request = httpx.Request("POST", url)
        response = httpx.Response(status, json=body, request=request)
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            http_handler._raise_masked_sync_error(error, False)
        return response

    for name in ("ANTHROPIC_API_BASE", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setattr(HTTPHandler, "post", post)
    return bodies


def _tool_use(name, data):
    return 200, {
        "id": "m",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5-5",
        "content": [{"type": "tool_use", "id": "t1", "name": name, "input": data}],
        "stop_reason": "tool_use",
        "usage": {"input_tokens": 3, "output_tokens": 2},
    }


REFUSED = (
    400,
    {
        "type": "error",
        "error": {
            "type": "invalid_request_error",
            "message": "tools.0.custom: Objects with additionalProperties are not supported",
        },
    },
)


@pytest.mark.parametrize("service", ["anthropic", "azure_ai"])
def test_an_open_dict_field_stays_open_and_comes_back_filled(monkeypatch, service):
    bodies = _claude_http(monkeypatch, REFUSED, _tool_use("Open", {"extra": {"a": "b"}, "n": 1}))
    base = {"base_url": "https://res1.services.ai.azure.com"} if service == "azure_ai" else {}

    result = claude("claude-sonnet-5-5", service, api_key="k", max_retries=0, **base).chat_parsed(
        USER, response_format=Open
    )

    assert result.extra == {"a": "b"}
    first, retry = (body["tools"][0] for body in bodies)
    assert first["strict"] is True
    assert first["input_schema"]["properties"]["extra"]["additionalProperties"] == {
        "type": "string"
    }
    assert "strict" not in retry
    assert all("output_format" not in body for body in bodies)


def test_a_recursive_schema_keeps_its_definitions(monkeypatch):
    bodies = _claude_http(monkeypatch, _tool_use("Tree", {"name": "root", "children": []}))

    claude("claude-haiku-5-5", api_key="k", max_retries=0).chat_parsed(USER, response_format=Tree)

    schema = bodies[0]["tools"][0]["input_schema"]
    assert "Tree" in schema["$defs"] or schema["properties"]["children"]["items"] == {"$ref": "#"}
    assert bodies[0]["tool_choice"] == {"type": "tool", "name": "Tree"}


def test_a_model_without_strict_tools_gets_the_plain_tool(monkeypatch):
    bodies = _claude_http(monkeypatch, _tool_use("Open", {"extra": {}, "n": 1}))

    claude("claude-sonnet-4-6", api_key="k", max_retries=0).chat_parsed(USER, response_format=Open)

    (tool,) = bodies[0]["tools"]
    assert "strict" not in tool
    assert bodies[0]["tool_choice"] == {"type": "tool", "name": "Open"}
