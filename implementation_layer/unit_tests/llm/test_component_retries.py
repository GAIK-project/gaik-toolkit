"""Components retry a model call through the one shared helper (#319): a refused
request (400, 401, a content filter) is sent once, a rate limit or server error is
sent again, from every provider, not only from the OpenAI SDK.

Each component is driven through its own call site with a fake client, on both of
its branches (a ``ProviderClient``, and the raw OpenAI/Azure client), so a call site
that stops retrying fails here."""

from __future__ import annotations

import importlib
import time
from types import SimpleNamespace

import httpx
import openai
import pytest
from gaik.software_components.llm import retries

_REQUEST = httpx.Request("POST", "https://api.example.test/v1/chat/completions")

_MODULES = [
    "gaik.software_components.postgres_agent.agent",
    "gaik.software_components.tabular_agent.agent",
    "gaik.software_components.RAG.embedder.embedder",
    "gaik.software_components.RAG.answer_generator.generator",
]


@pytest.fixture(autouse=True)
def _no_waits(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _: None)


@pytest.mark.parametrize("module", _MODULES)
def test_components_keep_no_retry_copy_of_their_own(module):
    target = importlib.import_module(module)
    assert not hasattr(target, "_with_retries")
    assert target.with_retries is retries.with_retries


# --- errors -------------------------------------------------------------------


def _openai_status(status: int) -> openai.APIStatusError:
    response = httpx.Response(status, request=_REQUEST, json={"error": {"message": "x"}})
    cls = {
        400: openai.BadRequestError,
        401: openai.AuthenticationError,
        429: openai.RateLimitError,
    }.get(status, openai.InternalServerError)
    return cls("x", response=response, body=None)


def _azure_filter_error() -> openai.BadRequestError:
    body = {"code": "content_filter", "message": "The response was filtered", "param": "prompt"}
    return openai.BadRequestError(
        "filtered", response=httpx.Response(400, request=_REQUEST), body=body
    )


_REFUSED = [
    pytest.param(lambda: _openai_status(400), id="400"),
    pytest.param(lambda: _openai_status(401), id="401"),
    pytest.param(_azure_filter_error, id="content_filter"),
]


def _anthropic_status(status: int):
    anthropic = pytest.importorskip("anthropic")
    return anthropic.APIStatusError(
        "x", response=httpx.Response(status, request=_REQUEST), body=None
    )


def _google_status(status: int):
    errors = pytest.importorskip("google.genai.errors")
    cls = errors.ServerError if status >= 500 else errors.ClientError
    return cls(status, {"error": {"code": status}})


# --- fake clients ---------------------------------------------------------------


class _Flaky:
    """Raises each of ``errors`` in turn, then answers; counts every call."""

    def __init__(self, errors: list[BaseException]):
        self.errors = list(errors)
        self.calls = 0

    def __call__(self, answer):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return answer


def _sql(response_format):
    return response_format(sql="SELECT 1", reasoning="r")


class _FakeProvider:
    """A ``ProviderClient`` whose every model call goes through ``flaky``."""

    provider = "fake"
    model = "m"
    raw = None

    def __init__(self, flaky: _Flaky):
        self.flaky = flaky

    def chat(self, messages, **kwargs):
        return self.flaky(SimpleNamespace(text="answer"))

    def chat_parsed(self, messages, response_format, **kwargs):
        return self.flaky(_sql(response_format))

    def chat_stream(self, messages, **kwargs):  # pragma: no cover - not retried
        raise NotImplementedError

    def embed(self, texts, **kwargs):
        return self.flaky([[0.0] for _ in texts])


def _completion(**message):
    choice = SimpleNamespace(message=SimpleNamespace(refusal=None, **message), finish_reason="stop")
    return SimpleNamespace(choices=[choice])


