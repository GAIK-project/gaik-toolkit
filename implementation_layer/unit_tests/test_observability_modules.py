"""Each software module's run is one trace that names the module on its model calls.

The modules run for real, with the components that call a model swapped for
fakes that make the call's span as the real ones do. No network. Spans are
read back through the in-memory exporter of ``test_observability_tracing``.
ReportWriter, which needs more extras, is in ``test_observability_report_writer``.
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
    # A plain import: a module that cannot be loaded must fail its tests, not skip them.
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
    # A plain import: a module that cannot be loaded must fail its tests, not skip them.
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


def _chunk():
    """A chunk as the parsers return it: text and metadata."""
    return SimpleNamespace(page_content="chunk", metadata={})


def _rag(*, answer=None):
    # A plain import: a module that cannot be loaded must fail its tests, not skip them.
    module = importlib.import_module("gaik.software_modules.RAG_workflow.pipeline")
    workflow = object.__new__(module.RAGWorkflow)  # the components below stand in for __init__
    workflow.parser_kind = "vision"

    def parse(*args, **kwargs):
        # Fresh chunks for each file: indexing writes each chunk's document_id.
        return _model_call("VisionParser", [_chunk()])(*args, **kwargs)

    workflow.parser = SimpleNamespace(convert_doc_to_chunks_with_vision=parse)
    workflow.embedder = SimpleNamespace(embed=_model_call("Embedder", ([[0.1]], [_chunk()])))
    workflow.vector_store = SimpleNamespace(add=lambda *a: None, persist=False, persist_path=None)
    workflow.retriever = SimpleNamespace(search=_model_call("Embedder", ["chunk"]))
    generate = answer or _model_call("AnswerGenerator", "Asiakas valittaa laskusta")
    workflow.answer_generator = SimpleNamespace(
        generate_with_citations=lambda *a, **k: SimpleNamespace(
            answer=generate(*a, **k), citations=[], dropped_citations=[]
        )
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
    # The run has ended and been sent with its search call; the answer has not been asked for.
    assert sorted(s.name for s in spans()) == ["RAGWorkflow.ask", "chat gpt-4.1"]
    assert "".join(result.answer) == "Asiakas valittaa laskusta"
    _one_run(spans, "RAGWorkflow.ask", ["Embedder", "AnswerGenerator"])


def test_rag_workflow_run_ends_with_ask_also_when_the_answer_is_never_read(spans):
    result = _rag(answer=lambda *args, **kwargs: _streamed_answer()).ask(SECRET)
    _one_run(spans, "RAGWorkflow.ask", ["Embedder"])  # sent already: nothing waits for a reader
    del result


def _rag_on_the_real_answer_generator():
    """A RAGWorkflow whose AnswerGenerator is the real one, streaming from a fake OpenAI client."""
    pytest.importorskip("langchain_core")
    from gaik.software_components.RAG.answer_generator import AnswerGenerator

    from . import test_observability_component_calls as call_tests

    words = ["Laskun ", "summa ", "on 12."]
    chunks = [
        call_tests._ns(choices=[call_tests._ns(delta=call_tests._ns(content=word))])
        for word in words
    ]
    generator = AnswerGenerator(
        config={"provider": "openai", "api_key": "test-key", "model": "gpt-4.1"}, stream=True
    )
    generator.client = call_tests._raw_openai(call_tests._Calls(), iter(chunks), None)
    workflow = _rag()
    workflow.retriever = SimpleNamespace(search=_model_call("Embedder", SECRET))
    workflow.answer_generator = generator
    return workflow


def test_rag_workflow_streams_the_real_answer_generator_as_part_of_its_run(spans):
    # The whole chain as it runs for a user: the workflow's relay, the generator's own
    # stream and the span that stream makes when it is first read.
    result = _rag_on_the_real_answer_generator().ask("Mikä on laskun summa?")
    assert sorted(s.name for s in spans()) == ["RAGWorkflow.ask", "chat gpt-4.1"]
    assert "".join(result.answer) == "Laskun summa on 12."
    _one_run(spans, "RAGWorkflow.ask", ["Embedder", "AnswerGenerator"])


def test_rag_workflow_real_answer_dropped_half_read_is_closed_as_part_of_its_run(spans):
    result = _rag_on_the_real_answer_generator().ask("Mikä on laskun summa?")
    answer = result.answer
    assert next(answer) == "Laskun "
    del result, answer  # the reader went away: the stream is closed as Python closes it
    gc.collect()
    _one_run(spans, "RAGWorkflow.ask", ["Embedder", "AnswerGenerator"])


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
