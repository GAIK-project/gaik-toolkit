"""OpenTelemetry spans for gaik's LLM calls (optional ``gaik[otel]`` extra).

Each instrumented model call becomes one ``chat <model>`` span (``embeddings
<model>`` for an embedding call) with the OpenTelemetry GenAI names
(``gen_ai.*``) and gaik's own (``gaik.*``): which component made the call, the
software module it was made for, if any, the provider, model and settings,
tokens, an estimated cost and a configuration version. The settings are the
ones the request carries: the code that sends it reports them with
``record_request``, after the provider's own adjustments (a temperature a
reasoning model drops is left out), and the tokens the response reports with
``record_response``. Only lengths of the input and output are recorded, never
their text, and an error is recorded by its type, never its message.

Clients from ``create_llm_client()`` make these spans for every call (see
``gaik.software_components.llm.traced_client``); a component that opens its own
``llm_span`` around a call gets that span alone. A client does not know which
component called it: a component that has no ``llm_span`` of its own names
itself with ``component_scope``.

A software module's run is one ``<module>.<operation>`` span (``module_span``),
with the module's name, the operation and gaik's version. The model calls made
during the run nest under it, so a run is one trace, and each carries the
module's name (``gaik.module.name``). A run that returns a streamed answer
ends with the stream. A stream that is dropped, or kept and not read for ten
minutes (then marked ``gaik.module.stream.unfinished``), ends its run the next
time gaik starts a span or the process exits; the span's end is the moment of
the drop, or the moment the ten minutes ran out.

Enabled by the standard environment variables:

- ``OTEL_EXPORTER_OTLP_ENDPOINT`` (or ``OTEL_EXPORTER_OTLP_TRACES_ENDPOINT``):
  where spans go, e.g. ``http://127.0.0.1:4318``. gaik then exports its spans
  through a tracer provider of its own; it never sets the process-wide one, so
  an application keeps its own OpenTelemetry setup.
- ``OTEL_SERVICE_NAME``: the service the spans belong to.
- ``OTEL_RESOURCE_ATTRIBUTES``: extra resource attributes, e.g.
  ``gaik.run.id=...,gaik.config.blueprint_version=3``.
- ``OTEL_SDK_DISABLED=true`` turns gaik's spans off.

When spans are emitted:

- With the extra and an endpoint: through gaik's own exporter, as above.
- With the extra and no endpoint: to the application's tracer provider if it
  has set one, at any time, and otherwise dropped at no cost.
- Without the extra, when the application has set a real tracer provider of
  its own (an OpenTelemetry SDK ``TracerProvider``, say) as the global one, at
  any time: to that provider. An endpoint set for the application's own
  exporter (gRPC, say) does not change this.
- Never with the OpenTelemetry API alone, which other packages bring
  (chromadb, for one): its global provider is a proxy or no-op one until an
  application sets a real one, and gaik makes no spans until then. With an
  endpoint set but neither the extra nor an application provider, a warning
  says why.
- Never with ``OTEL_SDK_DISABLED=true``.

When no spans are emitted, every call here is a no-op and gaik behaves as
before. A fault in the instrumentation is logged and never reaches the caller.

If the collector cannot be reached, a short script waits up to the exporter's
timeout (``OTEL_EXPORTER_OTLP_TIMEOUT``, 10 s by default) when it exits, while
the spans still queued are flushed.

The ``gaik.*`` attribute names are a draft until the event schema v1.
"""

from __future__ import annotations

import atexit
import hashlib
import importlib.util
import json
import logging
import os
import threading
import time
import weakref
from collections import deque
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from functools import wraps
from typing import Any

from .pricing import lookup_price
from .providers import sdk_usage
from .usage import UsageRecord, build_usage_record

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_tracer: Any = None
_provider: Any = None  # gaik's own provider, when it exports by itself
_resolved = False
_extra: bool | None = None  # whether the gaik[otel] extra is installed, once known

#: The request settings a span records, by attribute name; any other key is left out.
#: Providers name the token limit differently; all three are the same setting.
_SETTINGS = {
    "temperature": "gen_ai.request.temperature",
    "top_p": "gen_ai.request.top_p",
    "top_k": "gen_ai.request.top_k",
    "max_tokens": "gen_ai.request.max_tokens",
    "max_completion_tokens": "gen_ai.request.max_tokens",
    "max_output_tokens": "gen_ai.request.max_tokens",
    "reasoning_effort": "gaik.request.reasoning_effort",
}

#: Cached input tokens a response reports, by the attribute that records them.
_CACHE_ATTRIBUTES = {
    "cache_read_input_tokens": "gen_ai.usage.cache_read.input_tokens",
    "cache_creation_input_tokens": "gen_ai.usage.cache_creation.input_tokens",
}

#: The open ``llm_span`` of this thread or task, for ``record_request``.
_current_call: ContextVar[LLMCallSpan | None] = ContextVar("gaik_llm_call", default=None)

#: The module run open in this thread or task; its calls carry the module's name.
_current_run: ContextVar[ModuleRun | None] = ContextVar("gaik_module_run", default=None)

#: The component the calls of this thread or task are made for, where a call does not say.
_current_component: ContextVar[str | None] = ContextVar("gaik_component", default=None)

