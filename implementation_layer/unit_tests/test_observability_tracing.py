"""OpenTelemetry spans for gaik's LLM calls (gaik.observability.tracing).

Spans are read back through an in-memory exporter. No network: the extractor
test uses a fake client that answers like the OpenAI SDK.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from gaik.observability import (
    build_usage_record,
    config_version,
    llm_span,
    record_request,
    tracing,
)
from pydantic import BaseModel

try:
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    _EXPORTER = InMemorySpanExporter()
except ImportError:  # the extra is not installed: only the no-extra test runs
    trace = None

try:  # other packages (chromadb) bring the API and SDK, only the extra the exporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter  # noqa: F401

    _HAS_EXPORTER = True
except ImportError:
    _HAS_EXPORTER = False

needs_otel = pytest.mark.skipif(trace is None, reason="needs the gaik[otel] extra")
needs_exporter = pytest.mark.skipif(
    trace is None or not _HAS_EXPORTER, reason="needs the gaik[otel] extra"
)

_OTEL_ENV = (
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "OTEL_SDK_DISABLED",
    "GAIK_TRACING",
)


@pytest.fixture
def spans(monkeypatch):
    """Spans recorded during the test, through an application-set provider.

    Tracing is switched on with ``GAIK_TRACING=true``, as an application that
    wants gaik's spans in its own provider does.
    """
    if trace is None:
        pytest.skip("needs the gaik[otel] extra")
    # A developer's own OTEL_* settings would send gaik's spans elsewhere.
    for name in _OTEL_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GAIK_TRACING", "true")
    if not isinstance(trace.get_tracer_provider(), TracerProvider):
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(_EXPORTER))
        trace.set_tracer_provider(provider)
    tracing._reset_for_tests()
    _EXPORTER.clear()
    yield _EXPORTER.get_finished_spans
    _EXPORTER.clear()
    tracing._reset_for_tests()


@pytest.fixture
def off(monkeypatch):
    """Tracing resolved again from scratch, and forgotten after the test."""
    for name in _OTEL_ENV:
        monkeypatch.delenv(name, raising=False)
    tracing._reset_for_tests()
    yield
    tracing._reset_for_tests()


def _values(span) -> str:
    return " ".join(str(v) for v in span.attributes.values())


def test_without_the_extra_a_call_runs_as_before(monkeypatch, off):
    monkeypatch.setitem(sys.modules, "opentelemetry", None)
    with llm_span("DataExtractor", provider="openai", model="m") as call:
        call.record(None, output_length=3)
        result = "done"
    assert result == "done"
    assert tracing._get_tracer() is None


@needs_otel
def test_without_an_endpoint_gaik_follows_the_application_s_provider(monkeypatch, off):
    # The API's tracer, not a decision made once: it follows a provider the
    # application sets later, and records nothing until then.
    monkeypatch.setenv("GAIK_TRACING", "true")
    sentinel = object()
    monkeypatch.setattr(trace, "get_tracer", lambda *args, **kwargs: sentinel)
    assert tracing._resolve_tracer() is sentinel


@needs_exporter
def test_with_an_endpoint_gaik_exports_by_itself_and_leaves_the_global_provider_alone(
    monkeypatch, off
):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "gaik-test")
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "gaik.run.id=run-1")
    before = trace.get_tracer_provider()

    tracer = tracing._resolve_tracer()

    assert tracer is not None
    assert trace.get_tracer_provider() is before
    resource = tracing._provider.resource.attributes
    assert resource["service.name"] == "gaik-test"
    assert resource["gaik.run.id"] == "run-1"
    tracing._provider.shutdown()


@needs_otel
def test_an_endpoint_without_the_exporter_or_an_app_provider_warns_and_sends_nothing(
    monkeypatch, off, caplog
):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setitem(sys.modules, "opentelemetry.exporter.otlp.proto.http.trace_exporter", None)
    only_the_api(monkeypatch)
    with caplog.at_level("WARNING", logger=tracing.__name__):
        assert tracing._resolve_tracer() is not None  # follows a provider set later
    assert "exporter is not installed" in caplog.text
    assert "application's tracer provider once it sets one" in caplog.text
    assert not tracing.tracing_enabled()
    with llm_span("DataExtractor", provider="openai", model="m") as call:
        assert call.recording is False
        call.record(None, output_length=1)


@needs_otel
def test_an_endpoint_without_the_exporter_sends_to_the_app_provider(monkeypatch, spans, caplog):
    # The endpoint is the application's, for an exporter of its own (gRPC, say),
    # and switches gaik's tracing on by itself.
    monkeypatch.delenv("GAIK_TRACING")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setitem(sys.modules, "opentelemetry.exporter.otlp.proto.http.trace_exporter", None)
    with caplog.at_level("WARNING", logger=tracing.__name__):
        assert tracing.tracing_enabled()
    assert "exporter is not installed" not in caplog.text
    assert tracing._provider is None  # no exporter of gaik's own

    with llm_span("DataExtractor", provider="openai", model="m") as call:
        call.record(None, output_length=3)

    (span,) = spans()
    assert span.attributes["gaik.output.length"] == 3


@needs_otel
def test_an_app_provider_set_after_the_warning_still_gets_the_spans(monkeypatch, spans, caplog):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setitem(sys.modules, "opentelemetry.exporter.otlp.proto.http.trace_exporter", None)
    real = trace.get_tracer_provider()  # the application's, set by ``spans``
    current = [trace.ProxyTracerProvider()]
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: current[0])
    with caplog.at_level("WARNING", logger=tracing.__name__):
        assert not tracing.tracing_enabled()  # resolved, and cached, now
    assert "exporter is not installed" in caplog.text

    current[0] = real  # the application sets its provider later
    with llm_span("DataExtractor", provider="openai", model="m"):
        pass

    assert len(spans()) == 1


@needs_otel
@pytest.mark.parametrize(
    ("variable", "value"),
    [("OTEL_SDK_DISABLED", "true"), ("GAIK_TRACING", "false"), ("GAIK_TRACING", "OFF")],
)
def test_a_switch_turns_gaik_s_spans_off_despite_an_endpoint(
    variable, value, monkeypatch, spans, caplog
):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setenv(variable, value)  # OTEL_SDK_DISABLED also wins over GAIK_TRACING=true

    with caplog.at_level("WARNING", logger=tracing.__name__):
        assert tracing._resolve_tracer() is None
    assert "GAIK_TRACING" not in caplog.text  # a value that means off is no mistake
    assert not tracing.tracing_available()
    with llm_span("DataExtractor", provider="openai", model="m") as call:
        assert not call.recording
    assert not spans()


@needs_otel
def test_installed_packages_alone_do_not_switch_tracing_on(monkeypatch, spans):
    # The OpenTelemetry API and SDK (and the exporter, with the extra) are
    # installed and the application has set its own provider, but neither an
    # endpoint nor GAIK_TRACING is set.
    monkeypatch.delenv("GAIK_TRACING")
    assert isinstance(trace.get_tracer_provider(), TracerProvider)

    assert not tracing.tracing_available()
    assert not tracing.tracing_enabled()
    with llm_span("DataExtractor", provider="openai", model="m") as call:
        assert not call.recording
        call.record(None, output_length=3)
    assert not spans()


@needs_otel
@pytest.mark.parametrize("value", ["true", "TRUE", " 1 ", "yes", "on"])
def test_gaik_tracing_switches_tracing_on_without_an_endpoint(value, monkeypatch, spans):
    monkeypatch.setenv("GAIK_TRACING", value)

    assert tracing.tracing_enabled()
    with llm_span("DataExtractor", provider="openai", model="m"):
        pass
    assert len(spans()) == 1


@needs_otel
@pytest.mark.parametrize("value", ["disabled", "none", "maybe"])
def test_an_unknown_gaik_tracing_value_switches_it_off_with_a_warning(
    value, monkeypatch, spans, caplog
):
    # Off even with an endpoint set, which alone would switch it on.
    monkeypatch.setenv("GAIK_TRACING", value)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setitem(sys.modules, "opentelemetry.exporter.otlp.proto.http.trace_exporter", None)

    with caplog.at_level("WARNING", logger=tracing.__name__):
        assert not tracing.tracing_available()
    assert f"GAIK_TRACING={value!r} is neither true nor false; gaik's tracing is off" in caplog.text
    with llm_span("DataExtractor", provider="openai", model="m") as call:
        assert not call.recording
    assert not spans()


@needs_otel
def test_without_a_recording_tracer_the_call_skips_the_span_s_work(monkeypatch, off):
    monkeypatch.setattr(tracing, "_get_tracer", lambda: trace.NoOpTracer())
    with llm_span("DataExtractor", provider="openai", model="m") as call:
        assert call.recording is False
        call.record(None, output_length=1)


# -- when spans are emitted: the extra, the application's own provider, the API alone --


def only_the_api(monkeypatch, default="proxy"):
    """No provider set by the application, as with the OpenTelemetry API alone.

    The test process has an SDK provider set globally (by ``spans``), so the
    API's own default is put back for the test: the proxy provider, or the
    no-op one.
    """
    provider = trace.ProxyTracerProvider() if default == "proxy" else trace.NoOpTracerProvider()
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: provider)


@needs_exporter
def test_with_the_extra_spans_are_emitted_without_an_application_provider(monkeypatch, off):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setattr(
        trace, "get_tracer_provider", lambda: trace.ProxyTracerProvider()
    )  # the application has set none
    exporter = InMemorySpanExporter()
    from opentelemetry.exporter.otlp.proto.http import trace_exporter

    monkeypatch.setattr(trace_exporter, "OTLPSpanExporter", lambda: exporter)

    assert tracing.tracing_enabled()
    with llm_span("DataExtractor", provider="openai", model="m") as call:
        assert call.recording
    tracing._provider.force_flush()
    (span,) = exporter.get_finished_spans()
    assert span.attributes["gaik.component.name"] == "DataExtractor"
    tracing._provider.shutdown()


@needs_otel
def test_with_the_switch_spans_go_to_the_application_s_own_provider(spans, monkeypatch):
    # ``spans`` set an SDK TracerProvider as the global one, as an application
    # would, and GAIK_TRACING=true; no endpoint.
    assert isinstance(trace.get_tracer_provider(), TracerProvider)

    assert tracing.tracing_enabled()
    with llm_span("DataExtractor", provider="openai", model="m") as call:
        call.record(None, output_length=3)
    (span,) = spans()
    assert span.attributes["gaik.component.name"] == "DataExtractor"
    assert span.attributes["gaik.output.length"] == 3


@needs_otel
@pytest.mark.parametrize("default", ["proxy", "noop"])
def test_with_the_switch_but_no_application_provider_no_spans_are_emitted(
    default, spans, monkeypatch
):
    only_the_api(monkeypatch, default)

    assert not tracing.tracing_enabled()
    with llm_span("DataExtractor", provider="openai", model="m") as call:
        assert not call.recording
        call.record(None, output_length=3)
    assert not spans()


@needs_otel
def test_provider_detection_needs_no_noop_provider_class(monkeypatch, spans, caplog):
    # Older API versions have DefaultTracerProvider, or neither name.
    real = trace.get_tracer_provider()
    current = [trace.ProxyTracerProvider()]
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: current[0])
    monkeypatch.delattr(trace, "NoOpTracerProvider")
    assert not tracing._app_provider_set()
    current[0] = real
    assert tracing._app_provider_set()

    # Without a proxy provider class gaik cannot tell, and makes no spans.
    monkeypatch.delattr(trace, "ProxyTracerProvider")
    with caplog.at_level("DEBUG", logger=tracing.__name__):
        assert not tracing._app_provider_set()
    assert "cannot tell" in caplog.text


def test_a_call_becomes_one_span_with_its_usage_and_no_text(spans):
    usage = build_usage_record(
        "openai",
        "gpt-6-luna",
        {"input_tokens": 2104, "output_tokens": 423, "thinking_tokens": 0},
        6.1,
    )
    with llm_span(
        "DataExtractor",
        provider="azure",
        model="gpt-6-luna",
        prompt_version="p1",
    ) as call:
        record_request({"temperature": 0.0, "reasoning_effort": None})
        call.record(
            usage,
            input_length=len("Salainen dokumentti"),
            output_length=len('{"reporter": "Matti"}'),
            response_model="gpt-6-luna-2026-05-01",
        )

    (span,) = spans()
    assert span.name == "chat gpt-6-luna"
    assert span.kind == trace.SpanKind.CLIENT
    a = span.attributes
    assert a["gaik.event.class"] == "llm_call"
    assert a["gen_ai.operation.name"] == "chat"
    assert a["gen_ai.provider.name"] == "azure.ai.openai"
    assert a["gaik.provider.name"] == "azure"
    assert a["gen_ai.request.model"] == "gpt-6-luna"
    assert a["gen_ai.response.model"] == "gpt-6-luna-2026-05-01"
    assert a["gaik.prompt.version"] == "p1"
    assert a["gen_ai.request.temperature"] == 0.0
    assert "gaik.request.reasoning_effort" not in a
    assert a["gen_ai.usage.input_tokens"] == 2104
    assert a["gen_ai.usage.output_tokens"] == 423
    assert a["gaik.cost.usd"] == usage.cost_usd
    assert a["gaik.cost.estimated"] is True
    assert a["gaik.component.name"] == "DataExtractor"
    assert a["gaik.input.length"] == 19
    assert a["gaik.output.length"] == 21
    assert len(a["gaik.config.version"]) == 16
    assert "Salainen" not in _values(span)
    assert "Matti" not in _values(span)


def test_a_model_without_a_known_price_gets_no_cost(spans):
    usage = build_usage_record(
        "openai", "custom-model", {"input_tokens": 10, "output_tokens": 5}, 1
    )
    with llm_span("DataExtractor", provider="openai", model="custom-model") as call:
        call.record(usage)
    (span,) = spans()
    assert span.attributes["gen_ai.usage.input_tokens"] == 10
    assert "gaik.cost.usd" not in span.attributes


def test_spans_made_during_the_call_nest_under_it(spans):
    tracer = trace.get_tracer("test")
    with llm_span("DataExtractor", provider="openai", model="m"):
        with tracer.start_as_current_span("http POST"):
            pass
    by_name = {s.name: s for s in spans()}
    http, llm = by_name["http POST"], by_name["chat m"]
    assert http.parent.span_id == llm.context.span_id


def test_the_call_s_error_passes_through_and_the_span_keeps_only_its_type(spans):
    class _QuotaError(RuntimeError):
        pass

    with pytest.raises(_QuotaError, match="secret prompt text"):
        with llm_span("DataExtractor", provider="openai", model="m"):
            raise _QuotaError("secret prompt text")

    (span,) = spans()
    assert span.status.status_code == trace.StatusCode.ERROR
    assert span.status.description is None
    assert span.attributes["error.type"].endswith("_QuotaError")
    assert "secret" not in _values(span)
    assert not span.events  # no recorded exception, so no message or traceback


def test_a_fault_in_the_instrumentation_never_reaches_the_caller(spans, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("exporter down")

    monkeypatch.setattr(tracing, "config_version", broken)
    with llm_span("DataExtractor", provider="openai", model="m") as call:
        call.record(None, output_length=1)
        result = "done"
    assert result == "done"


def test_only_known_settings_are_recorded(spans):
    with llm_span("DataExtractor", provider="openai", model="m"):
        record_request(
            {"top_p": 1.0, "reasoning_effort": "low", "api_key": "sk-x", "stop": ["a"], "seed": 1}
        )
    (span,) = spans()
    assert span.attributes["gen_ai.request.top_p"] == 1.0
    assert span.attributes["gaik.request.reasoning_effort"] == "low"
    assert not any(word in k for k in span.attributes for word in ("api_key", "stop", "seed"))
    assert "sk-x" not in _values(span)


@pytest.mark.parametrize("key", ["max_tokens", "max_completion_tokens", "max_output_tokens"])
def test_every_name_of_the_token_limit_is_recorded_as_max_tokens(spans, key):
    with llm_span("DataExtractor", provider="openai", model="m"):
        record_request({key: 512})
    (span,) = spans()
    assert span.attributes["gen_ai.request.max_tokens"] == 512


def test_the_config_version_follows_the_recorded_settings(spans):
    for effort in ("low", "high"):
        with llm_span("DataExtractor", provider="aitta", model="m", prompt_version="p"):
            record_request({"reasoning_effort": effort})
    low, high = spans()
    assert low.attributes["gaik.config.version"] != high.attributes["gaik.config.version"]


def test_record_request_outside_a_span_does_nothing(spans):
    record_request({"temperature": 0.0})
    assert spans() == ()


def test_a_span_started_before_a_fault_is_still_ended(spans, monkeypatch):
    ended = []

    class _Span:
        def is_recording(self):
            return True

        def set_attributes(self, attributes):
            raise RuntimeError("bad attribute")

        def end(self):
            ended.append(True)

    class _Tracer:
        def start_span(self, *args, **kwargs):
            return _Span()

    monkeypatch.setattr(tracing, "_get_tracer", lambda: _Tracer())
    with llm_span("DataExtractor", provider="openai", model="m") as call:
        assert call.recording is False
    assert ended == [True]


def test_the_config_version_is_stable_and_follows_the_settings():
    base = {"component": "DataExtractor", "provider": "azure", "model": "gpt-4.1"}
    first = config_version(**base, settings={"temperature": 0.0})
    assert first == config_version(**base, settings={"temperature": 0.0})
    assert first == config_version(**base, settings={"temperature": 0.0}, prompt_version=None)
    assert first != config_version(**base, settings={"temperature": 0.2})
    assert first != config_version(
        **{**base, "model": "gpt-4.1-mini"}, settings={"temperature": 0.0}
    )


class _Record(BaseModel):
    reporter: str


class _FakeClient:
    """Answers ``beta.chat.completions.parse`` like the OpenAI SDK, with usage."""

    def __init__(self, error: Exception | None = None) -> None:
        error_to_raise = error

        class _Completions:
            def parse(self, **kwargs):
                if error_to_raise is not None:
                    raise error_to_raise
                message = type("M", (), {"parsed": _Record(reporter="Matti Virtanen")})()
                choice = type("C", (), {"message": message})()
                usage = type(
                    "U", (), {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}
                )()
                return type("R", (), {"choices": [choice], "usage": usage})()

        self.beta = type(
            "Beta", (), {"chat": type("Chat", (), {"completions": _Completions()})()}
        )()


def _extractor(client):
    from gaik.software_components.extractor.extractor import DataExtractor

    extractor = DataExtractor({"use_azure": False, "api_key": "test", "model": "gpt-4.1"})
    extractor.client = client
    return extractor


def _requirements():
    from gaik.software_components.extractor.schema import ExtractionRequirements

    return ExtractionRequirements(use_case_name="ticket", fields=[])


def test_the_extractor_s_call_is_one_span_without_the_document_or_the_record(spans):
    extractor = _extractor(_FakeClient())

    record, usage = extractor._extract_one(
        "Raportoija Matti Virtanen, pumppu P17", _Record, _requirements(), "Extract the reporter"
    )

    assert record["reporter"] == "Matti Virtanen"
    (span,) = spans()
    a = span.attributes
    assert a["gaik.component.name"] == "DataExtractor"
    assert a["gen_ai.provider.name"] == "openai"
    assert a["gen_ai.request.model"] == "gpt-4.1"
    assert a["gen_ai.usage.input_tokens"] == 120 == usage.input_tokens
    assert a["gen_ai.usage.output_tokens"] == 30
    assert a["gen_ai.request.temperature"] == 0.0
    assert a["gen_ai.request.top_p"] == 1.0  # sent by _parse_with, not an argument
    assert a["gaik.input.length"] > len("Raportoija Matti Virtanen, pumppu P17")
    assert a["gaik.output.length"] == len(_Record(reporter="Matti Virtanen").model_dump_json())
    assert "Matti" not in _values(span)
    assert "P17" not in _values(span)


def test_the_extractor_records_the_settings_it_sends_not_its_arguments(spans):
    from gaik.software_components.extractor.extractor import DataExtractor

    extractor = DataExtractor(
        {"use_azure": False, "api_key": "test", "model": "gpt-6-luna", "reasoning_effort": "high"}
    )
    extractor.client = _FakeClient()

    extractor._extract_one("doc", _Record, _requirements(), "Extract")

    (span,) = spans()
    # GPT-6 with reasoning on: temperature and top_p are dropped from the request,
    # and the effort comes from the config.
    assert "gen_ai.request.temperature" not in span.attributes
    assert "gen_ai.request.top_p" not in span.attributes
    assert span.attributes["gaik.request.reasoning_effort"] == "high"


class _Recorder:
    """Captures the keyword arguments a fake SDK call receives."""

    def __init__(self, result):
        self.kwargs: dict = {}
        self._result = result

    def __call__(self, **kwargs):
        self.kwargs = kwargs
        return self._result


def _openai_adapter(monkeypatch, config):
    from gaik.software_components.llm.openai_provider import OpenAIProvider

    message = type("M", (), {"parsed": _Record(reporter="x")})()
    completion = type("R", (), {"choices": [type("C", (), {"message": message})()], "usage": None})
    parse = _Recorder(completion())
    raw = type("Raw", (), {})()
    raw.beta = type("B", (), {"chat": type("Ch", (), {"completions": type("Co", (), {})()})()})()
    raw.beta.chat.completions.parse = parse
    monkeypatch.setattr(OpenAIProvider, "_build_client", staticmethod(lambda config: raw))
    return OpenAIProvider(config), parse


def _extract_with(adapter, config):
    from gaik.software_components.extractor.extractor import DataExtractor

    extractor = DataExtractor.__new__(DataExtractor)
    extractor.config, extractor.model, extractor.client = config, config["model"], adapter
    extractor.temperature, extractor.reasoning_effort = 0.0, None
    extractor._extract_one("doc", _Record, _requirements(), "Extract")


@pytest.mark.parametrize("provider", ["aitta", "openai_compatible"])
def test_an_openai_shaped_adapter_s_span_matches_what_it_sends(spans, monkeypatch, provider):
    # GPT-6 with the config's effort: the adapter adds the effort and drops the
    # temperature, so the span must too, and low and high must differ.
    sent = {}
    for effort in ("low", "high"):
        config = {
            "provider": provider,
            "model": "gpt-6-luna",
            "api_key": "test",
            "base_url": "http://127.0.0.1:9/v1",
            "reasoning_effort": effort,
        }
        adapter, parse = _openai_adapter(monkeypatch, config)
        _extract_with(adapter, config)
        sent[effort] = parse.kwargs
    low, high = spans()
    for span, effort in ((low, "low"), (high, "high")):
        assert "temperature" not in sent[effort]
        assert "gen_ai.request.temperature" not in span.attributes
        assert sent[effort]["reasoning_effort"] == effort
        assert span.attributes["gaik.request.reasoning_effort"] == effort
    assert low.attributes["gaik.config.version"] != high.attributes["gaik.config.version"]


def test_the_litellm_adapter_s_span_matches_what_it_sends(spans, monkeypatch):
    pytest.importorskip("litellm")
    from gaik.software_components.llm import litellm_provider

    message = type("M", (), {"content": '{"reporter": "x"}'})()
    response = type(
        "R", (), {"choices": [type("C", (), {"message": message})()], "usage": None, "model": "m"}
    )()
    completion = _Recorder(response)
    monkeypatch.setattr(litellm_provider.litellm, "completion", completion)
    config = {"provider": "litellm", "model": "azure/gpt-6-luna", "reasoning_effort": "high"}

    _extract_with(litellm_provider.LiteLLMProvider(config), config)

    (span,) = spans()
    assert "temperature" not in completion.kwargs
    assert "gen_ai.request.temperature" not in span.attributes
    assert completion.kwargs["reasoning_effort"] == "high"
    assert span.attributes["gaik.request.reasoning_effort"] == "high"


def test_the_anthropic_adapter_records_effort_and_the_token_limit_it_sends(spans, monkeypatch):
    pytest.importorskip("anthropic")
    from gaik.software_components.llm.anthropic_provider import AnthropicProvider

    block = type("T", (), {"type": "tool_use", "name": "_Record", "input": {"reporter": "x"}})()
    response = type("R", (), {"content": [block], "stop_reason": "tool_use", "usage": None})()
    create = _Recorder(response)
    raw = type("Raw", (), {"messages": type("Ms", (), {"create": staticmethod(create)})()})()
    monkeypatch.setattr(AnthropicProvider, "_build_client", staticmethod(lambda config: raw))
    config = {"provider": "anthropic", "model": "claude-sonnet-5-5", "max_tokens": 1024}
    adapter = AnthropicProvider(config)

    from gaik.software_components.extractor.extractor import DataExtractor

    extractor = DataExtractor.__new__(DataExtractor)
    extractor.config, extractor.model, extractor.client = config, config["model"], adapter
    extractor.temperature, extractor.reasoning_effort = 0.0, "high"
    extractor._extract_one("doc", _Record, _requirements(), "Extract")

    (span,) = spans()
    a = span.attributes
    # Sonnet 5.5 takes no temperature, and takes effort as output_config.effort.
    assert "temperature" not in create.kwargs
    assert "gen_ai.request.temperature" not in a
    assert create.kwargs["output_config"] == {"effort": "high"}
    assert a["gaik.request.reasoning_effort"] == "high"
    assert a["gen_ai.request.max_tokens"] == create.kwargs["max_tokens"] == 1024


def test_the_google_adapter_s_span_matches_what_it_sends(spans):
    pytest.importorskip("google.genai")
    from gaik.software_components.llm.base import UsageCounter
    from gaik.software_components.llm.google_provider import GoogleProvider

    response = type("R", (), {"parsed": {"reporter": "x"}, "usage_metadata": None, "text": ""})()
    generate = _Recorder(response)
    adapter = GoogleProvider.__new__(GoogleProvider)
    adapter.provider, adapter.model, adapter.usage = "google", "gemini-3-flash", UsageCounter()
    adapter.raw = type("Raw", (), {"models": type("Ms", (), {"generate_content": generate})()})()
    adapter._fallback_location = None  # as for the Gemini API: one endpoint, no location
    config = {"provider": "google", "model": "gemini-3-flash"}

    _extract_with(adapter, config)

    (span,) = spans()
    sent = generate.kwargs["config"]
    # Google drops reasoning_effort; the temperature reaches the request and the span.
    assert sent.temperature == 0.0
    assert span.attributes["gen_ai.request.temperature"] == 0.0
    assert "gaik.request.reasoning_effort" not in span.attributes


def test_a_stream_records_nothing_on_a_span_it_outlives(spans, monkeypatch):
    config = {"provider": "aitta", "model": "m", "api_key": "test", "base_url": "http://x/v1"}
    adapter, _ = _openai_adapter(monkeypatch, config)
    adapter.raw.chat = type("Ch", (), {"completions": type("Co", (), {})()})()
    adapter.raw.chat.completions.create = _Recorder(iter(()))
    with llm_span("DataExtractor", provider="aitta", model="m"):
        stream = adapter.chat_stream([{"role": "user", "content": "hi"}], temperature=0.3)
    with llm_span("Other", provider="aitta", model="m"):
        list(stream)
    assert not any("gen_ai.request.temperature" in s.attributes for s in spans())


def test_a_setting_the_model_rejects_still_leaves_an_error_span(spans):
    from gaik.software_components.extractor.extractor import DataExtractor

    extractor = DataExtractor(
        {"use_azure": False, "api_key": "test", "model": "gpt-6-astra"},
        reasoning_effort="none",
    )
    extractor.client = _FakeClient()

    with pytest.raises(ValueError, match="reasoning_effort"):
        extractor._extract_one("doc", _Record, _requirements(), "Extract")

    (span,) = spans()
    assert span.status.status_code == trace.StatusCode.ERROR
    assert span.attributes["error.type"] == "builtins.ValueError"


def test_the_extractor_s_error_is_unchanged_and_marks_the_span(spans):
    extractor = _extractor(_FakeClient(error=ValueError("document text in the message")))

    with pytest.raises(ValueError, match="document text in the message"):
        extractor._extract_one("doc", _Record, _requirements(), "Extract")

    (span,) = spans()
    assert span.status.status_code == trace.StatusCode.ERROR
    assert span.attributes["error.type"] == "builtins.ValueError"
    assert "document text" not in _values(span)


_LATE_PROVIDER_SCRIPT = """
import json
import json
import os
import subprocess
import sys

