"""Each software module's run is one trace that names the module on its model calls.

The modules run for real, with the components that call a model swapped for
fakes that make the call's span as the real ones do. No network. Spans are
read back through the in-memory exporter of ``test_observability_tracing``.
"""

from __future__ import annotations

import gc
import importlib
import sys
from types import SimpleNamespace

import pytest
from gaik.observability import llm_span, tracing
from gaik.software_components.llm.traced_client import TracedProviderClient

from . import test_multi_source_report_generator as multi_source_tests
from . import test_observability_tracing as tracing_tests
from . import test_report_writer as report_tests

# The in-memory exporter and its fixtures are shared with the tracing tests.
spans, off = tracing_tests.spans, tracing_tests.off
trace, _values = tracing_tests.trace, tracing_tests._values
# The report writer's components, client and Pandoc replaced with fakes.
rec = report_tests.rec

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


# -- RAGWorkflow --------------------------------------------------------------


def _streamed_answer(words=("Asiakas ", "valittaa ", "laskusta")):
    """An answer stream that makes its model call when first read, as AnswerGenerator's does."""
    with llm_span("AnswerGenerator", provider="openai", model="gpt-4.1"):
        pass
    yield from words


def _rag(*, answer=None):
    module = importlib.import_module("gaik.software_modules.RAG_workflow.pipeline")
    workflow = object.__new__(module.RAGWorkflow)  # the components below stand in for __init__
    workflow.parser_kind = "vision"
    workflow.parser = SimpleNamespace(
        convert_doc_to_chunks_with_vision=_model_call("VisionParser", ["chunk"])
    )
    workflow.embedder = SimpleNamespace(embed=_model_call("Embedder", ([[0.1]], ["chunk"])))
    workflow.vector_store = SimpleNamespace(add=lambda *a: None, persist=False, persist_path=None)
    workflow.retriever = SimpleNamespace(search=_model_call("Embedder", ["chunk"]))
    workflow.answer_generator = SimpleNamespace(
        generate=answer or _model_call("AnswerGenerator", "Asiakas valittaa laskusta")
    )
    return workflow


def test_rag_workflow_index_documents_is_one_trace(spans):
    result = _rag().index_documents(["a.pdf", "b.pdf"])
    assert (result.num_documents, result.num_chunks) == (2, 2)
    _one_run(spans, "RAGWorkflow.index_documents", ["VisionParser", "VisionParser", "Embedder"])


def test_rag_workflow_ask_is_one_trace(spans):
    result = _rag().ask(SECRET, stream=False)
    assert result.answer == "Asiakas valittaa laskusta"
    assert result.documents == ["chunk"]
    _one_run(spans, "RAGWorkflow.ask", ["Embedder", "AnswerGenerator"])


def test_rag_workflow_indexing_and_asking_are_two_traces(spans):
    workflow = _rag()
    workflow.index_documents(["a.pdf"])
    workflow.ask(SECRET, stream=False)
    runs = [s for s in spans() if s.attributes.get("gaik.event.class") == "module_run"]
    assert [r.name for r in runs] == ["RAGWorkflow.index_documents", "RAGWorkflow.ask"]
    assert runs[0].context.trace_id != runs[1].context.trace_id


def test_rag_workflow_streamed_answer_belongs_to_the_run_of_its_question(spans):
    result = _rag(answer=lambda *args, **kwargs: _streamed_answer()).ask(SECRET)
    # The method has returned; the answer's model call is made when the stream is read.
    recorded = spans()
    assert [s.attributes.get("gaik.component.name") for s in recorded] == ["Embedder"]
    assert "".join(result.answer) == "Asiakas valittaa laskusta"
    _one_run(spans, "RAGWorkflow.ask", ["Embedder", "AnswerGenerator"])


def test_rag_workflow_streamed_answer_never_read_still_ends_the_run(spans):
    result = _rag(answer=lambda *args, **kwargs: _streamed_answer()).ask(SECRET)
    del result
    gc.collect()
    _one_run(spans, "RAGWorkflow.ask", ["Embedder"])


def test_rag_workflow_is_unchanged_without_tracing(monkeypatch, off):
    monkeypatch.setitem(sys.modules, "opentelemetry", None)
    stream = _streamed_answer()
    workflow = _rag(answer=lambda *args, **kwargs: stream)
    assert workflow.index_documents(["a.pdf"]).num_chunks == 1
    result = workflow.ask(SECRET)
    assert result.answer is stream  # the generator's own stream, not a wrapper
    assert "".join(result.answer) == "Asiakas valittaa laskusta"


