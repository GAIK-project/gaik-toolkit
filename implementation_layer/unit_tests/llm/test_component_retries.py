"""Components retry a model call through the one shared helper (#319): a refused
request (400, 401) is sent once, a rate limit or server error is sent again, from
every provider, not only from the OpenAI SDK."""

from __future__ import annotations

import importlib
import time

import httpx
import openai
import pytest
from gaik.software_components.llm import retries

_REQUEST = httpx.Request("POST", "https://api.example.test/v1/embeddings")

_MODULES = [
    "gaik.software_components.postgres_agent.agent",
    "gaik.software_components.tabular_agent.agent",
    "gaik.software_components.RAG.embedder.embedder",
    "gaik.software_components.RAG.answer_generator.generator",
]


@pytest.fixture(autouse=True)
def _no_waits(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _: None)


def _openai_status(status: int) -> openai.APIStatusError:
    response = httpx.Response(status, request=_REQUEST, json={"error": {"message": "x"}})
    cls = {
        400: openai.BadRequestError,
        401: openai.AuthenticationError,
        429: openai.RateLimitError,
    }.get(status, openai.InternalServerError)
    return cls("x", response=response, body=None)


def _failing(errors: list[BaseException], calls: list[int]):
    def call():
        calls.append(1)
        if len(calls) <= len(errors):
            raise errors[len(calls) - 1]
        return "ok"

    return call


@pytest.mark.parametrize("module", _MODULES)
def test_components_keep_no_retry_copy_of_their_own(module):
    target = importlib.import_module(module)
    assert not hasattr(target, "_with_retries")
    assert target.with_retries is retries.with_retries


# The extractor keeps its own wrapper for one more try on a schema-invalid answer;
# its model errors go through the shared helper as well.
_ENTRIES = [(module, "with_retries") for module in _MODULES] + [
    ("gaik.software_components.extractor.schema", "_with_retries")
]


@pytest.mark.parametrize(("module", "helper"), _ENTRIES)
@pytest.mark.parametrize("status", [400, 401])
def test_a_refused_request_is_sent_once(module, helper, status):
    calls: list[int] = []
    with pytest.raises(openai.APIStatusError):
        getattr(importlib.import_module(module), helper)(
            _failing([_openai_status(status)] * 4, calls)
        )
    assert len(calls) == 1


@pytest.mark.parametrize(("module", "helper"), _ENTRIES)
@pytest.mark.parametrize("status", [429, 500, 503])
def test_a_rate_limit_or_server_error_is_sent_again(module, helper, status):
    calls: list[int] = []
    entry = getattr(importlib.import_module(module), helper)
    assert entry(_failing([_openai_status(status)] * 2, calls)) == "ok"
    assert len(calls) == 3


class _ProviderEmbedder:
    """A ProviderClient whose embed call fails with ``errors`` before it answers."""

    provider = "fake"
    model = "m"
    raw = None

    def __init__(self, errors: list[BaseException]):
        self.errors = list(errors)
        self.calls = 0

    def embed(self, texts, **kwargs):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return [[0.0] for _ in texts]

    def chat(self, messages, **kwargs):  # pragma: no cover - not used
        raise NotImplementedError

    def chat_parsed(self, messages, response_format, **kwargs):  # pragma: no cover
        raise NotImplementedError

    def chat_stream(self, messages, **kwargs):  # pragma: no cover - not used
        raise NotImplementedError


def _embedder(client):
    from gaik.software_components.RAG.embedder.embedder import Embedder

    embedder = Embedder.__new__(Embedder)
    embedder.client = client
    embedder.model = "m"
    embedder.batch_size = 10
    return embedder


def _anthropic_status(status: int):
    anthropic = pytest.importorskip("anthropic")
    return anthropic.APIStatusError(
        "x", response=httpx.Response(status, request=_REQUEST), body=None
    )


def _google_status(status: int):
    errors = pytest.importorskip("google.genai.errors")
    cls = errors.ServerError if status >= 500 else errors.ClientError
    return cls(status, {"error": {"code": status}})


@pytest.mark.parametrize("make_error", [_anthropic_status, _google_status])
def test_a_server_error_from_another_provider_is_sent_again(make_error):
    client = _ProviderEmbedder([make_error(503), make_error(429)])
    vectors, _ = _embedder(client).embed(["a", "b"])
    assert vectors == [[0.0], [0.0]]
    assert client.calls == 3


@pytest.mark.parametrize("make_error", [_anthropic_status, _google_status])
def test_a_refused_request_from_another_provider_is_sent_once(make_error):
    client = _ProviderEmbedder([make_error(401)] * 4)
    with pytest.raises(Exception) as raised:
        _embedder(client).embed(["a"])
    assert not retries.is_transient_error(raised.value)
    assert client.calls == 1


def test_the_extractor_asks_once_more_for_a_schema_invalid_answer_within_its_tries():
    from gaik.software_components.extractor import schema
    from pydantic import BaseModel, ValidationError

    class _Answer(BaseModel):
        value: int

    def invalid():
        return _Answer.model_validate_json('{"value": "x"}')

    # Three transient failures and an invalid answer use up the four tries.
    calls: list[int] = []
    answers = iter([None, None, None])

    def transient_then_invalid():
        calls.append(1)
        if next(answers, "invalid") is None:
            raise _openai_status(503)
        return invalid()

    with pytest.raises(ValidationError):
        schema._with_retries(transient_then_invalid)
    assert len(calls) == 4

    # An invalid answer, then a rate limit, then a valid answer.
    calls = []
    steps = iter(["invalid", "429", "ok"])

    def mixed():
        calls.append(1)
        step = next(steps)
        if step == "invalid":
            return invalid()
        if step == "429":
            raise _openai_status(429)
        return _Answer(value=1)

    assert schema._with_retries(mixed).value == 1
    assert len(calls) == 3


def test_the_extractor_waits_go_on_after_a_schema_invalid_answer(monkeypatch):
    from gaik.software_components.extractor import schema
    from pydantic import BaseModel

    class _Answer(BaseModel):
        value: int

    waits: list[float] = []
    monkeypatch.setattr(time, "sleep", waits.append)
    steps = iter(["invalid", "429", "429", "ok"])

    def call():
        step = next(steps)
        if step == "invalid":
            return _Answer.model_validate_json('{"value": "x"}')
        if step == "429":
            raise _openai_status(429)
        return _Answer(value=1)

    assert schema._with_retries(call).value == 1
    # As before the shared helper: the second and third tries wait 2 and 4 s.
    assert waits == [2, 4]
