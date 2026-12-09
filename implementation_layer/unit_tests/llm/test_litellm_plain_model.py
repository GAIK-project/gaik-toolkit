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


def test_a_vertex_model_litellm_would_move_to_another_region_is_refused(monkeypatch):
    from gaik.software_components.endpoints import EndpointNotAllowedError

    monkeypatch.setitem(
        litellm_provider.litellm.model_cost,
        "vertex_ai/us-only-test",
        {"supported_regions": ["us-central1"]},
    )

    with pytest.raises(EndpointNotAllowedError, match="us-central1"):
        LiteLLMProvider(
            {"model": "us-only-test", "litellm_provider": "vertex_ai", "vertex_location": "eu"}
        )


def test_a_call_time_vertex_model_that_would_move_is_refused(monkeypatch, calls):
    from gaik.software_components.endpoints import EndpointNotAllowedError

    monkeypatch.setitem(
        litellm_provider.litellm.model_cost,
        "vertex_ai/us-only-test",
        {"supported_regions": ["us-central1"]},
    )
    provider = LiteLLMProvider(
        {"model": "gemini-test", "litellm_provider": "vertex_ai", "vertex_location": "eu"}
    )

    with pytest.raises(EndpointNotAllowedError):
        provider.chat(USER, model="vertex_ai/us-only-test")
    assert calls == []


@pytest.mark.parametrize("model", ["gemini-4-argon", "gemini-4-carbon"])
def test_the_demos_gemini_models_stay_in_the_eu(model):
    # LiteLLM's bundled price list gives them no supported_regions that would move them.
    LiteLLMProvider({"model": model, "litellm_provider": "vertex_ai", "vertex_location": "eu"})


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


def test_an_image_goes_to_a_plain_gemini_name_without_its_metadata(calls):
    import base64

    raw = _png_with_text()
    url = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")

    LiteLLMProvider({"model": "gemini-test", "litellm_provider": "vertex_ai"}).chat(
        _image_message(url)
    )

    sent = calls[0]["messages"][0]["content"][1]["image_url"]["url"]
    assert sent.startswith("data:image/png;base64,")
    assert b"secret street" in raw
    assert b"secret street" not in base64.b64decode(sent.split(",", 1)[1])


@pytest.mark.parametrize("service", ["vertex_ai", "gemini"])
def test_an_image_url_for_a_plain_gemini_name_is_refused_and_never_fetched(calls, service):
    provider = LiteLLMProvider({"model": "gemini-test", "litellm_provider": service})

    with pytest.raises(ValueError, match="data:image"):
        provider.chat(_image_message("https://example.org/receipt.png"))

    assert calls == []


def test_a_prefixed_gemini_model_keeps_litellms_own_image_handling(calls):
    LiteLLMProvider({"model": "vertex_ai/gemini-test"}).chat(
        _image_message("https://example.org/receipt.png")
    )

    assert calls[0]["messages"][0]["content"][1]["image_url"]["url"].startswith("https://")


# --- Retries ------------------------------------------------------------------


def _litellm_error(cls, status):
    return cls(message=f"status {status}", model="gemini-test", llm_provider="vertex_ai")


@pytest.fixture
def waits(monkeypatch):
    from gaik.software_components.llm import retries

    slept: list[float] = []
    monkeypatch.setattr(retries.time, "sleep", slept.append)
    return slept


def _failing(monkeypatch, *errors):
    seen: list[dict] = []
    queue = list(errors)

    def completion(**kwargs):
        seen.append(kwargs)
        if queue:
            raise queue.pop(0)
        return SimpleNamespace(
            model=kwargs["model"],
            usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")],
        )

    monkeypatch.setattr(litellm_provider.litellm, "completion", completion)
    return seen


def test_a_busy_provider_is_asked_again_after_a_wait(monkeypatch, waits):
    litellm = litellm_provider.litellm
    seen = _failing(
        monkeypatch,
        _litellm_error(litellm.RateLimitError, 429),
        _litellm_error(litellm.ServiceUnavailableError, 503),
    )

    reply = LiteLLMProvider({"model": "gemini-test", "litellm_provider": "vertex_ai"}).chat(USER)

    assert reply.text == "ok"
    assert len(seen) == 3
    assert waits == [1, 2]
    assert all(call["num_retries"] == 0 for call in seen)


def test_a_refused_request_is_not_sent_again(monkeypatch, waits):
    litellm = litellm_provider.litellm
    seen = _failing(monkeypatch, _litellm_error(litellm.BadRequestError, 400))

    with pytest.raises(litellm.BadRequestError):
        LiteLLMProvider({"model": "gemini-test", "litellm_provider": "vertex_ai"}).chat(USER)

    assert len(seen) == 1 and waits == []


