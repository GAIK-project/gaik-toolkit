"""OpenTelemetry spans for a software module's run (gaik.observability.tracing).

Spans are read back through the in-memory exporter of
``test_observability_tracing``. No network.
"""

from __future__ import annotations

import contextvars
import inspect
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
from gaik.observability import component_scope, in_module_run, llm_span, module_span, tracing
from gaik.software_components.llm.base import ChatResponse
from gaik.software_components.llm.traced_client import TracedProviderClient

from . import test_observability_tracing as tracing_tests

# The in-memory exporter and its fixtures are shared with the tracing tests.
spans, off = tracing_tests.spans, tracing_tests.off
trace, needs_otel, _values = tracing_tests.trace, tracing_tests.needs_otel, tracing_tests._values
needs_exporter = tracing_tests.needs_exporter

SECRET = "Matti Virtanen, henkilötunnus 010101-123X"

#: Every attribute a module_run span may carry; anything else is a leak to look at.
RUN_ALLOWED = {
    "gaik.event.class",
    "gaik.module.name",
    "gaik.module.operation",
    "gaik.module.version",
    "error.type",
}


def _runs(finished) -> list:
    return [s for s in finished() if s.attributes.get("gaik.event.class") == "module_run"]


def test_a_run_is_one_span_named_after_the_module_and_its_method(spans):
    with module_span("RAGWorkflow", "index_documents") as run:
        assert run.module == "RAGWorkflow"
        assert run.recording
        assert not run.ended
    assert run.ended

    (span,) = spans()
    assert span.name == "RAGWorkflow.index_documents"
    assert span.kind is trace.SpanKind.INTERNAL
    assert dict(span.attributes) == {
        "gaik.event.class": "module_run",
        "gaik.module.name": "RAGWorkflow",
        "gaik.module.operation": "index_documents",
        "gaik.module.version": tracing._gaik_version(),
    }
    assert span.status.status_code is trace.StatusCode.UNSET


def test_the_operation_is_run_unless_named(spans):
    with module_span("AudioToStructuredData"):
        pass
    (span,) = spans()
    assert span.name == "AudioToStructuredData.run"
    assert span.attributes["gaik.module.operation"] == "run"


def test_a_run_inside_a_run_joins_it_and_makes_no_span(spans):
    with module_span("ReportWriter", "run") as outer:
        with module_span("ReportWriter", "normalize") as inner:
            assert inner is outer
        assert not outer.ended  # the inner block does not end the outer run
        with module_span("RAGWorkflow", "ask") as other:
            assert other is outer
    (span,) = spans()
    assert span.name == "ReportWriter.run"


def test_a_run_after_a_run_is_a_span_of_its_own(spans):
    with module_span("RAGWorkflow", "index_documents"):
        pass
    with module_span("RAGWorkflow", "ask"):
        pass
    first, second = spans()
    assert [first.name, second.name] == ["RAGWorkflow.index_documents", "RAGWorkflow.ask"]
    assert first.context.trace_id != second.context.trace_id
    assert tracing._current_run.get() is None


def test_a_failing_run_raises_its_own_exception_and_records_only_the_type(spans):
    error = ValueError(SECRET)
    with pytest.raises(ValueError) as raised:
        with module_span("DocumentsToStructuredData"):
            raise error
    assert raised.value is error

    (span,) = spans()
    assert set(span.attributes) <= RUN_ALLOWED
    assert span.attributes["error.type"] == "builtins.ValueError"
    assert span.status.status_code is trace.StatusCode.ERROR
    assert not span.status.description
    assert not span.events  # no exception event, which would carry the message
    assert "Matti" not in _values(span)
    assert tracing._current_run.get() is None


def test_as_a_decorator_it_wraps_each_call_and_keeps_the_signature(spans):
    class Module:
        @module_span("AudioToStructuredData")
        def run(self, file_path: str, *, user_requirements: str = "") -> str:
            """Docstring kept."""
            assert tracing._open_run().module == "AudioToStructuredData"
            return f"{file_path}:{user_requirements}"

    module = Module()
    assert module.run("a.mp3", user_requirements="x") == "a.mp3:x"
    assert module.run("b.mp3") == "b.mp3:"
    assert Module.run.__doc__ == "Docstring kept."
    assert list(inspect.signature(Module.run).parameters) == [
        "self",
        "file_path",
        "user_requirements",
    ]
    first, second = spans()
    assert first.name == second.name == "AudioToStructuredData.run"
    assert first.context.span_id != second.context.span_id


