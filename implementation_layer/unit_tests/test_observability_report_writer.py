"""ReportWriter's run is one trace that names the module on its model calls.

The module runs for real on the fakes of its own tests, whose components are made
to make the model call the real ones make. No network. In a file of its own: the
report writer needs Pandoc's and the synthesizer's extras, and a missing one must
skip these tests only.
"""

from __future__ import annotations

import sys
import threading

import pytest

pytest.importorskip("pypandoc")
pytest.importorskip("langgraph")

from gaik.observability import llm_span  # noqa: E402
from gaik.software_components.llm.traced_client import TracedProviderClient  # noqa: E402
from gaik.software_modules.report_writer import SectionSpec  # noqa: E402

from . import test_knowledge_curator as curator_tests  # noqa: E402
from . import test_observability_tracing as tracing_tests  # noqa: E402
from . import test_report_writer as report_tests  # noqa: E402
from .test_observability_modules import _one_run  # noqa: E402

# The in-memory exporter and its fixtures are shared with the tracing tests.
spans, off = tracing_tests.spans, tracing_tests.off
# The report writer's components, client and Pandoc replaced with fakes.
rec = report_tests.rec


def _calling(monkeypatch, cls: type, method: str, component: str) -> None:
    """Make a fake component's method also make the model call the real one makes."""
    original = getattr(cls, method)

    def wrapped(self, *args, **kwargs):
        with llm_span(component, provider="openai", model="gpt-4.1"):
            pass
        return original(self, *args, **kwargs)

    monkeypatch.setattr(cls, method, wrapped)


@pytest.fixture
def report_writer(monkeypatch, rec):
    """A ReportWriter whose fake components make model calls, and a traced fake client."""
    rw = report_tests.rw
    _calling(monkeypatch, rw.SourceNormalizer, "normalize", "VisionParser")
    _calling(monkeypatch, rw.KnowledgeCurator, "curate", "KnowledgeCurator")
    _calling(monkeypatch, rw.ReportSynthesizer, "synthesize", "ReportSynthesizer")
    _calling(monkeypatch, rw.DraftReviewer, "review", "DraftReviewer")
    client = rw.create_llm_client
    monkeypatch.setattr(
        rw, "create_llm_client", lambda config: TracedProviderClient(client(config))
    )
    return rw.ReportWriter(report_tests.CONFIG)


def test_report_writer_run_is_one_trace(tmp_path, report_writer, spans):
    report = report_writer.run(report_tests.make_spec(tmp_path), tmp_path / "workspace")
    assert [s.id for s in report.sections] == ["roof", "summary"]
    # run() calls the three stages: they join its run and make no spans of their own.
    _one_run(spans, "ReportWriter.run", ["VisionParser", "KnowledgeCurator", "ReportSynthesizer"])


def test_report_writer_stages_run_alone_are_each_a_trace(tmp_path, report_writer, spans):
    spec, workspace = report_tests.make_spec(tmp_path), tmp_path / "workspace"
    report_writer.normalize(spec, workspace)
    report_writer.curate(spec, workspace)
    report_writer.synthesize(spec, workspace)
    report_writer.proofread(spec, workspace)
    report_writer.rebuild(spec, workspace)  # no model call: no run

    runs = [s for s in spans() if s.attributes.get("gaik.event.class") == "module_run"]
    assert [r.name for r in runs] == [
        "ReportWriter.normalize",
        "ReportWriter.curate",
        "ReportWriter.synthesize",
        "ReportWriter.proofread",
    ]
    assert len({r.context.trace_id for r in runs}) == 4
    calls = [s for s in spans() if s.attributes.get("gaik.event.class") == "llm_call"]
    assert [c.parent.span_id for c in calls] == [r.context.span_id for r in runs]
    assert {c.attributes["gaik.module.name"] for c in calls} == {"ReportWriter"}


def test_report_writer_single_call_names_the_module_as_the_component(
    tmp_path, report_writer, spans
):
    report = report_writer.run(
        report_tests.make_spec(tmp_path), tmp_path / "workspace", mode="single_call"
    )
    assert [s.id for s in report.sections] == ["roof", "summary"]
    _one_run(spans, "ReportWriter.run", ["VisionParser", "ReportWriter"])


def test_report_writer_is_unchanged_without_tracing(tmp_path, monkeypatch, report_writer, off):
    monkeypatch.setitem(sys.modules, "opentelemetry", None)
    spec = report_tests.make_spec(tmp_path)
    curact = report_writer.run(spec, tmp_path / "curact")
    single = report_writer.run(spec, tmp_path / "single", mode="single_call")
    assert [s.text for s in curact.sections] == ["Body of roof.", "Body of summary."]
    assert [s.id for s in single.sections] == ["roof", "summary"]


def test_report_writer_run_fails_as_before_and_marks_the_run(tmp_path, report_writer, spans):
    with pytest.raises(ValueError, match="Unknown mode"):
        report_writer.run(report_tests.make_spec(tmp_path), tmp_path / "workspace", mode="other")
    run = _one_run(spans, "ReportWriter.run", [])
    assert run.attributes["error.type"] == "builtins.ValueError"


def test_report_writer_run_reaches_the_real_curator_s_worker_threads(
    tmp_path, monkeypatch, report_writer, spans
):
    # The real KnowledgeCurator, not the stand-in: it curates each section in a thread of
    # its own pool, which does not inherit the run.
    rw, kc = report_tests.rw, curator_tests.kc
    quote = curator_tests._answer(curator_tests._unit("Text of notes.txt."))
    client = curator_tests._FakeClient({"roof": [quote], "yard": [quote]})
    threads = []
    answer = client.chat_parsed

    def chat_parsed(messages, response_format, **kwargs):
        threads.append(threading.current_thread())
        return answer(messages, response_format, **kwargs)

    client.chat_parsed = chat_parsed
    monkeypatch.setattr(kc, "create_llm_client", lambda config: TracedProviderClient(client))
    monkeypatch.setattr(rw, "KnowledgeCurator", kc.KnowledgeCurator)
    spec = report_tests.make_spec(tmp_path)
    spec.sections.insert(1, SectionSpec(id="yard", title="Yard", instructions="Describe the yard."))

    report = report_writer.run(spec, tmp_path / "workspace")

    assert [s.id for s in report.sections] == ["roof", "yard", "summary"]
    assert len(threads) == 2 and threading.main_thread() not in threads
    _one_run(
        spans,
        "ReportWriter.run",
        ["VisionParser", "KnowledgeCurator", "KnowledgeCurator", "ReportSynthesizer"],
    )