if sys.argv[1] == "no-extra":
    for name in (
        "opentelemetry.exporter.otlp.proto.http",
        "opentelemetry.exporter.otlp.proto.http.trace_exporter",
    ):
        sys.modules[name] = None

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from gaik.observability import llm_span
from gaik.software_components.llm.traced_client import traced_client


class Fake:
    provider = "openai"
    model = "gpt-4.1"

    def chat(self, messages, **kwargs):
        return "ok"


# gaik makes a client and a span before the application sets its provider.
client = traced_client(Fake())
assert client.chat([]) == "ok"
with llm_span("DataExtractor", provider="openai", model="before"):
    pass

exporter = InMemorySpanExporter()
provider = TracerProvider()
provider.add_span_processor(SimpleSpanProcessor(exporter))
trace.set_tracer_provider(provider)
assert not exporter.get_finished_spans()

assert client.chat([]) == "ok"
with llm_span("DataExtractor", provider="openai", model="after"):
    pass
print(json.dumps({
    "wrapped": type(client).__name__,
    "spans": sorted(span.name for span in exporter.get_finished_spans()),
}))
"""


@needs_otel
@pytest.mark.parametrize(
    ("extra", "endpoint", "switch"),
    [("no-extra", False, True), ("no-extra", True, None), ("extra", False, True)],
    ids=["no-extra", "no-extra-with-endpoint", "extra"],
)
def test_a_provider_the_application_sets_later_gets_the_spans(extra, endpoint, switch, tmp_path):
    """The real transition, in a fresh process: no patched provider lookup.

    With the extra and an endpoint gaik exports by itself, so that pair is not
    a case here.
    """
    assert _late_provider(extra, endpoint, switch, tmp_path) == {
        "wrapped": "TracedProviderClient",
        "spans": ["chat after", "chat gpt-4.1"],
    }


@needs_otel
@pytest.mark.parametrize(
    ("extra", "endpoint", "switch"),
    [
        # The exporter installed (by gaik[otel] or another package), nothing switched on.
        ("extra", False, None),
        # Switched off, although an endpoint (the application's own, say) is set.
        ("no-extra", True, False),
    ],
    ids=["extra-no-switch", "endpoint-switch-off"],
)
def test_switched_off_a_provider_the_application_sets_later_gets_no_spans(
    extra, endpoint, switch, tmp_path
):
    """As above, without an endpoint or ``GAIK_TRACING=true``: the client is not
    wrapped and the application's provider gets no span of gaik's, whatever is
    installed."""
    assert _late_provider(extra, endpoint, switch, tmp_path) == {"wrapped": "Fake", "spans": []}


def _late_provider(extra: str, endpoint: bool, switch: bool | None, tmp_path) -> dict:
    """``_LATE_PROVIDER_SCRIPT``'s result, run in a fresh process with this environment."""
    if extra == "extra" and not _HAS_EXPORTER:
        pytest.skip("needs the gaik[otel] extra")
    env = {k: v for k, v in os.environ.items() if not k.startswith("OTEL_") and k != "GAIK_TRACING"}
    if endpoint:
        env["OTEL_EXPORTER_OTLP_ENDPOINT"] = "http://127.0.0.1:9"
    if switch is not None:
        env["GAIK_TRACING"] = "true" if switch else "false"
    script = tmp_path / "late_provider.py"
    script.write_text(_LATE_PROVIDER_SCRIPT)

    done = subprocess.run(
        [sys.executable, str(script), extra],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])
