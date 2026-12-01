"""OpenTelemetry spans for a software module's run (gaik.observability.tracing).

Spans are read back through the in-memory exporter of
``test_observability_tracing``. No network.
"""

from __future__ import annotations

import contextvars
import gc
import inspect
import json
import os
import subprocess
import sys
import threading
import time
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
            assert tracing._current_run.get().module == "AudioToStructuredData"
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


def test_a_call_in_a_run_that_is_not_recorded_names_no_module(monkeypatch, spans):
    # Tracing came on after the run started: the run has no span, so no trace shows it.
    monkeypatch.setattr(tracing, "_start_run", lambda module, operation: None)
    with module_span("ReportWriter") as run:
        assert not run.recorded
        monkeypatch.undo()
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


def _waiting_runs() -> list:
    """The runs a stream still keeps open."""
    return [hold.run for hold in tracing._waiting]


def _ask(answer) -> tuple:
    """What a module's method does: open a run, pass the stream on, return."""
    with module_span("RAGWorkflow", "ask") as run:
        return run, run.stream(answer)


def test_a_streamed_answer_keeps_the_run_open_until_it_is_used_up(spans):
    answer = _Answer()
    run, stream = _ask(answer.chunks())
    assert not run.ended  # the method has returned, the stream has not been read
    assert _calls(spans) == []
    assert tracing._current_run.get() is None

    assert next(stream) == "Asiakas "
    assert not run.ended
    assert tracing._current_run.get() is None  # current only while a chunk is produced
    assert list(stream) == ["valittaa ", "laskusta"]
    assert run.ended and answer.closed

    (span,) = _runs(spans)
    (call,) = _calls(spans)
    assert call.attributes["gaik.module.name"] == "RAGWorkflow"
    assert call.parent.span_id == span.context.span_id
    assert span.end_time >= call.end_time
    assert span.status.status_code is trace.StatusCode.UNSET


def test_a_stream_closed_early_ends_the_run_and_closes_the_stream(spans):
    answer = _Answer()
    run, stream = _ask(answer.chunks())
    assert next(stream) == "Asiakas "
    stream.close()
    assert run.ended and answer.closed
    (span,) = _runs(spans)
    assert "error.type" not in span.attributes


def test_a_stream_dropped_unread_ends_the_run_when_gaik_next_starts_a_span(spans):
    answer = _Answer()
    run, stream = _ask(answer.chunks())
    dropped_after = time.time_ns()
    del stream
    gc.collect()
    dropped_before = time.time_ns()
    # Not in the collector, which reports the drop from anywhere: only noted there.
    assert not run.ended and len(tracing._dropped) == 1

    with llm_span("DataExtractor", provider="openai", model="gpt-4.1"):
        pass
    assert run.ended and not tracing._dropped and tracing._waiting == set()
    (span,) = _runs(spans)
    assert dropped_after <= span.end_time <= dropped_before  # it ended when it was dropped
    assert "gaik.module.stream.unfinished" not in span.attributes
    assert _calls(spans)[0].parent is None  # the span that settled it is not the run's


def test_a_half_read_stream_that_is_dropped_is_closed_as_part_of_its_run(spans):
    class Streamed:
        """An answer whose model call stays open while it is read, like a real stream."""

        def __init__(self):
            self.closed = 0

        def chunks(self):
            call = tracing.start_llm_span("AnswerGenerator", provider="openai", model="gpt-4.1")
            try:
                yield "Asiakas "
                yield "valittaa"
            finally:
                self.closed += 1
                call.end()

    answer = Streamed()
    run, stream = _ask(answer.chunks())
    assert next(stream) == "Asiakas "
    del stream  # dropped, not closed: a client that went away
    gc.collect()
    assert not run.ended and answer.closed == 0  # nothing runs inside the collector

    tracing._settle_dropped()
    assert run.ended and answer.closed == 1
    (span,) = _runs(spans)
    (call,) = _calls(spans)
    assert call.attributes["gaik.module.name"] == "RAGWorkflow"
    assert call.parent.span_id == span.context.span_id
    tracing._settle_dropped()
    assert answer.closed == 1 and len(_runs(spans)) == 1  # settled once