def test_without_opentelemetry_a_run_is_a_no_op(monkeypatch, off):
    monkeypatch.setitem(sys.modules, "opentelemetry", None)

    @module_span("ReportWriter")
    def run(value):
        return value * 2

    assert run(21) == 42
    with module_span("ReportWriter") as handle:
        assert not handle.recording
        assert handle.stream("answer") == "answer"
    assert tracing._get_tracer() is None
    assert tracing._current_run.get() is None


@needs_otel
def test_with_tracing_disabled_a_run_makes_no_span(monkeypatch, spans):
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    tracing._reset_for_tests()
    with module_span("ReportWriter") as run:
        assert not run.recording
    assert spans() == ()


def test_a_fault_in_the_instrumentation_never_reaches_the_module(monkeypatch, spans):
    def broken(*args, **kwargs):
        raise RuntimeError("tracer fault")

    monkeypatch.setattr(tracing._get_tracer(), "start_span", broken)
    with module_span("RAGWorkflow", "ask") as run:
        result = "answered"
        assert not run.recording
    assert result == "answered"
    assert _runs(spans) == []


def test_a_fault_while_ending_a_run_never_reaches_the_module(monkeypatch, spans):
    def broken():
        raise RuntimeError("end fault")

    with module_span("RAGWorkflow", "ask") as run:
        monkeypatch.setattr(run._span, "end", broken)
    assert run.ended


# -- the model calls of a run -------------------------------------------------


def _calls(finished) -> list:
    return [s for s in finished() if s.attributes.get("gaik.event.class") == "llm_call"]


def test_a_call_in_a_run_carries_the_module_and_nests_under_the_run(spans):
    with module_span("AudioToStructuredData"):
        with llm_span("Transcriber", provider="openai", model="whisper-1"):
            pass
        with llm_span("DataExtractor", provider="openai", model="gpt-4.1"):
            pass

    (run,) = _runs(spans)
    transcribe, extract = _calls(spans)
    for call, component in ((transcribe, "Transcriber"), (extract, "DataExtractor")):
        assert call.attributes["gaik.module.name"] == "AudioToStructuredData"
        assert call.attributes["gaik.component.name"] == component
        assert call.parent.span_id == run.context.span_id
        assert call.context.trace_id == run.context.trace_id


def test_a_call_outside_a_run_names_no_module(spans):
    with module_span("AudioToStructuredData"):
        pass
    with llm_span("DataExtractor", provider="openai", model="gpt-4.1"):
        pass
    (call,) = _calls(spans)
    assert "gaik.module.name" not in call.attributes
    assert call.parent is None


def test_a_call_made_after_its_run_has_ended_names_no_module(spans):
    # A context copied while the run was open still holds it afterwards.
    with module_span("AudioToStructuredData") as run:
        kept = contextvars.copy_context()
    assert run.ended

    def later():
        with llm_span("DataExtractor", provider="openai", model="gpt-4.1"):
            pass
        with module_span("RAGWorkflow", "ask"):  # a new run, not a join of the ended one
            pass

    kept.run(later)
    (call,) = _calls(spans)
    assert "gaik.module.name" not in call.attributes
    assert [r.name for r in _runs(spans)] == ["AudioToStructuredData.run", "RAGWorkflow.ask"]


def test_a_context_copied_during_a_run_stays_out_of_it_while_its_stream_is_read(spans):
    # The run has ended, but another thread is producing a chunk of the stream the
    # run passed on: the run is current there, and only there.
    producing, release = threading.Event(), threading.Event()

    def answer():
        producing.set()
        release.wait(5)
        yield "Asiakas "

    with module_span("RAGWorkflow", "ask") as run:
        kept = contextvars.copy_context()
        stream = run.stream(answer())
    assert run.ended
    reader = threading.Thread(target=lambda: list(stream))
    reader.start()

    def later():
        with llm_span("DataExtractor", provider="openai", model="gpt-4.1"):
            pass
        with module_span("AudioToStructuredData"):  # a new run, not a join of the ended one
            pass

    try:
        assert producing.wait(5)
        kept.run(later)
    finally:
        release.set()
        reader.join(5)
    (call,) = _calls(spans)
    assert "gaik.module.name" not in call.attributes
    assert [r.name for r in _runs(spans)] == ["RAGWorkflow.ask", "AudioToStructuredData.run"]


