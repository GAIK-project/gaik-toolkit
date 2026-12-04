"""ReportSynthesizer's writer calls name their component, and their module's run.

The synthesizer runs for real with the fake writer client and reviewer of its own
tests, the client wrapped as ``create_llm_client()`` wraps one. No network. In a
file of its own: the synthesizer needs the ``report-synthesizer`` extra, and
without it these tests alone are skipped.
"""

from __future__ import annotations

import pytest

pytest.importorskip("langgraph")

from gaik.observability import module_span  # noqa: E402
from gaik.software_components.llm.traced_client import TracedProviderClient  # noqa: E402

from . import test_observability_tracing as tracing_tests  # noqa: E402
from . import test_report_synthesizer as synthesizer_tests  # noqa: E402
from .test_observability_report_components import _assert_no_text, _calls, _runs  # noqa: E402

# The in-memory exporter and its fixtures are shared with the tracing tests.
spans = tracing_tests.spans

# The writer's client and the reviewer replaced with the fakes of the synthesizer's tests.
fakes = synthesizer_tests.fakes


@pytest.fixture
def synthesize(monkeypatch, fakes):
    """ReportSynthesizer.synthesize() with its fake writer client wrapped as a real one is."""
    rs = synthesizer_tests.rs
    monkeypatch.setattr(rs, "create_llm_client", lambda config: TracedProviderClient(fakes.client))
    return synthesizer_tests._synthesize


def test_report_synthesizer_writer_calls_name_the_component(synthesize, spans):
    report = synthesize()
    sections = [s.id for s in synthesizer_tests.SECTIONS]
    assert [s.id for s in report.sections] == sections

    calls = _calls(spans)
    assert len(calls) == len(sections)  # one writer call per section
    for call in calls:
        assert call.attributes["gaik.component.name"] == "ReportSynthesizer"
        assert "gaik.module.name" not in call.attributes
    _assert_no_text(spans, "DRAFT", "REPORT_RULES", "SAMPLE_MARKER")


def test_report_synthesizer_writer_calls_belong_to_the_module_s_run(synthesize, spans):
    # The graph may write sections in threads of its own; the run reaches them.
    with module_span("ReportWriter", "synthesize"):
        synthesize()

    (run,) = _runs(spans)
    calls = _calls(spans)
    assert len(calls) == len(synthesizer_tests.SECTIONS)
    for call in calls:
        assert call.attributes["gaik.component.name"] == "ReportSynthesizer"
        assert call.attributes["gaik.module.name"] == "ReportWriter"
        assert call.parent.span_id == run.context.span_id
        assert call.context.trace_id == run.context.trace_id