def test_max_retries_counts_the_extra_tries(monkeypatch, waits):
    litellm = litellm_provider.litellm
    seen = _failing(monkeypatch, *[_litellm_error(litellm.RateLimitError, 429)] * 5)
    provider = LiteLLMProvider(
        {"model": "gemini-test", "litellm_provider": "vertex_ai", "max_retries": 1}
    )

    with pytest.raises(litellm.RateLimitError):
        provider.chat(USER)

    assert len(seen) == 2 and waits == [1]


def test_embeddings_are_retried_the_same_way(monkeypatch, waits):
    litellm = litellm_provider.litellm
    seen: list[dict] = []
    queue = [_litellm_error(litellm.RateLimitError, 429)]

    def embedding(**kwargs):
        seen.append(kwargs)
        if queue:
            raise queue.pop(0)
        return SimpleNamespace(data=[{"index": 0, "embedding": [0.1]}], usage=None)

    monkeypatch.setattr(litellm, "embedding", embedding)
    provider = LiteLLMProvider(
        {"model": "gemini-test", "litellm_provider": "vertex_ai", "embedding_model": "e"}
    )

    assert provider.embed(["hi"]) == [[0.1]]
    assert len(seen) == 2 and waits == [1]
    assert all(call["num_retries"] == 0 for call in seen)


# --- The region of a plain Vertex Gemini name ---------------------------------


def test_a_plain_vertex_gemini_name_without_a_location_stays_in_the_eu(monkeypatch, calls):
    monkeypatch.delenv("GOOGLE_CLOUD_LOCATION", raising=False)

    LiteLLMProvider({"model": "gemini-2.5-flash", "litellm_provider": "vertex_ai"}).chat(USER)

    assert calls[0]["vertex_location"] == "eu"


def test_the_location_comes_from_google_cloud_location(monkeypatch, calls):
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "europe-north1")

    LiteLLMProvider({"model": "gemini-2.5-flash", "litellm_provider": "vertex_ai"}).chat(USER)

    assert calls[0]["vertex_location"] == "europe-north1"


def test_a_named_location_is_kept(monkeypatch, calls):
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "europe-north1")
    config = {
        "model": "gemini-2.5-flash",
        "litellm_provider": "vertex_ai",
        "vertex_location": "europe-west4",
    }

    LiteLLMProvider(config).chat(USER)

    assert calls[0]["vertex_location"] == "europe-west4"


def test_a_default_location_a_model_cannot_serve_is_refused(monkeypatch):
    from gaik.software_components.endpoints import EndpointNotAllowedError

    monkeypatch.delenv("GOOGLE_CLOUD_LOCATION", raising=False)
    monkeypatch.setitem(
        litellm_provider.litellm.model_cost,
        "vertex_ai/gemini-us-only-test",
        {"supported_regions": ["us-central1"]},
    )

    with pytest.raises(EndpointNotAllowedError, match="us-central1"):
        LiteLLMProvider({"model": "gemini-us-only-test", "litellm_provider": "vertex_ai"})


def test_the_gemini_api_gets_no_vertex_location(monkeypatch, calls):
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "europe-north1")

    LiteLLMProvider({"model": "gemini-2.5-flash", "litellm_provider": "gemini"}).chat(USER)

    assert "vertex_location" not in calls[0]


# --- reasoning_effort ----------------------------------------------------------


@pytest.mark.parametrize("effort", ["none", "low", "medium", "high", "xhigh", "max"])
def test_a_plain_gemini_name_sends_no_thinking_level(monkeypatch, effort):
    """Through LiteLLM's own request building, with the HTTP call stubbed."""
    import httpx
    from litellm.llms.custom_httpx.http_handler import HTTPHandler

    sent: list[dict] = []

    def post(self, url, data=None, json=None, **kwargs):
        import json as json_module

        sent.append(json_module.loads(data) if isinstance(data, str | bytes) else json)
        body = {
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": "ok"}]}, "finishReason": "STOP"}
            ],
            "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1},
        }
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setattr(HTTPHandler, "post", post)
    provider = LiteLLMProvider(
        {"model": "gemini-2.5-flash", "litellm_provider": "gemini", "api_key": "k"}
    )

    assert provider.chat(USER, reasoning_effort=effort).text == "ok"
    assert "thinkingConfig" not in sent[0].get("generationConfig", {})


def test_a_prefixed_gemini_model_keeps_litellms_own_effort_handling(calls):
    LiteLLMProvider({"model": "gemini/gemini-2.5-flash"}).chat(USER, reasoning_effort="low")

    assert calls[0]["reasoning_effort"] == "low"
