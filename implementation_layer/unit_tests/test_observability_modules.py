"""Each software module's run is one trace that names the module on its model calls.

The modules run for real, with the components that call a model swapped for
fakes that make the call's span as the real ones do. No network. Spans are
read back through the in-memory exporter of ``test_observability_tracing``.
"""

from __future__ import annotations

import importlib
import sys
from types import SimpleNamespace

import pytest
from gaik.observability import llm_span, tracing

from . import test_observability_tracing as tracing_tests

# The in-memory exporter and its fixtures are shared with the tracing tests.
spans, off = tracing_tests.spans, tracing_tests.off
trace, _values = tracing_tests.trace, tracing_tests._values

CONFIG = {"provider": "openai", "api_key": "test-key", "model": "gpt-4.1"}
SECRET = "Matti Virtanen, henkilötunnus 010101-123X"


def _model_call(component: str, result=None):
    """A stand-in for a component's method: one model call, made as the component makes it."""

    def call(*args, **kwargs):
        with llm_span(component, provider="openai", model="gpt-4.1"):
            return result

    return call


def _one_run(finished, name: str, components: list[str]):
    """The run's span, after checking that it is the trace of exactly these calls."""
    recorded = finished()
    runs = [s for s in recorded if s.attributes.get("gaik.event.class") == "module_run"]
    calls = [s for s in recorded if s.attributes.get("gaik.event.class") == "llm_call"]
    assert [r.name for r in runs] == [name]
    (run,) = runs
    module = name.partition(".")[0]
    assert run.attributes["gaik.module.name"] == module
    assert run.parent is None
    assert sorted(c.attributes.get("gaik.component.name", "") for c in calls) == sorted(components)
    for call in calls:
        assert call.attributes["gaik.module.name"] == module
        assert call.context.trace_id == run.context.trace_id
        assert call.parent.span_id == run.context.span_id
    for span in recorded:
        assert "Matti" not in _values(span)
    assert tracing._current_run.get() is None
    return run


# -- AudioToStructuredData ----------------------------------------------------


def _audio(monkeypatch, *, extract=None):
    module = importlib.import_module("gaik.software_modules.audio_to_structured_data.pipeline")
    transcript = SimpleNamespace(raw_transcript=SECRET, enhanced_transcript=None)
    monkeypatch.setattr(
        module,
        "Transcriber",
        lambda **kwargs: SimpleNamespace(transcribe=_model_call("Transcriber", transcript)),
    )
    monkeypatch.setattr(
        module,
        "SchemaGenerator",
        lambda config: SimpleNamespace(
            item_requirements=object(),
            generate_schema=_model_call("SchemaGenerator", type("Result", (), {})),
        ),
    )
    monkeypatch.setattr(
        module,
        "DataExtractor",
        lambda config, **kwargs: SimpleNamespace(
            extract=extract or _model_call("DataExtractor", [{"reporter": SECRET}])
        ),
    )
    return module.AudioToStructuredData(api_config=CONFIG)


def test_audio_to_structured_data_run_is_one_trace(monkeypatch, spans):
    result = _audio(monkeypatch).run(file_path="synthetic.mp3", user_requirements="The reporter")
    assert result.extracted_fields == [{"reporter": SECRET}]
    _one_run(
        spans, "AudioToStructuredData.run", ["Transcriber", "SchemaGenerator", "DataExtractor"]
    )


def test_audio_to_structured_data_run_is_unchanged_without_tracing(monkeypatch, off):
    monkeypatch.setitem(sys.modules, "opentelemetry", None)
    result = _audio(monkeypatch).run(file_path="synthetic.mp3", user_requirements="The reporter")
    assert result.extracted_fields == [{"reporter": SECRET}]
    assert result.transcription.raw_transcript == SECRET


def test_audio_to_structured_data_run_fails_as_before_and_marks_the_run(monkeypatch, spans):
    error = RuntimeError(SECRET)

    def extract(**kwargs):
        raise error

    with pytest.raises(RuntimeError) as raised:
        _audio(monkeypatch, extract=extract).run(
            file_path="synthetic.mp3", user_requirements="The reporter"
        )
    assert raised.value is error
    run = _one_run(spans, "AudioToStructuredData.run", ["Transcriber", "SchemaGenerator"])
    assert run.attributes["error.type"] == "builtins.RuntimeError"
    assert run.status.status_code is trace.StatusCode.ERROR


# -- DocumentsToStructuredData ------------------------------------------------


def _documents(monkeypatch, *, convert=None):
    module = importlib.import_module("gaik.software_modules.documents_to_structured_data.pipeline")
    monkeypatch.setattr(
        module,
        "VisionParser",
        lambda **kwargs: SimpleNamespace(
            convert_pdf=convert or _model_call("VisionParser", [SECRET])
        ),
    )
    monkeypatch.setattr(
        module,
        "SchemaGenerator",
        lambda config: SimpleNamespace(
            item_requirements=object(),
            generate_schema=_model_call("SchemaGenerator", type("Result", (), {})),
        ),
    )
    monkeypatch.setattr(
        module,
        "DataExtractor",
        lambda config, **kwargs: SimpleNamespace(
            extract=_model_call("DataExtractor", [{"reporter": SECRET}])
        ),
    )
    return module.DocumentsToStructuredData(api_config=CONFIG)


def test_documents_to_structured_data_run_is_one_trace(monkeypatch, spans):
    result = _documents(monkeypatch).run(
        file_path="synthetic.pdf", user_requirements="The reporter"
    )
    assert result.extracted_fields == [{"reporter": SECRET}]
    _one_run(
        spans, "DocumentsToStructuredData.run", ["VisionParser", "SchemaGenerator", "DataExtractor"]
    )


def test_documents_to_structured_data_run_is_unchanged_without_tracing(monkeypatch, off):
    monkeypatch.setitem(sys.modules, "opentelemetry", None)
    result = _documents(monkeypatch).run(
        file_path="synthetic.pdf", user_requirements="The reporter"
    )
    assert result.extracted_fields == [{"reporter": SECRET}]


def test_documents_to_structured_data_run_fails_as_before_and_marks_the_run(monkeypatch, spans):
    error = RuntimeError(SECRET)

    def convert(*args, **kwargs):
        raise error

    with pytest.raises(RuntimeError) as raised:
        _documents(monkeypatch, convert=convert).run(
            file_path="synthetic.pdf", user_requirements="The reporter"
        )
    assert raised.value is error
    run = _one_run(spans, "DocumentsToStructuredData.run", [])
    assert run.attributes["error.type"] == "builtins.RuntimeError"