def test_a_stream_that_was_used_up_or_failed_is_not_closed_again(spans):
    class Counted:
        """An iterator, not a generator: its close() is its own to count."""

        def __init__(self, fail=False):
            self.left, self.fail, self.closed = ["Asiakas ", "valittaa"], fail, 0

        def __iter__(self):
            return self

        def __next__(self):
            if not self.left:
                raise StopIteration
            if self.fail:
                raise ConnectionError(SECRET)
            return self.left.pop(0)

        def close(self):
            self.closed += 1

    used_up = Counted()
    run, stream = _ask(used_up)
    assert list(stream) == ["Asiakas ", "valittaa"]
    del stream
    failed = Counted(fail=True)
    _, stream = _ask(failed)
    with pytest.raises(ConnectionError):
        next(stream)
    del stream
    closed_early = Counted()
    _, stream = _ask(closed_early)
    next(stream)
    stream.close()
    del stream
    dropped = Counted()
    _, stream = _ask(dropped)
    next(stream)
    del stream
    gc.collect()
    assert len(tracing._dropped) == 1  # only the one that was still open is noted
    tracing._settle_dropped()
    assert (used_up.closed, failed.closed, closed_early.closed, dropped.closed) == (0, 0, 1, 1)


def test_a_stream_kept_and_never_read_does_not_hold_the_run_for_ever(monkeypatch, spans):
    answer = _Answer()
    run, stream = _ask(answer.chunks())
    assert not run.ended and _waiting_runs() == [run]

    # Within the limit nothing happens when gaik starts its next span.
    with llm_span("DataExtractor", provider="openai", model="gpt-4.1"):
        pass
    assert not run.ended

    # Past the limit the next span that starts ends the run, and it is sent.
    monkeypatch.setattr(tracing, "_STREAM_IDLE_LIMIT", -1.0)
    with llm_span("DataExtractor", provider="openai", model="gpt-4.1"):
        pass
    assert run.ended and tracing._waiting == set()
    (span,) = _runs(spans)
    assert span.attributes["gaik.module.stream.unfinished"] is True
    assert set(span.attributes) <= RUN_ALLOWED | {"gaik.module.stream.unfinished"}
    assert span.status.status_code is trace.StatusCode.UNSET

    # The stream is still there to read, and its model call is still the run's.
    assert list(stream) == ["Asiakas ", "valittaa ", "laskusta"]
    assert answer.closed
    answered = [
        c for c in _calls(spans) if c.attributes["gaik.component.name"] == "AnswerGenerator"
    ]
    (call,) = answered
    assert call.attributes["gaik.module.name"] == "RAGWorkflow"
    assert call.parent.span_id == span.context.span_id
    assert len(_runs(spans)) == 1  # ended once


def test_a_stream_that_is_being_read_is_not_taken_for_an_abandoned_one(monkeypatch, spans):
    clock = [1000.0]
    monkeypatch.setattr(tracing, "_now", lambda: clock[0])  # gaik's clock only
    run, stream = _ask(_Answer().chunks())
    for expected in ("Asiakas ", "valittaa "):
        clock[0] += tracing._STREAM_IDLE_LIMIT - 1  # slow, but each chunk comes within the limit
        assert next(stream) == expected
        tracing._end_abandoned_runs()
        assert not run.ended
    clock[0] += tracing._STREAM_IDLE_LIMIT + 1  # then the reader goes away
    tracing._end_abandoned_runs()
    assert run.ended
    (span,) = _runs(spans)
    assert span.attributes["gaik.module.stream.unfinished"] is True


def test_a_run_whose_method_is_still_at_work_is_never_taken_for_an_abandoned_one(
    monkeypatch, spans
):
    monkeypatch.setattr(tracing, "_STREAM_IDLE_LIMIT", -1.0)
    with module_span("RAGWorkflow", "ask") as run:
        stream = run.stream(_Answer().chunks())
        with llm_span("Embedder", provider="openai", model="e", operation="embeddings"):
            pass  # a span starts while the stream waits: the method is still running
        assert not run.ended
        assert list(stream) == ["Asiakas ", "valittaa ", "laskusta"]
    assert run.ended and tracing._waiting == set()
    (span,) = _runs(spans)
    assert "gaik.module.stream.unfinished" not in span.attributes