def test_rag_workflow_ask_fails_as_before_and_marks_the_run(spans):
    error = RuntimeError(SECRET)

    def search(*args, **kwargs):
        raise error

    workflow = _rag()
    workflow.retriever = SimpleNamespace(search=search)
    with pytest.raises(RuntimeError) as raised:
        workflow.ask(SECRET)
    assert raised.value is error
    run = _one_run(spans, "RAGWorkflow.ask", [])
    assert run.attributes["error.type"] == "builtins.RuntimeError"


# -- ReportWriter -------------------------------------------------------------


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
    report_writer.rebuild(spec, workspace)  # no model call: no run

    runs = [s for s in spans() if s.attributes.get("gaik.event.class") == "module_run"]
    assert [r.name for r in runs] == [
        "ReportWriter.normalize",
        "ReportWriter.curate",
        "ReportWriter.synthesize",
    ]
    assert len({r.context.trace_id for r in runs}) == 3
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


# -- MultiSourceReportGenerator -----------------------------------------------

REPORT_SECTIONS = [
    {"title": "Background", "instructions": "Describe context."},
    {"title": "Findings", "instructions": "List findings."},
]


def _multi_source(monkeypatch, tmp_path, client, **options):
    """Run the generator on one text source with ``client`` wrapped as a real one is."""
    msrg = multi_source_tests.msrg
    monkeypatch.setattr(msrg, "create_llm_client", lambda config: TracedProviderClient(client))
    (tmp_path / "src.txt").write_text(SECRET, encoding="utf-8")
    return multi_source_tests._gen().run(
        input_paths=[tmp_path / "src.txt"],
        sections=REPORT_SECTIONS,
        report_title="My Report",
        output_dir=tmp_path / "out",
        **options,
    )


def test_multi_source_report_generator_run_is_one_trace(monkeypatch, tmp_path, spans):
    result = _multi_source(monkeypatch, tmp_path, multi_source_tests._FakeClient())
    assert [s.title for s in result.sections] == ["Background", "Findings"]
    # The whole report is one writer call, made by the module itself.
    _one_run(spans, "MultiSourceReportGenerator.run", ["MultiSourceReportGenerator"])


def test_multi_source_report_generator_agentic_run_is_one_trace(monkeypatch, tmp_path, spans):
    pytest.importorskip("langgraph")
    from . import test_multi_source_report_generator_agentic as agentic_tests

    client = agentic_tests._FakeClient(review_mode="none")
    result = _multi_source(monkeypatch, tmp_path, client, agentic=True)
    assert [s.title for s in result.sections] == ["Background", "Findings"]
    assert len(client.draft_calls) == 2
    # Each section is written and reviewed in the graph's own threads; all of it is the run's.
    calls = [s for s in spans() if s.attributes.get("gaik.event.class") == "llm_call"]
    assert len(calls) >= 4
    _one_run(spans, "MultiSourceReportGenerator.run", ["MultiSourceReportGenerator"] * len(calls))


def test_multi_source_report_generator_a_component_keeps_its_own_name(monkeypatch, tmp_path, spans):
    msrg = multi_source_tests.msrg
    monkeypatch.setattr(
        msrg.MultiSourceReportGenerator,
        "_extract_content",
        lambda self, path, **kwargs: _model_call("VisionParser", "Parsed text.")(),
    )
    _multi_source(monkeypatch, tmp_path, multi_source_tests._FakeClient())
    _one_run(
        spans, "MultiSourceReportGenerator.run", ["VisionParser", "MultiSourceReportGenerator"]
    )


def test_multi_source_report_generator_is_unchanged_without_tracing(monkeypatch, tmp_path, off):
    monkeypatch.setitem(sys.modules, "opentelemetry", None)
    result = _multi_source(monkeypatch, tmp_path, multi_source_tests._FakeClient())
    assert "Body for Background." in result.markdown
    assert result.usage.get("total_tokens") == 3
    assert tracing._current_component.get() is None


def test_multi_source_report_generator_run_fails_as_before_and_marks_the_run(
    monkeypatch, tmp_path, spans
):
    with pytest.raises(ValueError):
        multi_source_tests._gen().run(input_paths=[tmp_path / "src.txt"], sections=[])
    run = _one_run(spans, "MultiSourceReportGenerator.run", [])
    assert run.attributes["error.type"] == "builtins.ValueError"
    assert tracing._current_component.get() is None