def _raw_client(flaky: _Flaky):
    """Stands in for the raw ``OpenAI``/``AzureOpenAI`` client: not a ``ProviderClient``."""

    def create(**kwargs):
        if kwargs.get("stream"):
            delta = SimpleNamespace(content="answer", refusal=None)
            return flaky(iter([SimpleNamespace(choices=[SimpleNamespace(delta=delta)])]))
        return flaky(_completion(content="answer"))

    def parse(**kwargs):
        return flaky(_completion(content=None, parsed=_sql(kwargs["response_format"])))

    def embed(**kwargs):
        data = [SimpleNamespace(index=i, embedding=[0.0]) for i, _ in enumerate(kwargs["input"])]
        return flaky(SimpleNamespace(data=data))

    return SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
        beta=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=parse))),
        embeddings=SimpleNamespace(create=embed),
    )


# --- each component's call sites --------------------------------------------------


def _postgres_agent(client):
    from gaik.software_components.postgres_agent.agent import PostgresAgent
    from gaik.software_components.postgres_agent.models import SchemaInfo

    agent = PostgresAgent("postgresql://db.example.test/app", table_allowlist=["t"], model="m")
    agent._llm_client = client
    agent._schema = SchemaInfo(schema_name="public", tables=[])  # no database needed
    return agent


def _postgres_sql(client, tmp_path):
    _postgres_agent(client).generate_sql("How many?")


def _postgres_answer(client, tmp_path):
    from gaik.software_components.postgres_agent.models import QueryResult

    result = QueryResult(question="q", sql="SELECT 1", rows=[{"n": 1}], row_count=1)
    _postgres_agent(client)._synthesize_answer("q", result)


def _tabular_agent(client, tmp_path):
    pytest.importorskip("duckdb")
    from gaik.software_components.tabular_agent.agent import TabularAgent
    from gaik.software_components.tabular_agent.models import TabularSchema

    csv = tmp_path / "sales.csv"
    csv.write_text("region,total\nnorth,1\n", encoding="utf-8")
    agent = TabularAgent(csv, model="m")
    agent._llm_client = client
    agent._schema = TabularSchema()  # the file is not loaded
    return agent


def _tabular_sql(client, tmp_path):
    # Through _parse_structured, which sheet-layout inference uses as well.
    _tabular_agent(client, tmp_path).generate_sql("How many?")


def _tabular_answer(client, tmp_path):
    from gaik.software_components.tabular_agent.models import QueryResult

    result = QueryResult(question="q", sql="SELECT 1", rows=[{"n": 1}], row_count=1)
    _tabular_agent(client, tmp_path)._synthesize_answer("q", result)


def _embed(client, tmp_path):
    from gaik.software_components.RAG.embedder.embedder import Embedder

    embedder = Embedder.__new__(Embedder)
    embedder.client = client
    embedder.model = "m"
    embedder.batch_size = 10
    vectors, _ = embedder.embed(["a", "b"])
    assert vectors == [[0.0], [0.0]]


def _answer_generator(client):
    from gaik.software_components.RAG.answer_generator.generator import AnswerGenerator

    generator = AnswerGenerator(config={"api_key": "k", "model": "m"}, stream=False)
    generator.client = client
    return generator


def _answer(client, tmp_path):
    assert _answer_generator(client).generate("Which city?", "GAIK is in Helsinki.") == "answer"


def _streamed_answer(client, tmp_path):
    # Only the raw client's stream is retried: it fails at the request, before any
    # text is shown. A ProviderClient's stream is not tried again.
    deltas = _answer_generator(client).generate("Which city?", "Helsinki.", stream=True)
    assert "".join(deltas) == "answer"