def test_a_run_whose_stream_is_producing_a_chunk_is_never_taken_for_an_abandoned_one(
    monkeypatch, spans
):
    monkeypatch.setattr(tracing, "_STREAM_IDLE_LIMIT", -1.0)
    seen = []

    def slow_answer():
        # The chunk takes longer than the limit, and another span starts meanwhile.
        with llm_span("AnswerGenerator", provider="openai", model="gpt-4.1"):
            seen.append(run.ended)
        yield "Asiakas valittaa"

    run, stream = _ask(slow_answer())
    assert list(stream) == ["Asiakas valittaa"]
    assert seen == [False]
    assert run.ended
    (span,) = _runs(spans)
    assert "gaik.module.stream.unfinished" not in span.attributes


def test_the_wait_for_a_reader_starts_when_the_run_s_own_work_stops(monkeypatch, spans):
    clock = [1000.0]
    monkeypatch.setattr(tracing, "_now", lambda: clock[0])  # gaik's clock only
    limit = tracing._STREAM_IDLE_LIMIT
    with module_span("Pipeline") as run:
        stream = run.stream(_Answer().chunks())
        clock[0] += limit + 1  # the block goes on working for longer than the limit
    tracing._end_abandoned_runs()
    assert not run.ended  # its work has only just stopped: the reader has the whole limit

    clock[0] += limit - 1
    tracing._end_abandoned_runs()
    assert not run.ended
    assert next(stream) == "Asiakas "  # a chunk that took its time ...
    clock[0] += limit - 1
    tracing._end_abandoned_runs()
    assert not run.ended  # ... and the wait starts again after it

    clock[0] += 2
    tracing._end_abandoned_runs()
    assert run.ended
    (span,) = _runs(spans)
    assert span.attributes["gaik.module.stream.unfinished"] is True


def test_an_abandoned_run_ends_where_the_limit_ran_out_not_when_that_is_noticed(monkeypatch, spans):
    clock = [1000.0]
    monkeypatch.setattr(tracing, "_now", lambda: clock[0])  # gaik's clock only
    monkeypatch.setattr(tracing, "_STREAM_IDLE_LIMIT", 0.05)
    run, stream = _ask(_Answer().chunks())
    left_at = time.time_ns()
    time.sleep(0.3)  # nothing happens in the process for much longer than the limit
    clock[0] += 60
    tracing._end_abandoned_runs()

    assert run.ended
    (span,) = _runs(spans)
    lasted_after_last_use = (span.end_time - left_at) / 1e9
    assert lasted_after_last_use < 0.2  # the limit, not the 0.3 s until it was noticed
    assert span.end_time >= span.start_time


def test_a_finished_stream_leaves_no_run_waiting(spans):
    run, stream = _ask(_Answer().chunks())
    assert _waiting_runs() == [run]
    list(stream)
    assert tracing._waiting == set()
    closed_run, closed = _ask(_Answer().chunks())
    next(closed)
    closed.close()
    assert tracing._waiting == set()
    assert "gaik.module.stream.unfinished" not in _runs(spans)[0].attributes


def test_a_failing_stream_raises_its_own_exception_and_fails_the_run(spans):
    answer = _Answer(fail_at=1)
    run, stream = _ask(answer.chunks())
    assert next(stream) == "Asiakas "
    with pytest.raises(ConnectionError) as raised:
        next(stream)
    assert str(raised.value) == SECRET
    assert run.ended

    (span,) = _runs(spans)
    assert set(span.attributes) <= RUN_ALLOWED
    assert span.attributes["error.type"] == "builtins.ConnectionError"
    assert span.status.status_code is trace.StatusCode.ERROR
    assert "Matti" not in _values(span)