@pytest.mark.parametrize("inner", ["bound call", "stream chunk"])
def test_a_context_copied_in_a_nested_block_of_the_run_keeps_it_while_the_run_s_block_is_open(
    inner, spans
):
    # A bound function called in the run's own thread, or a chunk of the run's
    # stream read inside its block, opens the run again inside its block.
    kept = []

    def copy():
        kept.append(contextvars.copy_context())
        yield "Asiakas "

    with module_span("AudioToStructuredData") as run:
        if inner == "bound call":
            run.bind(lambda: list(copy()))()
        else:
            next(run.stream(copy()))
        kept[0].run(_call, "DataExtractor")  # the inner block has ended
    kept[0].run(_call, "KnowledgeCurator")  # and now the run's block too

    inside, after = _calls(spans)
    assert inside.attributes["gaik.module.name"] == "AudioToStructuredData"
    assert "gaik.module.name" not in after.attributes


def test_a_context_copied_in_another_run_s_stream_chunk_names_neither_run(spans):
    # The ended run's stream is read inside a second run's block. A context copied
    # in a chunk has the first run's span current: after the chunk it must not take
    # the second run's name for calls that would nest in the first run's trace.
    kept = []

    def copy():
        kept.append(contextvars.copy_context())
        yield "Asiakas "

    with module_span("RAGWorkflow", "ask") as first:
        stream = first.stream(copy())
    with module_span("ReportWriter"):
        next(stream)
        kept[0].run(_call, "DataExtractor")

    (call,) = _calls(spans)
    assert "gaik.module.name" not in call.attributes
    assert call.parent.span_id == _runs(spans)[0].context.span_id  # RAGWorkflow.ask


def test_a_context_copied_in_a_run_s_callback_inside_another_run_s_chunk_keeps_the_run(spans):
    # The second run reads the first run's stream, whose chunk calls back into
    # the second run: a context copied there has the second run's span current.
    kept = []

    def answer():
        callback()
        yield "Asiakas "

    with module_span("RAGWorkflow", "ask") as first:
        stream = first.stream(answer())
    with module_span("ReportWriter") as second:
        callback = second.bind(lambda: kept.append(contextvars.copy_context()))
        next(stream)
        kept[0].run(_call, "DataExtractor")

    (call,) = _calls(spans)
    assert call.attributes["gaik.module.name"] == "ReportWriter"
    assert call.parent.span_id == _runs(spans)[1].context.span_id  # ReportWriter.run


def test_work_bound_to_the_run_in_a_copied_context_keeps_it_after_the_run_s_block(spans):
    # asyncio.to_thread copies the context, so the bound work starts with the run's
    # block in it, and outlives that block.
    started, release = threading.Event(), threading.Event()

    def work():
        started.set()
        release.wait(5)
        return _call("DataExtractor")

    with module_span("AudioToStructuredData") as run:
        worker = threading.Thread(target=contextvars.copy_context().run, args=(run.bind(work),))
        worker.start()
        assert started.wait(5)
    release.set()
    worker.join(5)

    (call,) = _calls(spans)
    assert call.attributes["gaik.module.name"] == "AudioToStructuredData"


def test_a_call_in_a_run_that_is_not_recorded_names_no_module(monkeypatch, spans):
    # Tracing came on after the run started: the run has no span, so no trace shows it.
    start_run = tracing._start_run
    monkeypatch.setattr(tracing, "_start_run", lambda module, operation: None)
    with module_span("ReportWriter") as run:
        assert not run.recorded
        monkeypatch.setattr(tracing, "_start_run", start_run)
        with llm_span("KnowledgeCurator", provider="openai", model="gpt-4.1"):
            pass
        chunks = iter(["Asiakas ", "valittaa"])
        assert run.stream(chunks) is chunks  # a stream is passed on as it is
    (call,) = spans()
    assert "gaik.module.name" not in call.attributes
    assert call.parent is None