_CALL_SITES = {
    "postgres_agent.generate_sql": _postgres_sql,
    "postgres_agent answer": _postgres_answer,
    "tabular_agent.generate_sql": _tabular_sql,
    "tabular_agent answer": _tabular_answer,
    "Embedder.embed": _embed,
    "AnswerGenerator": _answer,
}
_CASES = [
    pytest.param(site, kind, id=f"{name}-{kind}")
    for name, site in _CALL_SITES.items()
    for kind in ("provider", "raw")
] + [pytest.param(_streamed_answer, "raw", id="AnswerGenerator stream-raw")]
_PROVIDER_CASES = [case for case in _CASES if case.values[1] == "provider"]


def _client(kind: str, flaky: _Flaky):
    return _FakeProvider(flaky) if kind == "provider" else _raw_client(flaky)


def _raised_from(raised: BaseException, error: BaseException) -> bool:
    """``raised`` is ``error``, or the ``ContentBlockedError`` made from it."""
    return raised is error or raised.__cause__ is error


@pytest.mark.parametrize(("site", "kind"), _CASES)
@pytest.mark.parametrize("make_error", _REFUSED)
def test_a_refused_request_is_sent_once(tmp_path, site, kind, make_error):
    error = make_error()
    flaky = _Flaky([error] * 4)
    with pytest.raises(Exception) as raised:
        site(_client(kind, flaky), tmp_path)
    assert _raised_from(raised.value, error)
    assert flaky.calls == 1


@pytest.mark.parametrize(("site", "kind"), _CASES)
@pytest.mark.parametrize("status", [429, 500, 503])
def test_a_rate_limit_or_server_error_is_sent_again(tmp_path, site, kind, status):
    flaky = _Flaky([_openai_status(status)] * 2)
    site(_client(kind, flaky), tmp_path)
    assert flaky.calls == 3


@pytest.mark.parametrize(("site", "kind"), _CASES)
def test_the_last_try_raises_the_error(tmp_path, site, kind):
    error = _openai_status(503)
    flaky = _Flaky([error] * 4)
    with pytest.raises(openai.InternalServerError) as raised:
        site(_client(kind, flaky), tmp_path)
    assert raised.value is error
    assert flaky.calls == 4


@pytest.mark.parametrize(("site", "kind"), _PROVIDER_CASES)
@pytest.mark.parametrize("make_error", [_anthropic_status, _google_status])
def test_a_server_error_from_another_provider_is_sent_again(tmp_path, site, kind, make_error):
    flaky = _Flaky([make_error(503), make_error(429)])
    site(_FakeProvider(flaky), tmp_path)
    assert flaky.calls == 3


@pytest.mark.parametrize(("site", "kind"), _PROVIDER_CASES)
@pytest.mark.parametrize("make_error", [_anthropic_status, _google_status])
def test_a_refused_request_from_another_provider_is_sent_once(tmp_path, site, kind, make_error):
    error = make_error(401)
    flaky = _Flaky([error] * 4)
    with pytest.raises(Exception) as raised:
        site(_FakeProvider(flaky), tmp_path)
    assert raised.value is error
    assert flaky.calls == 1


# --- the extractor ------------------------------------------------------------------
# It keeps its own wrapper for one more try on a schema-invalid answer; its model
# errors go through the shared helper as well.


def _failing(errors: list[BaseException], calls: list[int]):
    def call():
        calls.append(1)
        if len(calls) <= len(errors):
            raise errors[len(calls) - 1]
        return "ok"

    return call


@pytest.mark.parametrize("make_error", _REFUSED)
def test_the_extractor_sends_a_refused_request_once(make_error):
    from gaik.software_components.extractor import schema

    calls: list[int] = []
    with pytest.raises(openai.APIStatusError):
        schema._with_retries(_failing([make_error()] * 4, calls))
    assert len(calls) == 1


@pytest.mark.parametrize("status", [429, 500, 503])
def test_the_extractor_sends_a_rate_limit_or_server_error_again(status):
    from gaik.software_components.extractor import schema

    calls: list[int] = []
    assert schema._with_retries(_failing([_openai_status(status)] * 2, calls)) == "ok"
    assert len(calls) == 3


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