def test_an_exception_thrown_into_the_stream_reaches_the_stream(spans):
    answer = _Answer()
    run, stream = _ask(answer.chunks())
    assert next(stream) == "Asiakas "
    error = KeyError("retry")
    assert stream.throw(error) == "recovered"
    assert answer.thrown is error
    assert list(stream) == ["valittaa ", "laskusta"]
    assert run.ended


def test_a_stream_read_inside_the_method_ends_the_run_with_the_method(spans):
    with module_span("RAGWorkflow", "ask") as run:
        stream = run.stream(_Answer().chunks())
        assert list(stream) == ["Asiakas ", "valittaa ", "laskusta"]
        assert not run.ended  # the method is still running
    assert run.ended
    assert len(_runs(spans)) == 1


def test_two_streams_end_the_run_with_the_last_one(spans):
    with module_span("RAGWorkflow", "ask") as run:
        first, second = run.stream(_Answer().chunks()), run.stream(_Answer().chunks())
    list(first)
    assert not run.ended
    list(second)
    assert run.ended
    assert len(_runs(spans)) == 1


def test_an_answer_that_is_not_a_stream_is_returned_as_it_is(spans):
    result, chunks = object(), ["Asiakas ", "valittaa"]
    with module_span("RAGWorkflow", "ask") as run:
        assert run.stream("Asiakas valittaa") == "Asiakas valittaa"
        assert run.stream(result) is result
        assert run.stream(chunks) is chunks  # a list is an answer, not a stream to read later
        assert run.stream(None) is None
    assert run.ended


def test_a_stream_of_a_joined_run_holds_the_outer_run(spans):
    with module_span("ReportWriter") as outer:
        _, stream = _ask(_Answer().chunks())
    assert not outer.ended
    list(stream)
    assert outer.ended
    (span,) = _runs(spans)
    assert span.name == "ReportWriter.run"


def test_a_stream_is_passed_on_untouched_while_tracing_is_off(monkeypatch, off):
    monkeypatch.setitem(sys.modules, "opentelemetry", None)
    chunks = _Answer().chunks()
    with module_span("RAGWorkflow", "ask") as run:
        assert run.stream(chunks) is chunks
    assert list(chunks) == ["Asiakas ", "valittaa ", "laskusta"]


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


# -- streams dropped while other threads end their spans ----------------------

# A stream held only by a reference cycle is dropped by the garbage collector, in
# whichever thread it runs and wherever that thread is: here, with the collector
# running often, mostly inside the exporter, which holds a lock that is not
# re-entrant. Ending a span from there would wait for that lock for ever.
_DROPPED_STREAMS_SCRIPT = """
import gc, json, os, sys, threading, time
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

exporter = InMemorySpanExporter()
provider = TracerProvider()
provider.add_span_processor(SimpleSpanProcessor(exporter))
trace.set_tracer_provider(provider)

from gaik.observability import llm_span, module_span, tracing

ROUNDS, THREADS = int(sys.argv[1]), 4
gc.set_threshold(5)


def answer(half_read):
    call = tracing.start_llm_span("AnswerGenerator", provider="openai", model="m")
    try:
        yield "a"
        yield "b"
    finally:
        call.end()


class Holder:
    def __init__(self, stream):
        self.stream, self.me = stream, self


def worker(number):
    for round in range(ROUNDS):
        with module_span("RAGWorkflow", "ask") as run:
            stream = run.stream(answer(round % 2))
            if round % 2:
                next(stream)  # half read: its model call is open when it is dropped
            Holder(stream)
            del stream
        with llm_span("DataExtractor", provider="openai", model="m"):
            pass


threads = [threading.Thread(target=worker, args=(n,), daemon=True) for n in range(THREADS)]
for thread in threads:
    thread.start()
deadline = time.monotonic() + 90
for thread in threads:
    thread.join(timeout=max(0.0, deadline - time.monotonic()))
if any(thread.is_alive() for thread in threads):
    print(json.dumps({"hung": True}))
    sys.stdout.flush()
    os._exit(3)

gc.collect()
with llm_span("DataExtractor", provider="openai", model="m"):  # the next span settles the rest
    pass
finished = exporter.get_finished_spans()
runs = [s for s in finished if s.attributes.get("gaik.event.class") == "module_run"]
answers = [s for s in finished if s.attributes.get("gaik.component.name") == "AnswerGenerator"]
print(json.dumps({
    "hung": False,
    "runs": len(runs),
    "run_ids": len({s.context.span_id for s in runs}),
    "answers": len(answers),
    "answers_in_their_run": sum(1 for s in answers if s.parent is not None),
    "waiting": len(tracing._waiting),
}))
"""