def test_a_call_in_a_joined_run_carries_the_outer_module(spans):
    with module_span("ReportWriter", "run"):
        with module_span("RAGWorkflow", "ask"):
            with llm_span("AnswerGenerator", provider="openai", model="gpt-4.1"):
                pass
    (call,) = _calls(spans)
    assert call.attributes["gaik.module.name"] == "ReportWriter"


def test_the_module_does_not_change_a_call_s_config_version(spans):
    with llm_span("DataExtractor", provider="openai", model="gpt-4.1"):
        pass
    with module_span("AudioToStructuredData"):
        with llm_span("DataExtractor", provider="openai", model="gpt-4.1"):
            pass
    outside, inside = _calls(spans)
    assert outside.attributes["gaik.config.version"] == inside.attributes["gaik.config.version"]


# -- work a run hands to threads ----------------------------------------------


def _call(component: str) -> str:
    with llm_span(component, provider="openai", model="gpt-4.1"):
        return component


def test_a_worker_thread_bound_to_the_run_carries_the_module(spans):
    with module_span("ReportWriter"), ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(in_module_run(_call), f"Curator{i}") for i in range(8)]
        assert [f.result() for f in futures] == [f"Curator{i}" for i in range(8)]

    (run,) = _runs(spans)
    calls = _calls(spans)
    assert len(calls) == 8
    for call in calls:
        assert call.attributes["gaik.module.name"] == "ReportWriter"
        assert call.parent.span_id == run.context.span_id
        assert call.context.trace_id == run.context.trace_id


def test_a_worker_thread_left_unbound_does_not_inherit_the_run(spans):
    # The limit in_module_run is there for: a thread starts with no run.
    with module_span("ReportWriter"), ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(_call, "KnowledgeCurator").result()
    (call,) = _calls(spans)
    assert "gaik.module.name" not in call.attributes
    assert call.parent is None


def test_binding_outside_a_run_gives_the_function_itself(spans):
    assert in_module_run(_call) is _call
    with module_span("ReportWriter"):
        bound = in_module_run(_call)
    assert bound is not _call
    assert bound.__name__ == "_call"


def test_a_bound_call_keeps_its_arguments_result_and_exception(spans):
    error = ValueError(SECRET)

    def work(value, *, fail=False):
        if fail:
            raise error
        return value

    with module_span("ReportWriter"), ThreadPoolExecutor(max_workers=1) as pool:
        bound = in_module_run(work)
        assert pool.submit(bound, 7).result() == 7
        with pytest.raises(ValueError) as raised:
            pool.submit(bound, 7, fail=True).result()
    assert raised.value is error
    (run,) = _runs(spans)
    assert "error.type" not in run.attributes  # the worker's error is the caller's to raise


def test_a_bound_call_leaves_the_worker_thread_without_a_run(spans):
    with module_span("ReportWriter"), ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(in_module_run(_call), "KnowledgeCurator").result()
        assert pool.submit(tracing._current_run.get).result() is None


def test_binding_gives_the_function_itself_while_tracing_is_off(monkeypatch, off):
    monkeypatch.setitem(sys.modules, "opentelemetry", None)
    with module_span("ReportWriter"), ThreadPoolExecutor(max_workers=1) as pool:
        assert in_module_run(_call) is _call  # nothing is put around the work
        assert pool.submit(in_module_run(_call), "KnowledgeCurator").result() == "KnowledgeCurator"


# -- a streamed answer read after the module's method has returned ------------


class _Answer:
    """A stream that makes one model call when first read, like a streamed answer."""

    def __init__(self, words=("Asiakas ", "valittaa ", "laskusta"), fail_at=None):
        self.words, self.fail_at = words, fail_at
        self.closed = False
        self.thrown = None

    def chunks(self):
        try:
            with llm_span("AnswerGenerator", provider="openai", model="gpt-4.1"):
                pass
            for index, word in enumerate(self.words):
                if index == self.fail_at:
                    raise ConnectionError(SECRET)
                try:
                    yield word
                except KeyError as error:
                    self.thrown = error
                    yield "recovered"
        finally:
            self.closed = True


def _ask(answer) -> tuple:
    """What a module's method does: open a run, pass the stream on, return."""
    with module_span("RAGWorkflow", "ask") as run:
        return run, run.stream(answer)