#: Seconds a run waits for a streamed answer that nobody reads before its span is ended.
_STREAM_IDLE_LIMIT = 600.0

#: The streams that keep a run open. Looked over whenever a span starts, so a run whose
#: answer is kept and never read still ends, and is sent, in a process that goes on.
_waiting: set[_StreamHold] = set()
_waiting_lock = threading.RLock()

#: The streams whose reader dropped them, and when, until gaik next starts a span. The
#: garbage collector reports a dropped stream wherever it happens to run, also in a
#: thread that is ending another span and holds the exporter's lock: ending the run from
#: there would wait for that lock for ever. So the report only notes the stream here.
_dropped: deque[tuple[_StreamHold, int]] = deque()

#: Whether ``_settle_at_exit`` is registered: once, with the first stream that waits.
_exit_hook = False

#: gaik's provider names mapped to the GenAI convention's well-known values.
_GEN_AI_PROVIDER = {
    "openai": "openai",
    "azure": "azure.ai.openai",
    "anthropic": "anthropic",
    "anthropic_foundry": "anthropic",
    "claude": "anthropic",
    "google": "gcp.gemini",
    "vertex": "gcp.vertex_ai",
}


def _gaik_version() -> str:
    try:
        from gaik import __version__

        return __version__
    except Exception:  # pragma: no cover - only when gaik itself is half-imported
        return "unknown"


def _get_tracer() -> Any:
    """The tracer for gaik's spans, or ``None`` when tracing is off. Resolved once."""
    global _tracer, _resolved
    if _resolved:
        return _tracer
    with _lock:
        if _resolved:
            return _tracer
        try:
            _tracer = _resolve_tracer()
        except Exception:
            logger.debug("gaik tracing could not be set up", exc_info=True)
            _tracer = None
        _resolved = True
    return _tracer