@needs_otel
def test_streams_dropped_by_the_collector_never_hang_the_threads_that_end_spans(tmp_path):
    rounds = 4000  # with fewer the collector seldom runs at the wrong moment
    script = tmp_path / "dropped_streams.py"
    script.write_text(_DROPPED_STREAMS_SCRIPT)
    env = {k: v for k, v in os.environ.items() if not k.startswith("OTEL_")}

    done = subprocess.run(
        [sys.executable, str(script), str(rounds)],
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )

    assert done.returncode == 0, (done.stdout[-500:], done.stderr[-2000:])
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result == {
        "hung": False,
        "runs": 4 * rounds,  # every run ended ...
        "run_ids": 4 * rounds,  # ... once
        "answers": 2 * rounds,  # every half-read stream's call was closed ...
        "answers_in_their_run": 2 * rounds,  # ... as part of its run
        "waiting": 0,
    }


# -- streams closed or thrown into before their first read --------------------


def test_a_stream_closed_before_its_first_read_ends_the_run_and_closes_the_stream(spans):
    answer = _Answer()
    source = answer.chunks()
    run, stream = _ask(source)
    stream.close()  # the reader went away before reading; the stream object is kept
    assert run.ended and tracing._waiting == set()
    with pytest.raises(StopIteration):
        next(source)  # the stream itself was closed too
    with pytest.raises(StopIteration):
        next(stream)
    (span,) = _runs(spans)
    assert "error.type" not in span.attributes
    assert "gaik.module.stream.unfinished" not in span.attributes


def test_an_exception_thrown_into_a_stream_before_its_first_read_fails_the_run(spans):
    run, stream = _ask(_Answer().chunks())
    with pytest.raises(TimeoutError) as raised:
        stream.throw(TimeoutError(SECRET))
    assert str(raised.value) == SECRET
    assert run.ended and tracing._waiting == set()
    (span,) = _runs(spans)
    assert span.attributes["error.type"] == "builtins.TimeoutError"
    assert "Matti" not in _values(span)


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


# A run whose streamed answer is still referenced when the process exits. Python's own
# exit handling of weakref.finalize was set up first here, the order in which the run
# used to be lost: the provider shut down before anything ended the run.
_EXIT_SCRIPT = """
import weakref


class Early:
    pass


early = Early()
weakref.finalize(early, print, "an earlier finalizer")  # before gaik makes its provider

from gaik.observability import llm_span, module_span


def answer():
    with llm_span("AnswerGenerator", provider="openai", model="gpt-4.1"):
        pass
    yield "Asiakas valittaa"


with module_span("RAGWorkflow", "ask") as run:
    kept = run.stream(answer())  # never read, and still referenced at exit
"""


@needs_exporter
def test_a_run_whose_stream_is_still_open_at_exit_is_sent(tmp_path, receiver):
    endpoint, bodies = receiver
    script = tmp_path / "open_at_exit.py"
    script.write_text(_EXIT_SCRIPT)
    env = {k: v for k, v in os.environ.items() if not k.startswith("OTEL_")}
    env |= {"OTEL_EXPORTER_OTLP_ENDPOINT": endpoint, "OTEL_SERVICE_NAME": "gaik-exit-test"}

    done = subprocess.run(
        [sys.executable, str(script)], env=env, capture_output=True, text=True, timeout=120
    )

    assert done.returncode == 0, done.stderr[-2000:]
    assert [span.name for _, span in _received(bodies)] == ["RAGWorkflow.ask"]