def test_a_run_ends_when_its_method_returns_and_the_streamed_answer_is_still_its_own(spans):
    answer = _Answer()
    run, stream = _ask(answer.chunks())
    assert run.ended  # nothing is kept open for the stream
    (span,) = _runs(spans)
    assert _calls(spans) == []  # the stream has not been read
    assert tracing._current_run.get() is None

    assert next(stream) == "Asiakas "
    assert tracing._current_run.get() is None  # current only while a chunk is produced
    assert list(stream) == ["valittaa ", "laskusta"]
    assert answer.closed

    (call,) = _calls(spans)
    assert call.attributes["gaik.module.name"] == "RAGWorkflow"
    assert call.attributes["gaik.component.name"] == "AnswerGenerator"
    assert call.parent.span_id == span.context.span_id
    assert call.context.trace_id == span.context.trace_id
    assert call.start_time >= span.end_time  # the run's duration does not include the streaming
    assert len(_runs(spans)) == 1 and span.status.status_code is trace.StatusCode.UNSET


def test_a_stream_closed_early_closes_the_stream(spans):
    answer = _Answer()
    run, stream = _ask(answer.chunks())
    assert next(stream) == "Asiakas "
    stream.close()
    assert answer.closed
    with pytest.raises(StopIteration):
        next(stream)


def test_a_stream_closed_before_its_first_read_closes_the_stream(spans):
    source = _Answer().chunks()
    run, stream = _ask(source)
    stream.close()  # a generator put around the stream would not pass this on
    with pytest.raises(StopIteration):
        next(source)
    with pytest.raises(StopIteration):
        next(stream)
    assert _calls(spans) == []


def test_an_exception_thrown_into_the_stream_reaches_the_stream(spans):
    answer = _Answer()
    run, stream = _ask(answer.chunks())
    assert next(stream) == "Asiakas "
    error = KeyError("retry")
    assert stream.throw(error) == "recovered"
    assert answer.thrown is error
    assert list(stream) == ["valittaa ", "laskusta"]


def test_an_exception_thrown_into_a_stream_before_its_first_read_is_raised_by_it(spans):
    run, stream = _ask(_Answer().chunks())
    with pytest.raises(TimeoutError) as raised:
        stream.throw(TimeoutError(SECRET))
    assert str(raised.value) == SECRET
    (span,) = _runs(spans)
    assert "error.type" not in span.attributes  # the run ended with its method, unfailed
    assert "Matti" not in _values(span)


def test_a_failing_stream_raises_its_own_exception(spans):
    run, stream = _ask(_Answer(fail_at=1).chunks())
    assert next(stream) == "Asiakas "
    with pytest.raises(ConnectionError) as raised:
        next(stream)
    assert str(raised.value) == SECRET
    for span in spans():
        assert "Matti" not in _values(span)


def test_a_stream_that_can_be_read_on_after_an_error_still_can(spans):
    class Retryable:
        """An iterator, not a generator: an error does not end it."""

        def __init__(self):
            self.steps = [1, TimeoutError("slow"), 3]
            self.usage = {"total_tokens": 7}

        def __iter__(self):
            return self

        def __next__(self):
            if not self.steps:
                raise StopIteration
            step = self.steps.pop(0)
            if isinstance(step, Exception):
                raise step
            return step

    def read(stream) -> list:
        seen = []
        while True:
            try:
                seen.append(next(stream))
            except TimeoutError:
                seen.append("timeout")
            except StopIteration:
                return seen

    _, relayed = _ask(Retryable())
    assert read(relayed) == read(Retryable()) == [1, "timeout", 3]
    _, relayed = _ask(Retryable())
    assert relayed.usage == {"total_tokens": 7}  # the stream's own attributes are still there
    with pytest.raises(AttributeError):
        relayed.missing


def test_an_answer_that_is_not_a_stream_is_returned_as_it_is(spans):
    result, chunks = object(), ["Asiakas ", "valittaa"]
    with module_span("RAGWorkflow", "ask") as run:
        assert run.stream("Asiakas valittaa") == "Asiakas valittaa"
        assert run.stream(result) is result
        assert run.stream(chunks) is chunks  # a list is an answer, not a stream to read later
        assert run.stream(None) is None