def _resolve_tracer() -> Any:
    global _provider
    try:
        from opentelemetry import trace
    except ImportError:
        return None
    if os.getenv("OTEL_SDK_DISABLED", "").strip().lower() == "true":
        return None
    if not (
        os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    ):
        # The API's tracer follows whatever provider the application sets, even
        # later, and records nothing until then.
        return trace.get_tracer("gaik", _gaik_version())
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        # The API alone comes with other packages (chromadb, for one); the
        # exporter only with the extra. The endpoint may be the application's,
        # for its own exporter: gaik's spans then go to its provider, set now or
        # later, as without an endpoint. Say why no spans arrive when there is none.
        if not _app_provider_set():
            logger.warning(
                "An OTLP endpoint is set but gaik's OTLP exporter is not installed. gaik's "
                "spans go to the application's tracer provider once it sets one, and are "
                "dropped until then. Install gaik[otel] only to have gaik export them by "
                "itself instead."
            )
        return trace.get_tracer("gaik", _gaik_version())

    # Resource.create() reads OTEL_SERVICE_NAME and OTEL_RESOURCE_ATTRIBUTES, and
    # the exporter its endpoint, itself. The provider flushes on interpreter exit.
    provider = TracerProvider(resource=Resource.create({}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    _provider = provider
    return provider.get_tracer("gaik", _gaik_version())


def tracing_available() -> bool:
    """Whether gaik could make spans in this process, now or later.

    True when OpenTelemetry can be imported and ``OTEL_SDK_DISABLED`` is not
    set; ``tracing_enabled`` then tells whether spans are made now (the
    application may set its provider later). For the client wrapper, which is
    applied once, when a client is made. Never raises.
    """
    try:
        return _get_tracer() is not None
    except Exception:
        return False


def tracing_enabled() -> bool:
    """Whether gaik makes spans: tracing is not off, and the ``gaik[otel]`` extra
    is installed or the application has set a real global tracer provider.

    The OpenTelemetry API alone, which other packages bring, is not enough.
    True also when the spans are dropped because nothing collects them (the
    extra without an endpoint or an application provider);
    ``LLMCallSpan.recording`` tells. Never raises.
    """
    try:
        return _get_tracer() is not None and (_extra_installed() or _app_provider_set())
    except Exception:
        return False


def _extra_installed() -> bool:
    """Whether the OTLP exporter, which only the ``gaik[otel]`` extra brings, is present.

    Looked up once per process: packages do not come and go while it runs, and
    the lookup searches the installed packages, which costs on every model call.
    """
    global _extra
    if _extra is None:
        try:
            spec = importlib.util.find_spec("opentelemetry.exporter.otlp.proto.http")
            _extra = spec is not None
        except (ImportError, ValueError):
            _extra = False
    return _extra


def _app_provider_set() -> bool:
    """Whether the application has set a real global tracer provider.

    The API's default is a proxy provider, which stays a proxy until one is set,
    and the no-op provider (``DefaultTracerProvider`` in older API versions) is
    not real either; any other one is the application's (an SDK
    ``TracerProvider``, usually). Not cached: an application may set its
    provider at any time. False, logged at debug level, on an API version
    without a proxy provider, where gaik cannot tell. Never raises.
    """
    try:
        from opentelemetry import trace

        proxy = getattr(trace, "ProxyTracerProvider", None)
        if not isinstance(proxy, type):
            logger.debug("gaik cannot tell whether a tracer provider is set: no proxy provider")
            return False
        not_real = (proxy,) + tuple(
            kind
            for kind in (
                getattr(trace, "NoOpTracerProvider", None),
                getattr(trace, "DefaultTracerProvider", None),
            )
            if isinstance(kind, type)
        )
        return not isinstance(trace.get_tracer_provider(), not_real)
    except Exception:
        logger.debug("gaik could not look up the tracer provider", exc_info=True)
        return False


def in_llm_span() -> bool:
    """Whether an ``llm_span`` is open, and not yet ended, in this thread or task."""
    call = _current_call.get()
    return call is not None and not call.ended


def config_version(**fields: Any) -> str:
    """A stable id for a configuration: the same fields give the same id.

    The id is the first 16 hex characters of the SHA-256 of the fields as
    canonical JSON (sorted keys). ``None`` values are left out, so adding an
    unset option does not change the id. Values should be JSON types.
    """
    data = {k: v for k, v in fields.items() if v is not None}
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


class LLMCallSpan:
    """Handle for an open ``llm_span``; ``record`` adds the call's result."""

    def __init__(self, span: Any, identity: dict[str, Any] | None = None) -> None:
        self._span = span
        self._identity = identity or {}
        self._ended = False
        self._usage: UsageRecord | None = None
        self._cache: dict[str, int] = {}
        self._priced = True

    @property
    def ended(self) -> bool:
        """Whether ``end`` has been called."""
        return self._ended

    @property
    def recording(self) -> bool:
        """Whether the span is kept; skip work that only feeds the span when not."""
        try:
            return self._span is not None and self._span.is_recording()
        except Exception:
            return False

    def record_request(self, settings: Mapping[str, Any]) -> None:
        """Add the settings the request carries, and the config version they give.

        Only the known sampling options are kept (see ``_SETTINGS``); ``None``
        values are left out. Never raises.
        """
        if not self.recording:
            return
        try:
            kept = _known_settings(settings)
            attributes: dict[str, Any] = {_SETTINGS[k]: v for k, v in kept.items()}
            attributes["gaik.config.version"] = config_version(**self._identity, settings=kept)
            self._span.set_attributes(attributes)
        except Exception:
            logger.debug("gaik tracing could not record the request", exc_info=True)

    def record(
        self,
        usage: UsageRecord | None,
        *,
        input_length: int | None = None,
        output_length: int | None = None,
        response_model: str | None = None,
        thinking_reported: bool = True,
    ) -> None:
        """Add tokens, estimated cost, lengths and the response's model. Never raises.

        ``thinking_reported=False`` leaves the thinking tokens out rather than
        recording an unknown count as 0.
        """
        if not self.recording:
            return
        try:
            attributes: dict[str, Any] = {
                "gaik.input.length": input_length,
                "gaik.output.length": output_length,
                "gen_ai.response.model": response_model
                if isinstance(response_model, str)
                else None,
            }
            if usage is not None:
                attributes.update(
                    {
                        "gen_ai.usage.input_tokens": usage.input_tokens,
                        "gen_ai.usage.output_tokens": usage.output_tokens,
                        "gaik.usage.thinking_tokens": usage.thinking_tokens
                        if thinking_reported
                        else None,
                    }
                )
                # A model missing from the price table would read as a free call.
                if self._priced and lookup_price(usage.provider, usage.model) != (0.0, 0.0):
                    attributes["gaik.cost.usd"] = usage.cost_usd
                    attributes["gaik.cost.estimated"] = True
            self._span.set_attributes({k: v for k, v in attributes.items() if v is not None})
        except Exception:
            logger.debug("gaik tracing could not record a result", exc_info=True)

    def record_text(self, prompt: Any, output: Any = None) -> None:
        """Add the lengths of a call's prompt and answer, never the text. Never raises.

        ``prompt`` is measured by ``text_length``. ``output`` is the answer: a
        string, or a Pydantic model or parsed JSON value, measured as JSON;
        ``None`` leaves its length out. Measured only when the span is kept.
        """
        if not self.recording:
            return
        try:
            if output is None or isinstance(output, str):
                answer = output
            elif callable(getattr(output, "model_dump_json", None)):
                answer = output.model_dump_json()
            else:
                answer = json.dumps(output, ensure_ascii=False, default=str)
            self.record(
                None,
                input_length=text_length(prompt),
                output_length=None if answer is None else len(answer),
            )
        except Exception:
            logger.debug("gaik tracing could not measure a call", exc_info=True)

    def record_usage(
        self, usage: Mapping[str, Any] | None, *, response_model: str | None = None
    ) -> None:
        """Add the tokens a response reports, as ``sdk_usage`` gives them, and its model.

        Also takes ``prompt_tokens``/``completion_tokens``. The cost is
        estimated for the span's provider and model, with cached input at the
        base input price: cache reads cost less than that and Anthropic's
        cache writes more. Chat and embeddings calls only; audio is billed
        otherwise, so a transcription span has tokens but no cost. Responses
        within one span add up: a
        component that retries inside its span is billed for every attempt.
        Never raises.
        """
        if not self.recording:
            return
        try:
            counts = _token_counts(usage)
            if counts:
                record = build_usage_record(
                    self._identity.get("provider", ""), self._identity.get("model", ""), counts, 0.0
                )
                self._usage = record if self._usage is None else self._usage + record
                self._record_cache(usage)
            self.record(
                self._usage,
                response_model=response_model,
                thinking_reported=bool(usage) and _reports_thinking(usage),
            )
        except Exception:
            logger.debug("gaik tracing could not record the usage", exc_info=True)

    def _record_cache(self, usage: Mapping[str, Any]) -> None:
        for key, attribute in _CACHE_ATTRIBUTES.items():
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                self._cache[attribute] = self._cache.get(attribute, 0) + value
        if self._cache:
            self._span.set_attributes(self._cache)

    @contextmanager
    def active(self) -> Iterator[LLMCallSpan]:
        """Make this the current span and call inside the block.

        For a call that runs in pieces, such as a stream read chunk by chunk:
        spans made and settings recorded in the block land here. The block's
        exception passes through unchanged and unrecorded; ``fail`` records it.
        """
        token = _current_call.set(self)
        scope = _current(self._span)
        try:
            scope.__enter__()
        except Exception:
            logger.debug("gaik tracing could not make a span current", exc_info=True)
            scope = None
        try:
            yield self
        except BaseException as exc:
            _leave(scope, exc)
            raise
        else:
            _leave(scope, None)
        finally:
            _current_call.reset(token)

    def fail(self, exc: BaseException) -> None:
        """Mark the span failed with the exception's type, never its message. Never raises."""
        _fail(self._span, exc)

    def end(self) -> None:
        """End the span; a second call does nothing. Never raises."""
        if not self._ended:
            self._ended = True
            _end(self._span)


@contextmanager
def llm_span(
    component: str | None,
    *,
    provider: str,
    model: str,
    prompt_version: str | None = None,
    operation: str = "chat",
) -> Iterator[LLMCallSpan]:
    """Wrap one model call in a ``<operation> <model>`` span, the current span inside the block.

    ``provider`` is gaik's provider name and ``operation`` the GenAI operation:
    ``chat`` or ``embeddings``, or gaik's own ``transcription`` and
    ``text_to_speech`` for audio calls, which carry tokens but no cost (the
    price table holds text-model rates). The request's settings are added by
    ``record_request``, called where the request is sent. The call's own
    exception passes through unchanged; the span records only its type.
    """
    call = start_llm_span(
        component,
        provider=provider,
        model=model,
        prompt_version=prompt_version,
        operation=operation,
    )
    try:
        with call.active():
            yield call
    except BaseException as exc:
        call.fail(exc)
        raise
    finally:
        call.end()


def start_llm_span(
    component: str | None,
    *,
    provider: str,
    model: str,
    prompt_version: str | None = None,
    operation: str = "chat",
) -> LLMCallSpan:
    """Start a span like ``llm_span`` does, for a call that outlives one block.

    The span is not made current: wrap each piece of the call in
    ``LLMCallSpan.active()``, then call ``fail`` on an error and always ``end``.
    ``component`` may be ``None`` when the caller does not know it: the span
    then names the component of the ``component_scope`` it is made in, and
    leaves the attribute out when there is none.
    """
    if component is None:
        component = _current_component.get()
    identity = {
        "component": component,
        "version": _gaik_version(),
        "provider": provider,
        "model": model,
        "prompt_version": prompt_version,
    }
    call = LLMCallSpan(_start(identity, operation), identity)
    # The price table holds text-model rates; audio models would match them by prefix.
    call._priced = operation in ("chat", "embeddings")
    return call


@contextmanager
def component_scope(component: str) -> Iterator[None]:
    """Name the component the model calls in the block are made for.

    For a component that calls its ``ProviderClient`` without an ``llm_span``
    of its own: the client's span cannot know who called it, and takes the
    name from here. A call that names its component keeps its own name. Also a
    decorator: ``@component_scope("DraftReviewer")``, for a plain function or
    method only (see ``module_span``). Makes no span, and threads the block
    starts do not inherit it.
    """
    token = _current_component.set(component)
    try:
        yield
    finally:
        _current_component.reset(token)


class ModuleRun:
    """Handle for an open ``module_span``: one run of a software module."""

    def __init__(self, span: Any, module: str, operation: str) -> None:
        self._span = span
        self._module = module
        self._operation = operation
        self._recorded = _is_recording(span)
        self._guard = threading.Lock()
        self._holds = 1  # the opener's; each stream passed on through ``stream`` adds one
        self._closed = False
        self._ended = False
        self._entered = 0  # the ``active`` blocks open now, in any thread
        self._idle_since = 0.0  # when the run was last in use: its block, or a stream's chunk
        self._idle_since_ns = 0  # the same moment on the wall clock, for the span's end

    @property
    def module(self) -> str:
        """The module's name, as its calls carry it."""
        return self._module

    @property
    def ended(self) -> bool:
        """Whether the run's span has ended."""
        return self._ended

    @property
    def in_use(self) -> bool:
        """Whether the run is current somewhere right now: calls made there are its calls.

        True inside the block that opened it, in a thread bound to it and while
        a stream it passed on produces a chunk. False afterwards, also in a
        context that was copied while the run was open and still holds it.
        """
        return self._entered > 0

    @property
    def recorded(self) -> bool:
        """Whether the run's span was kept when the run started."""
        return self._recorded

    @property
    def recording(self) -> bool:
        """Whether the run's span is kept, and has not ended."""
        return _is_recording(self._span)

    @contextmanager
    def active(self) -> Iterator[ModuleRun]:
        """Make this the current run, and its span the current span, inside the block.

        Model calls made in the block carry the module's name and nest under
        the run's span. The block's exception passes through unchanged and
        unrecorded; ``fail`` records it.
        """
        token = _current_run.set(self)
        with self._guard:
            self._entered += 1
        scope = _current(self._span)
        try:
            scope.__enter__()
        except Exception:
            logger.debug("gaik tracing could not make a run's span current", exc_info=True)
            scope = None
        try:
            yield self
        except BaseException as exc:
            _leave(scope, exc)
            raise
        else:
            _leave(scope, None)
        finally:
            now, now_ns = _now(), time.time_ns()
            with self._guard:
                self._entered -= 1
                # The wait for a stream nobody reads starts when the run's own work stops.
                self._idle_since, self._idle_since_ns = now, now_ns
            _current_run.reset(token)

    def bind(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        """``fn`` as part of this run, for a thread the run's own thread starts.

        A thread does not inherit the run. The call's arguments, result and
        exceptions are ``fn``'s own.
        """

        @wraps(fn)
        def bound(*args: Any, **kwargs: Any) -> Any:
            with self.active():
                return fn(*args, **kwargs)

        return bound

    def stream(self, answer: Any) -> Any:
        """A streamed ``answer`` passed on as part of this run, which ends with it.

        For a module that returns a stream read after its method has returned:
        the run stays open until the stream is used up, closed, dropped or
        fails, and is current only while the stream produces a chunk. Only an
        iterator is a stream: a string, a list or any other answer, and any
        answer while the run is not kept, is returned as it is. Nothing is
        buffered. What comes back reads, closes and takes a thrown exception
        like a generator, and passes each on to the stream, also before its
        first read.

        A stream that is dropped, unread or half read, is closed and its run
        ended the next time gaik starts a span, with the moment it was dropped
        as the run's end. Not at once: the garbage collector reports the drop
        wherever it happens to run, where ending a span is not safe.

        A stream that is kept and not read does not hold the run for ever:
        once the run's own block has ended, ``_STREAM_IDLE_LIMIT`` seconds
        without a chunk end the run's span, marked
        ``gaik.module.stream.unfinished``. This too is done the next time gaik
        starts a span, with the moment the limit ran out as the span's end.
        Chunks read later still belong to the run.
        """
        if not isinstance(answer, Iterator) or not self.recording:
            return answer
        now, now_ns = _now(), time.time_ns()
        with self._guard:
            if self._ended:
                return answer
            self._holds += 1
            self._idle_since, self._idle_since_ns = now, now_ns
        hold = _StreamHold(self, answer)
        with _waiting_lock:
            _waiting.add(hold)
            _settle_at_exit_once()
        relay = _Relay(hold)
        # Dropped unread or half read: noted now, settled when gaik next starts a span.
        weakref.finalize(relay, _note_drop, hold)
        return relay

    def _close(self, stream: Any) -> None:
        """Let ``stream`` clean up as part of this run, as if it were closed directly."""
        closer = getattr(stream, "close", None)
        if callable(closer):
            with self.active():
                closer()

    def fail(self, exc: BaseException) -> None:
        """Mark the run failed with the exception's type, never its message. Never raises."""
        _fail(self._span, exc)

    def end(self) -> None:
        """End the run for its opener; a second call does nothing. Never raises.

        The span ends at once, or with the last stream the run passed on.
        """
        now, now_ns = _now(), time.time_ns()
        with self._guard:
            if self._closed:
                return
            self._closed = True
            self._idle_since, self._idle_since_ns = now, now_ns
        self._release()

    def _release(self, end_time: int | None = None) -> None:
        """Give up one hold; the last one ends the span, at ``end_time`` if it names one."""
        with self._guard:
            self._holds -= 1
            if self._holds > 0 or self._ended:
                return
            self._ended = True
        _end(self._span, end_time)

    def _end_if_abandoned(self, now: float) -> bool:
        """End the span when only an unread stream has held it for too long. Never raises.

        The span ends where the limit ran out, not at the later moment this is
        noticed: a run nobody came back to must not look hours long.
        """
        now_ns = time.time_ns()
        with self._guard:
            # Not while the block that opened the run is still at work, nor while a
            # stream is producing a chunk, however long that chunk takes.
            waited = now - self._idle_since > _STREAM_IDLE_LIMIT
            idle = self._closed and self._entered == 0 and waited
            if self._ended or not idle:
                return self._ended
            self._ended = True
            ran_out = self._idle_since_ns + int(max(_STREAM_IDLE_LIMIT, 0.0) * 1e9)
        try:
            if self._span is not None:
                self._span.set_attribute("gaik.module.stream.unfinished", True)
        except Exception:
            logger.debug("gaik tracing could not mark an unfinished stream", exc_info=True)
        _end(self._span, min(ran_out, now_ns))
        return True


class _StreamHold:
    """One stream a run has passed on, and what is left to do for it: done at most once."""

    __slots__ = ("run", "stream", "_guard", "_settled")

    def __init__(self, run: ModuleRun, stream: Iterator[Any]) -> None:
        self.run = run
        self.stream = stream
        self._guard = threading.Lock()
        self._settled = False

    @property
    def settled(self) -> bool:
        """Whether the stream is over for the run: used up, failed, closed or dropped."""
        return self._settled

    def _take(self) -> bool:
        with self._guard:
            if self._settled:
                return False
            self._settled = True
        return True

    def finish(self, error: BaseException | None = None) -> None:
        """The stream was used up, or failed with ``error``; it is not closed again."""
        if self._take():
            if error is not None:
                self.run.fail(error)
            self._done()

    def close(self) -> None:
        """The reader closed the stream: it cleans up as part of the run.

        An exception the stream's own ``close`` raises is the reader's.
        """
        if self._take():
            try:
                self.run._close(self.stream)
            finally:
                self._done()

    def drop(self, at: int) -> None:
        """The reader dropped the stream, unread or half read, at ``at``. Never raises.

        The stream is closed as part of the run, which ends with the time of
        the drop: this runs later, when gaik next starts a span.
        """
        if self._take():
            try:
                self.run._close(self.stream)
            except Exception:
                logger.debug("gaik tracing could not close a dropped stream", exc_info=True)
            finally:
                self._done(at)

    def _done(self, end_time: int | None = None) -> None:
        with _waiting_lock:
            _waiting.discard(self)
        self.run._release(end_time)


class _Relay(Generator):  # type: ignore[type-arg]
    """A stream passed on as part of a run, chunk by chunk.

    It reads, closes and takes a thrown exception like a generator, but is not
    one: a generator that has not started runs none of its code when it is
    closed or thrown into, so the stream would not hear of it, and one that is
    dropped runs its clean-up wherever the garbage collector happens to be.
    Dropping this runs no code of its own: ``_note_drop`` only notes it.
    """

    __slots__ = ("_hold", "__weakref__")

    def __init__(self, hold: _StreamHold) -> None:
        self._hold = hold

    def send(self, value: Any) -> Any:
        if value is None:
            return self._step(next)
        return self._step(lambda stream: stream.send(value))

    def throw(self, typ: Any, val: Any = None, tb: Any = None) -> Any:
        error = _as_exception(typ, val, tb)
        if isinstance(error, GeneratorExit):
            self.close()
            raise error
        hold = self._hold
        thrower = getattr(hold.stream, "throw", None)
        if hold.settled or not callable(thrower):
            hold.finish(error)
            raise error
        return self._step(lambda stream: thrower(error))  # as yield from passes it on

    def close(self) -> None:
        self._hold.close()

    def _step(self, advance: Callable[[Any], Any]) -> Any:
        """The stream's next chunk, produced inside the run; ends the hold with the stream."""
        hold = self._hold
        if hold.settled:
            raise StopIteration
        used_up: StopIteration | None = None
        try:
            with hold.run.active():
                try:
                    return advance(hold.stream)
                except StopIteration as stop:
                    used_up = stop
        except BaseException as error:
            hold.finish(error)
            raise
        hold.finish()
        raise used_up


def _note_drop(hold: _StreamHold) -> None:
    """Note that a relay was dropped, for ``_settle_dropped``.

    Called by the garbage collector, in any thread and at any point of it:
    nothing here may take a lock, end a span or run the stream's code.
    """
    if not hold._settled:
        _dropped.append((hold, time.time_ns()))


def _settle_dropped() -> None:
    """Close the streams that were dropped, and end their runs. Never raises."""
    while _dropped:
        try:
            hold, at = _dropped.popleft()
        except IndexError:  # another thread took the last one
            return
        try:
            hold.drop(at)
        except Exception:
            logger.debug("gaik tracing could not settle a dropped stream", exc_info=True)


def _settle_at_exit_once() -> None:
    """Have ``_settle_at_exit`` run when the process exits. Call with ``_waiting_lock`` held.

    Registered with the first stream that waits, so after the tracer provider
    that records its run was made: exit hooks run last in, first out, so this
    one runs before the provider shuts down, while a span can still be sent.
    """
    global _exit_hook
    if not _exit_hook:
        _exit_hook = True
        atexit.register(_settle_at_exit)


def _settle_at_exit() -> None:
    """Close the streams still open when the process exits, and end their runs. Never raises.

    Nothing else would: a stream that is still referenced is not dropped, and
    the run it holds open would end after the provider has shut down, unsent.
    """
    try:
        _settle_dropped()
        now = time.time_ns()
        with _waiting_lock:
            holds = list(_waiting)
        for hold in holds:
            hold.drop(now)
    except Exception:
        logger.debug("gaik tracing could not settle its streams at exit", exc_info=True)


def _as_exception(typ: Any, val: Any, tb: Any) -> BaseException:
    """The exception a generator's ``throw(typ, val, tb)`` raises."""
    if isinstance(typ, BaseException):
        error = typ
    elif val is None:
        error = typ()
    elif isinstance(val, BaseException):
        error = val
    else:
        error = typ(val)
    return error.with_traceback(tb) if tb is not None else error


@contextmanager
def module_span(module: str, operation: str = "run") -> Iterator[ModuleRun]:
    """Wrap one run of a software module in a ``<module>.<operation>`` span.

    Every model call made in the block, by any component, carries the module's
    name (``gaik.module.name``) and nests under the run's span, so a run is one
    trace. Also a decorator: ``@module_span("RAGWorkflow", "index_documents")``.

    As a decorator it is for a plain function or method only. On an ``async
    def`` or a generator function the block would end when the call returns
    the coroutine or generator, before its body runs: use ``with
    module_span(...)`` inside an ``async def``, and ``ModuleRun.stream`` for
    an answer that is read after the method has returned.

    Inside another run (a module's method calling another, or a module used by
    a module) the block joins that run and makes no span of its own. The
    block's own exception passes through unchanged; the span records only its
    type. Threads the block starts do not inherit the run: see
    ``in_module_run``.
    """
    outer = _current_run.get()
    if outer is not None and outer.in_use:
        yield outer
        return
    run = start_module_span(module, operation)
    try:
        with run.active():
            yield run
    except BaseException as exc:
        run.fail(exc)
        raise
    finally:
        run.end()


def start_module_span(module: str, operation: str = "run") -> ModuleRun:
    """Start a span like ``module_span`` does, for a run that outlives one block.

    The run is not made current: wrap each piece of it in ``ModuleRun.active()``,
    then call ``fail`` on an error and always ``end``.
    """
    return ModuleRun(_start_run(module, operation), module, operation)


def in_module_run(fn: Callable[..., Any]) -> Callable[..., Any]:
    """``fn`` bound to the module run open here, for a worker thread; else ``fn`` itself.

    For a component that hands work to threads of its own
    (``pool.submit(in_module_run(work), ...)``): a thread does not inherit the
    run, so its model calls would carry no module name and start traces of
    their own. ``fn`` itself outside a run and while tracing is off. Never
    raises.
    """
    try:
        run = _current_run.get()
        # Not for a run that is not recorded (tracing off): its calls name nothing.
        if run is None or not run.in_use or not run.recorded:
            return fn
        return run.bind(fn)
    except Exception:
        logger.debug("gaik tracing could not bind a call to its run", exc_info=True)
        return fn


def record_response(response: Any, *, response_model: str | None = None) -> None:
    """Record a model response's tokens and model on the open ``llm_span``, if any.

    Call it where the response arrives, with the provider SDK's response
    object (or a Gemini REST payload); ``sdk_usage`` reads its token counts,
    and the model is the response's own unless ``response_model`` is given.
    Outside an ``llm_span`` it does nothing, like ``record_request``. Never
    raises.
    """
    call = _current_call.get()
    if call is None or not call.recording:
        return
    try:
        usage = sdk_usage(response)
        model = response_model if response_model is not None else getattr(response, "model", None)
    except Exception:
        logger.debug("gaik tracing could not read a response's usage", exc_info=True)
        return
    call.record_usage(usage, response_model=model)


def provider_of(client: Any) -> str:
    """gaik's provider name for a client: a ``ProviderClient``'s own, else its SDK type's.

    For a span around a call that may go through either kind of client.
    Never raises.
    """
    try:
        name = getattr(client, "provider", None)
        if isinstance(name, str) and name:
            return name
        kind = type(client).__name__
        if "Anthropic" in kind:
            return "anthropic"
        return "azure" if "Azure" in kind else "openai"
    except Exception:
        return "unknown"


def text_length(content: Any) -> int | None:
    """Characters of text in a prompt, never the text itself; for a span's lengths.

    Takes a string, a list of chat messages, or a list of content parts (text
    parts are counted, images and files are not). ``None`` when it cannot tell.
    """

    def count(item: Any) -> int:
        if item is None:
            return 0
        if isinstance(item, str):
            return len(item)
        if isinstance(item, dict):
            if isinstance(item.get("text"), str):
                return len(item["text"])
            return count(item.get("content"))
        if isinstance(item, (list, tuple)):
            return sum(count(part) for part in item)
        raise TypeError("not a prompt")

    try:
        return count(content) if content is not None else None
    except Exception:
        return None


def record_request(settings: Mapping[str, Any]) -> None:
    """Record the settings a model request carries on the open ``llm_span``, if any.

    Call it where the request is sent, with the options as sent, so the span
    shows what the provider received. Outside an ``llm_span`` it does nothing;
    so it does in a thread started inside one, or in a generator consumed after
    the span has closed. The adapters' streaming calls do not record: a stream
    read inside some other call's span would put its settings there.
    """
    call = _current_call.get()
    if call is not None:
        call.record_request(settings)


def _leave(scope: Any, exc: BaseException | None) -> None:
    """Leave a context entered by ``LLMCallSpan.active``; a fault here is only logged."""
    if scope is None:
        return
    try:
        if exc is None:
            scope.__exit__(None, None, None)
        else:
            scope.__exit__(type(exc), exc, exc.__traceback__)
    except BaseException as fault:
        if fault is not exc:
            logger.debug("gaik tracing could not leave a span's context", exc_info=True)


def _reports_thinking(usage: Mapping[str, Any]) -> bool:
    return any(isinstance(usage.get(k), int) for k in ("thinking_tokens", "reasoning_tokens"))


def _token_counts(usage: Mapping[str, Any] | None) -> dict[str, int] | None:
    """The counts ``build_usage_record`` takes, or ``None`` when the response has none."""
    if not usage:
        return None

    def count(*keys: str) -> int:
        for key in keys:
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                return value
        return 0

    counts = {
        "input_tokens": count("input_tokens", "prompt_tokens"),
        "output_tokens": count("output_tokens", "completion_tokens"),
        "thinking_tokens": count("thinking_tokens", "reasoning_tokens"),
        "total_tokens": count("total_tokens"),
    }
    return counts if counts["input_tokens"] or counts["output_tokens"] else None


def _known_settings(settings: Mapping[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in settings.items()
        if k in _SETTINGS and isinstance(v, (bool, int, float, str))
    }


def _current(span: Any) -> Any:
    """Make ``span`` the current span, so spans made during the call nest under it."""
    if span is None:
        return nullcontext()
    try:
        from opentelemetry import trace

        # Not use_span's own exception handling: it would record the message.
        return trace.use_span(
            span, end_on_exit=False, record_exception=False, set_status_on_exception=False
        )
    except Exception:
        logger.debug("gaik tracing could not make a span current", exc_info=True)
        return nullcontext()


def _start(identity: dict[str, Any], operation: str = "chat") -> Any:
    # The OpenTelemetry API alone, which other packages bring, is not enough:
    # gaik traces with its own extra installed or into the application's own
    # provider, as the client wrapper does (see tracing_enabled).
    if not tracing_enabled():
        return None
    _settle_dropped()
    _end_abandoned_runs()
    tracer = _get_tracer()
    span = None
    try:
        from opentelemetry.trace import SpanKind

        span = tracer.start_span(f"{operation} {identity['model']}", kind=SpanKind.CLIENT)
        if not span.is_recording():
            return span
        provider = identity["provider"]
        attributes: dict[str, Any] = {
            "gaik.event.class": "llm_call",
            "gaik.module.name": _module_of_this_call(),
            "gen_ai.operation.name": operation,
            "gen_ai.provider.name": _GEN_AI_PROVIDER.get(provider, provider),
            "gen_ai.request.model": identity["model"],
            "gaik.provider.name": provider,
            "gaik.component.name": identity["component"],
            "gaik.component.version": identity["version"],
            "gaik.prompt.version": identity["prompt_version"],
            # Replaced by record_request with the request's settings included.
            "gaik.config.version": config_version(**identity),
        }
        span.set_attributes({k: v for k, v in attributes.items() if v is not None})
        return span
    except Exception:
        logger.debug("gaik tracing could not start a span", exc_info=True)
        _end(span)  # a span started before the fault would otherwise stay open
        return None


def _module_of_this_call() -> str | None:
    """The module a call made now belongs to, or ``None`` when it belongs to no recorded run.

    Not a run that is over: a context copied while it was open outlives it. Not
    a run whose own span was not kept, either (tracing came on after it started):
    its calls would name a run that no trace shows.
    """
    run = _current_run.get()
    if run is None or not run.in_use or not run.recorded:
        return None
    return run.module


def _end_abandoned_runs() -> None:
    """End the runs whose streamed answer nobody has read for too long. Never raises."""
    if not _waiting:
        return
    try:
        now = _now()
        with _waiting_lock:
            holds = list(_waiting)
        for hold in holds:
            if hold.run._end_if_abandoned(now):
                with _waiting_lock:
                    _waiting.discard(hold)
    except Exception:
        logger.debug("gaik tracing could not end an abandoned run", exc_info=True)


def _now() -> float:
    """The clock the stream idle limit is measured on."""
    return time.monotonic()


def _is_recording(span: Any) -> bool:
    try:
        return span is not None and bool(span.is_recording())
    except Exception:
        return False


def _start_run(module: str, operation: str) -> Any:
    if not tracing_enabled():
        return None
    _settle_dropped()
    _end_abandoned_runs()
    tracer = _get_tracer()
    span = None
    try:
        from opentelemetry.trace import SpanKind

        span = tracer.start_span(f"{module}.{operation}", kind=SpanKind.INTERNAL)
        if span.is_recording():
            span.set_attributes(
                {
                    "gaik.event.class": "module_run",
                    "gaik.module.name": module,
                    "gaik.module.operation": operation,
                    "gaik.module.version": _gaik_version(),
                }
            )
        return span
    except Exception:
        logger.debug("gaik tracing could not start a run's span", exc_info=True)
        _end(span)  # a span started before the fault would otherwise stay open
        return None


def _fail(span: Any, exc: BaseException) -> None:
    if span is None:
        return
    try:
        from opentelemetry.trace import Status, StatusCode

        # The type only: an exception's message may quote the prompt or document.
        kind = type(exc)
        span.set_attribute("error.type", f"{kind.__module__}.{kind.__qualname__}")
        span.set_status(Status(StatusCode.ERROR))
    except Exception:
        logger.debug("gaik tracing could not record an error", exc_info=True)


def _end(span: Any, end_time: int | None = None) -> None:
    """End ``span``, now or at ``end_time`` (nanoseconds since the epoch). Never raises."""
    if span is None:
        return
    try:
        if end_time is None:
            span.end()
        else:
            span.end(end_time=end_time)
    except Exception:
        logger.debug("gaik tracing could not end a span", exc_info=True)


def _reset_for_tests() -> None:
    """Forget the resolved tracer and extra so the next call resolves them again."""
    global _tracer, _provider, _resolved, _extra
    with _lock:
        _tracer = None
        _provider = None
        _resolved = False
        _extra = None
    with _waiting_lock:
        _waiting.clear()
    _dropped.clear()
