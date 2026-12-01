"""The report components' model calls name their component, and their module's run.

KnowledgeCurator, DraftReviewer and ReportSynthesizer call a ``ProviderClient``
with no span of their own, so the client's span has to learn who called it. The
components run for real with the fake clients of their own tests, wrapped as
``create_llm_client()`` wraps a client. No network.
"""

from __future__ import annotations

import pytest
from gaik.observability import module_span
from gaik.software_components.knowledge_curator.models import SectionSpec
from gaik.software_components.llm.traced_client import TracedProviderClient

from . import test_draft_reviewer as reviewer_tests
from . import test_knowledge_curator as curator_tests
from . import test_observability_tracing as tracing_tests
from . import test_report_synthesizer as synthesizer_tests

# The in-memory exporter and its fixtures are shared with the tracing tests.
spans, off = tracing_tests.spans, tracing_tests.off
trace, _values = tracing_tests.trace, tracing_tests._values


def _calls(finished) -> list:
    return [s for s in finished() if s.attributes.get("gaik.event.class") == "llm_call"]


def _runs(finished) -> list:
    return [s for s in finished() if s.attributes.get("gaik.event.class") == "module_run"]


def _assert_no_text(finished, *texts: str) -> None:
    for span in finished():
        for text in texts:
            assert text not in _values(span)


# -- KnowledgeCurator ---------------------------------------------------------

SECTIONS = [
    SectionSpec(id="services", title="Building services", instructions="Describe them."),
    SectionSpec(id="structures", title="Structures", instructions="Describe them."),
    SectionSpec(id="yard", title="Yard", instructions="Describe it."),
]


@pytest.fixture
def curator(monkeypatch):
    """A KnowledgeCurator on a traced fake client; one good answer per section."""
    kc = curator_tests.kc
    client = curator_tests._FakeClient({s.id: [curator_tests.GOOD] for s in SECTIONS})
    monkeypatch.setattr(kc, "create_llm_client", lambda config: TracedProviderClient(client))
    return lambda: curator_tests._curate(SECTIONS)


def test_knowledge_curator_calls_name_the_component(curator, spans):
    knowledge = curator()
    assert [s.section_id for s in knowledge.sections] == ["services", "structures", "yard"]

    calls = _calls(spans)
    assert len(calls) == 3  # one per section, each in a worker thread
    for call in calls:
        assert call.attributes["gaik.component.name"] == "KnowledgeCurator"
        assert "gaik.module.name" not in call.attributes
    _assert_no_text(spans, "supply-air", "vibrates", "Describe")


def test_knowledge_curator_worker_threads_belong_to_the_module_s_run(curator, spans):
    with module_span("ReportWriter", "curate"):
        curator()

    (run,) = _runs(spans)
    calls = _calls(spans)
    assert len(calls) == 3
    for call in calls:
        assert call.attributes["gaik.component.name"] == "KnowledgeCurator"
        assert call.attributes["gaik.module.name"] == "ReportWriter"
        assert call.parent.span_id == run.context.span_id
        assert call.context.trace_id == run.context.trace_id


# -- DraftReviewer ------------------------------------------------------------


@pytest.fixture
def reviewer(monkeypatch):
    """A DraftReviewer on a traced fake client that asks for one edit, then none."""
    dr = reviewer_tests.dr
    client = reviewer_tests._FakeClient(
        [reviewer_tests._edits(reviewer_tests.YEAR), reviewer_tests._edits()]
    )
    monkeypatch.setattr(dr, "create_llm_client", lambda config: TracedProviderClient(client))
    return dr.DraftReviewer(reviewer_tests.CONFIG)


def test_draft_reviewer_calls_name_the_component(reviewer, spans):
    result = reviewer.review(reviewer_tests.DRAFT, reference=reviewer_tests.REFERENCE)
    assert "opened in 1998" in result.text

    (call,) = _calls(spans)
    assert call.attributes["gaik.component.name"] == "DraftReviewer"
    assert "gaik.module.name" not in call.attributes
    _assert_no_text(spans, "bridge", "1998", "vehicles")


def test_draft_reviewer_call_in_a_module_s_run_names_the_module(reviewer, spans):
    with module_span("ReportWriter", "synthesize"):
        reviewer.review(reviewer_tests.DRAFT, reference=reviewer_tests.REFERENCE)
    (run,) = _runs(spans)
    (call,) = _calls(spans)
    assert call.attributes["gaik.component.name"] == "DraftReviewer"
    assert call.attributes["gaik.module.name"] == "ReportWriter"
    assert call.parent.span_id == run.context.span_id


# -- ReportSynthesizer --------------------------------------------------------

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