def test_a_stream_of_a_joined_run_is_the_outer_run_s(spans):
    with module_span("ReportWriter") as outer:
        _, stream = _ask(_Answer().chunks())
    assert outer.ended
    assert list(stream) == ["Asiakas ", "valittaa ", "laskusta"]
    (span,) = _runs(spans)
    (call,) = _calls(spans)
    assert span.name == "ReportWriter.run"
    assert call.attributes["gaik.module.name"] == "ReportWriter"
    assert call.parent.span_id == span.context.span_id


def test_a_stream_is_passed_on_untouched_while_tracing_is_off(monkeypatch, off):
    monkeypatch.setitem(sys.modules, "opentelemetry", None)
    chunks = _Answer().chunks()
    with module_span("RAGWorkflow", "ask") as run:
        assert run.stream(chunks) is chunks
    assert list(chunks) == ["Asiakas ", "valittaa ", "laskusta"]


# -- a run the application's sampler drops ------------------------------------


@needs_otel
def test_a_run_the_sampler_drops_takes_its_threads_and_its_stream_with_it(monkeypatch, spans):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.sdk.trace.sampling import Decision, ParentBased, Sampler, SamplingResult

    class DropTheRun(Sampler):
        """Keeps every new trace but a ReportWriter run's."""

        def should_sample(self, parent_context, trace_id, name, *args, **kwargs):
            dropped = name.startswith("ReportWriter")
            return SamplingResult(Decision.DROP if dropped else Decision.RECORD_AND_SAMPLE)

        def get_description(self):
            return "DropTheRun"

    kept = InMemorySpanExporter()
    provider = TracerProvider(sampler=ParentBased(root=DropTheRun()))
    provider.add_span_processor(SimpleSpanProcessor(kept))
    monkeypatch.setattr(tracing, "_get_tracer", lambda: provider.get_tracer("gaik"))

    with module_span("ReportWriter") as run, ThreadPoolExecutor(max_workers=1) as pool:
        assert not run.recorded and run.in_trace
        assert pool.submit(in_module_run(_call), "KnowledgeCurator").result() == "KnowledgeCurator"
        stream = run.stream(_Answer().chunks())
    assert list(stream) == ["Asiakas ", "valittaa ", "laskusta"]
    # Dropped with their run: not sent as traces of their own, with a fresh sampling decision.
    assert kept.get_finished_spans() == ()

    _call("DataExtractor")  # a call that belongs to no run is still kept
    (call,) = kept.get_finished_spans()
    assert call.attributes["gaik.component.name"] == "DataExtractor"
    assert "gaik.module.name" not in call.attributes


# -- the component of a call made through a client ----------------------------


def _client() -> TracedProviderClient:
    """A client as ``create_llm_client()`` returns it, answering without a network."""
    answer = ChatResponse(text="Asiakas valittaa", usage={}, model="gpt-4.1", provider="openai")
    return TracedProviderClient(
        SimpleNamespace(provider="openai", model="gpt-4.1", chat=lambda messages, **kw: answer)
    )


def test_a_client_call_in_a_component_scope_names_the_component(spans):
    client = _client()
    with component_scope("KnowledgeCurator"):
        client.chat([{"role": "user", "content": SECRET}])
    client.chat([{"role": "user", "content": SECRET}])

    inside, outside = _calls(spans)
    assert inside.attributes["gaik.component.name"] == "KnowledgeCurator"
    assert "gaik.component.name" not in outside.attributes
    assert tracing._current_component.get() is None


def test_a_call_that_names_its_component_keeps_its_own_name(spans):
    with component_scope("ReportWriter"):
        with llm_span("VisionParser", provider="openai", model="gpt-4.1"):
            pass
    (call,) = _calls(spans)
    assert call.attributes["gaik.component.name"] == "VisionParser"


def test_an_inner_component_scope_wins_and_the_outer_one_returns(spans):
    client = _client()
    with component_scope("ReportSynthesizer"):
        with component_scope("DraftReviewer"):
            client.chat([])
        client.chat([])
    review, write = _calls(spans)
    assert review.attributes["gaik.component.name"] == "DraftReviewer"
    assert write.attributes["gaik.component.name"] == "ReportSynthesizer"


def test_a_component_scope_is_left_when_its_block_fails(spans):
    with pytest.raises(ValueError):
        with component_scope("DraftReviewer"):
            raise ValueError(SECRET)
    assert tracing._current_component.get() is None
    assert spans() == ()  # a scope makes no span


def test_as_a_decorator_a_component_scope_names_each_call(spans):
    client = _client()

    class Reviewer:
        @component_scope("DraftReviewer")
        def review(self, draft: str) -> str:
            """Docstring kept."""
            return client.chat([{"role": "user", "content": draft}]).text

    assert Reviewer().review("x") == "Asiakas valittaa"
    assert Reviewer().review("y") == "Asiakas valittaa"
    assert Reviewer.review.__doc__ == "Docstring kept."
    assert list(inspect.signature(Reviewer.review).parameters) == ["self", "draft"]
    assert [c.attributes["gaik.component.name"] for c in _calls(spans)] == ["DraftReviewer"] * 2


def test_the_scope_s_component_is_part_of_the_call_s_config_version(spans):
    client = _client()
    client.chat([])
    with component_scope("DraftReviewer"):
        client.chat([])
    with llm_span("DraftReviewer", provider="openai", model="gpt-4.1"):
        pass
    unnamed, scoped, named = (c.attributes["gaik.config.version"] for c in _calls(spans))
    assert scoped == named != unnamed


def test_a_run_s_call_names_the_module_and_the_scope_s_component(spans):
    client = _client()
    with module_span("ReportWriter"):
        with component_scope("KnowledgeCurator"):
            client.chat([{"role": "user", "content": SECRET}])
    (call,) = _calls(spans)
    assert call.attributes["gaik.module.name"] == "ReportWriter"
    assert call.attributes["gaik.component.name"] == "KnowledgeCurator"
    assert "Matti" not in _values(call)


def test_a_component_scope_is_a_no_op_while_tracing_is_off(monkeypatch, off):
    monkeypatch.setitem(sys.modules, "opentelemetry", None)
    with component_scope("DraftReviewer"):
        result = "reviewed"
    assert result == "reviewed"
    assert tracing._current_component.get() is None


# -- sent by gaik itself, to the address a user sets --------------------------


@pytest.fixture
def receiver():
    """A local OTLP/HTTP receiver: the bodies posted to it. Loopback only."""
    bodies: list[bytes] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            bodies.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-protobuf")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", bodies
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _received(bodies: list[bytes]) -> list[tuple[str, object]]:
    """Every span in the posted bodies, with the service name it was sent under."""
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

    received = []
    for body in bodies:
        request = ExportTraceServiceRequest()
        request.ParseFromString(body)
        for resource_spans in request.resource_spans:
            resource = {a.key: a.value.string_value for a in resource_spans.resource.attributes}
            for scope_spans in resource_spans.scope_spans:
                received += [(resource.get("service.name"), span) for span in scope_spans.spans]
    return received


@needs_exporter
def test_with_an_endpoint_a_run_and_its_calls_are_sent_as_one_trace(monkeypatch, off, receiver):
    endpoint, bodies = receiver
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", endpoint)
    monkeypatch.setenv("OTEL_SERVICE_NAME", "gaik-module-test")
    before = trace.get_tracer_provider()
    client = _client()

    def curate(section: int) -> str:
        with component_scope("KnowledgeCurator"):
            return client.chat([{"role": "user", "content": SECRET}]).text

    @module_span("ReportWriter")
    def run() -> list[str]:
        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(in_module_run(curate), range(2)))

    try:
        assert run() == ["Asiakas valittaa"] * 2
        assert trace.get_tracer_provider() is before  # gaik's own provider, not the global one
        assert tracing._provider.force_flush()
    finally:
        if tracing._provider is not None:  # not when the run failed before gaik made it
            tracing._provider.shutdown()

    received = _received(bodies)
    assert {service for service, _ in received} == {"gaik-module-test"}
    names = sorted(span.name for _, span in received)
    assert names == ["ReportWriter.run", "chat gpt-4.1", "chat gpt-4.1"]
    (root,) = [span for _, span in received if span.name == "ReportWriter.run"]
    assert root.parent_span_id == b""
    for _, span in received:
        attributes = {a.key: a.value.string_value for a in span.attributes}
        assert attributes["gaik.module.name"] == "ReportWriter"
        assert span.trace_id == root.trace_id
        if span is not root:
            assert span.parent_span_id == root.span_id
            assert attributes["gaik.component.name"] == "KnowledgeCurator"
    assert all(b"Matti" not in body and b"010101" not in body for body in bodies)
