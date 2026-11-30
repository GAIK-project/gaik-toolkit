"""The spans the API sends to the WP5 collector (wizard_api.telemetry).

Each test reads what was recorded through an in-memory exporter: the span's
name, its numbers and statuses, and that nothing the user or the agent wrote
ended up in it, except a chat turn's message and reply where the deployment
and the session's user allow it.
"""

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from helpers import requires_postgres
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from wizard_api import telemetry
from wizard_api.services import agent_service

sdk = pytest.importorskip("claude_agent_sdk")

_EXPORTER = InMemorySpanExporter()


@pytest.fixture
def spans():
    """The spans recorded during the test, by name."""
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    # Another test module may have installed the provider first; join it once.
    if not getattr(provider, "_telemetry_test_exporter", False):
        provider.add_span_processor(SimpleSpanProcessor(_EXPORTER))
        provider._telemetry_test_exporter = True
    _EXPORTER.clear()

    def by_name(name: str) -> list:
        return [s for s in _EXPORTER.get_finished_spans() if s.name == name]

    yield by_name
    _EXPORTER.clear()


def _result(**overrides):
    fields = {
        "subtype": "success",
        "duration_ms": 1500,
        "duration_api_ms": 1200,
        "is_error": False,
        "num_turns": 3,
        "session_id": "s",
        "total_cost_usd": 0.042,
        "usage": {
            "input_tokens": 120,
            "output_tokens": 340,
            "cache_read_input_tokens": 9000,
            "cache_creation_input_tokens": 500,
        },
        "result": "Tässä on vastaukseni.",
    }
    fields.update(overrides)
    return sdk.ResultMessage(**fields)


def _all_values(span) -> str:
    return " ".join(str(v) for v in span.attributes.values())


def test_without_an_endpoint_nothing_is_set_up(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", raising=False)
    monkeypatch.setattr(telemetry, "_provider", None)
    telemetry.setup()
    assert telemetry._provider is None


@pytest.mark.parametrize(
    "variable", ["OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"]
)
def test_either_standard_endpoint_turns_the_spans_on(monkeypatch, variable):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", raising=False)
    assert not telemetry.enabled()
    monkeypatch.setenv(variable, "http://127.0.0.1:4318")
    assert telemetry.enabled()


def test_the_build_version_is_the_service_version(monkeypatch):
    monkeypatch.delenv("OTEL_SERVICE_NAME", raising=False)
    monkeypatch.setenv("APP_VERSION", "0.5.2-g94878054")
    assert telemetry.resource_attributes() == {
        "service.name": "wizard-v2-api",
        "service.version": "0.5.2-g94878054",
    }


@pytest.mark.parametrize("raw", [None, "", "  ", "dev", "unknown"])
def test_without_a_build_version_no_service_version_is_claimed(monkeypatch, raw):
    # The image sets APP_VERSION=dev when a build names no version: that must not
    # replace a service.version from OTEL_RESOURCE_ATTRIBUTES.
    if raw is None:
        monkeypatch.delenv("APP_VERSION", raising=False)
    else:
        monkeypatch.setenv("APP_VERSION", raw)
    assert "service.version" not in telemetry.resource_attributes()


class _Exporter:
    """Stands in for OTLPSpanExporter and keeps the arguments it was made with."""

    made: list[dict] = []

    def __init__(self, **kwargs):
        _Exporter.made.append(kwargs)

    def export(self, spans):
        return None

    def shutdown(self):
        pass

    def force_flush(self, timeout_millis=None):
        return True


@pytest.mark.parametrize(
    ("timeout_env", "expected"), [(None, {"timeout": telemetry.EXPORT_TIMEOUT_S}), ("7", {})]
)
def test_the_traces_endpoint_alone_sets_up_an_exporter_with_a_short_timeout(
    monkeypatch, timeout_env, expected
):
    from opentelemetry.exporter.otlp.proto.http import trace_exporter

    for variable in (
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_TIMEOUT",
        "OTEL_EXPORTER_OTLP_TRACES_TIMEOUT",
    ):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://127.0.0.1:4318/v1/traces")
    if timeout_env:
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_TIMEOUT", timeout_env)
    monkeypatch.setattr(trace_exporter, "OTLPSpanExporter", _Exporter)
    installed = []
    monkeypatch.setattr(telemetry.trace, "set_tracer_provider", installed.append)
    monkeypatch.setattr(telemetry, "_provider", None)
    _Exporter.made.clear()

    telemetry.setup()

    assert _Exporter.made == [expected]  # with the env timeout, the exporter reads it itself
    assert installed == [telemetry._provider]
    telemetry.shutdown()


def test_the_exporter_keeps_its_headers_and_the_environment_loses_them(monkeypatch):
    # The agent's subprocess inherits this environment where it has no container of its own.
    import os
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from opentelemetry.exporter.otlp.proto.http import trace_exporter

    received = []

    class _Collector(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.headers.get("Authorization"))
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), _Collector)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    made = []

    class _Recording(trace_exporter.OTLPSpanExporter):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.setenv(
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", f"http://127.0.0.1:{server.server_port}/v1/traces"
    )
    for name in telemetry.HEADER_ENV:
        monkeypatch.setenv(name, "Authorization=Bearer%20a-test-value")
    monkeypatch.setattr(trace_exporter, "OTLPSpanExporter", _Recording)
    monkeypatch.setattr(telemetry.trace, "set_tracer_provider", lambda provider: None)
    monkeypatch.setattr(telemetry, "_provider", None)

    try:
        telemetry.setup()

        assert not [name for name in telemetry.HEADER_ENV if name in os.environ]
        assert not [name for name in telemetry.HEADER_ENV if name in agent_service._agent_env()]
        # The exporter read the header when it was built, and still sends it.
        [exporter] = made
        sender = TracerProvider()
        sender.add_span_processor(SimpleSpanProcessor(exporter))
        sender.get_tracer("test").start_span("after setup").end()
        assert received == ["Bearer a-test-value"]
    finally:
        telemetry.shutdown()
        server.shutdown()


def test_without_an_endpoint_the_headers_leave_the_environment_too(monkeypatch):
    import os

    for variable in ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "Authorization=Bearer%20a-test-value")
    monkeypatch.setattr(telemetry, "_provider", None)

    telemetry.setup()

    assert telemetry._provider is None
    assert "OTEL_EXPORTER_OTLP_HEADERS" not in os.environ


def test_a_turns_model_usage_becomes_a_chat_span_under_the_turn(spans):
    turn = telemetry.tracer.start_span("wizard.turn")
    telemetry.record_turn_usage(turn, _result(), "claude-sonnet", cost=0.042)
    turn.end()

    (chat,) = spans("chat claude-sonnet")
    assert chat.parent.span_id == turn.get_span_context().span_id
    assert chat.attributes["gaik.event.class"] == "llm_call"
    assert chat.attributes["gen_ai.request.model"] == "claude-sonnet"
    # Every input token: 120 uncached + 9000 read from and 500 written to the cache.
    assert chat.attributes["gen_ai.usage.input_tokens"] == 9620
    assert chat.attributes["gen_ai.usage.output_tokens"] == 340
    assert chat.attributes["gen_ai.usage.cache_read.input_tokens"] == 9000
    assert chat.attributes["gaik.cost.usd"] == 0.042
    assert chat.attributes["gaik.agent.num_turns"] == 3
    assert (chat.end_time - chat.start_time) == 1500 * 1_000_000
    assert "vastaukseni" not in _all_values(chat)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0.86", 0.86),
        (" 0.9 ", 0.9),
        ("", None),
        ("abc", None),
        ("0", None),
        ("-1", None),
        ("inf", None),
        ("nan", None),
    ],
)
def test_the_usd_eur_rate_is_a_positive_number_or_off(monkeypatch, raw, expected):
    from wizard_api import config

    monkeypatch.setenv("WIZARD_USD_EUR_RATE", raw)
    assert config.usd_eur_rate() == expected


def test_the_usd_eur_rate_is_off_when_unset(monkeypatch):
    from wizard_api import config

    monkeypatch.delenv("WIZARD_USD_EUR_RATE", raising=False)
    assert config.usd_eur_rate() is None


def test_a_chat_span_has_the_cost_in_euros_at_the_set_rate(spans, monkeypatch):
    monkeypatch.setenv("WIZARD_USD_EUR_RATE", "0.9")
    turn = telemetry.tracer.start_span("wizard.turn")
    telemetry.record_turn_usage(turn, _result(), "claude-sonnet", cost=0.05)
    turn.end()

    (chat,) = spans("chat claude-sonnet")
    assert chat.attributes["gaik.cost.usd"] == 0.05
    assert chat.attributes["gaik.cost.eur"] == pytest.approx(0.045)
    assert chat.attributes["gaik.cost.usd_eur_rate"] == 0.9


def test_without_a_rate_a_chat_span_keeps_usd_only(spans, monkeypatch):
    monkeypatch.delenv("WIZARD_USD_EUR_RATE", raising=False)
    turn = telemetry.tracer.start_span("wizard.turn")
    telemetry.record_turn_usage(turn, _result(), "claude-sonnet", cost=0.05)
    turn.end()

    (chat,) = spans("chat claude-sonnet")
    assert chat.attributes["gaik.cost.usd"] == 0.05
    assert "gaik.cost.eur" not in chat.attributes
    assert "gaik.cost.usd_eur_rate" not in chat.attributes


def test_the_model_that_answered_is_read_from_the_result(spans):
    usage = {
        "claude-haiku": {"inputTokens": 50, "outputTokens": 10},
        "claude-sonnet-5-5": {"inputTokens": 900, "outputTokens": 300},
    }
    turn = telemetry.tracer.start_span("wizard.turn")
    telemetry.record_turn_usage(turn, _result(model_usage=usage), "sonnet-deployment")
    turn.end()
    (chat,) = spans("chat sonnet-deployment")
    assert chat.attributes["gen_ai.request.model"] == "sonnet-deployment"
    assert chat.attributes["gen_ai.response.model"] == "claude-sonnet-5-5"


def test_each_query_is_priced_on_its_own_not_with_the_queries_before_it():
    # The SDK's total_cost_usd grows over the client's life (seen live: setup
    # 0.183, then 0.205 after a message that cost 0.022).
    agent: dict = {}
    assert telemetry.query_cost(agent, _result(total_cost_usd=0.183)) == pytest.approx(0.183)
    assert telemetry.query_cost(agent, _result(total_cost_usd=0.205)) == pytest.approx(0.022)
    assert telemetry.query_cost(agent, _result(total_cost_usd=None)) is None
    assert telemetry.query_cost({}, _result(total_cost_usd=0.05)) == pytest.approx(0.05)


def test_usage_the_sdk_did_not_report_is_left_out(spans):
    turn = telemetry.tracer.start_span("wizard.turn")
    telemetry.record_turn_usage(turn, _result(usage=None, total_cost_usd=None), "m")
    turn.end()
    (chat,) = spans("chat m")
    assert "gen_ai.usage.input_tokens" not in chat.attributes
    assert "gaik.cost.usd" not in chat.attributes


async def _frames(*frames):
    for frame in frames:
        yield frame


def _turn(frames, agents, model="m"):
    """Run ``telemetry.traced_turn`` over ``frames`` and return what it passed on."""

    async def go():
        stream = telemetry.traced_turn(
            frames,
            {"gaik.session.id": "s-1"},
            lambda: agents,
            model,
            agent_service.frame_is_error,
        )
        return [frame async for frame in stream]

    return asyncio.run(go())


def test_a_turn_passes_its_frames_on_and_puts_its_queries_under_it(spans):
    agent = {"turn_results": [("setup", _result(total_cost_usd=0.01)), ("turn", _result())]}
    done = agent_service.sse({"done": True})

    assert _turn(_frames(done), [(agent, False)]) == [done]

    (turn,) = spans("wizard.turn")
    assert turn.status.is_ok
    setup, chat = spans("chat m")
    assert [setup.attributes["gaik.agent.purpose"], chat.attributes["gaik.agent.purpose"]] == [
        "setup",
        "turn",
    ]
    assert chat.attributes["gaik.cost.usd"] == pytest.approx(0.032)
    assert chat.parent.span_id == turn.context.span_id
    assert "turn_results" not in agent  # counted once


def test_a_turn_span_has_its_queries_cost_in_usd_and_euros(spans, monkeypatch):
    monkeypatch.setenv("WIZARD_USD_EUR_RATE", "0.9")
    # Setup cost 0.01, the message 0.032 more (the SDK's total is a running one).
    agent = {"turn_results": [("setup", _result(total_cost_usd=0.01)), ("turn", _result())]}
    _turn(_frames(agent_service.sse({"done": True})), [(agent, False)])

    (turn,) = spans("wizard.turn")
    assert turn.attributes["gaik.turn.cost.usd"] == pytest.approx(0.042)
    assert turn.attributes["gaik.turn.cost.eur"] == pytest.approx(0.0378)
    assert turn.attributes["gaik.cost.usd_eur_rate"] == 0.9
    # Its own names, so adding up gaik.cost.eur over the trace counts each query once.
    assert "gaik.cost.usd" not in turn.attributes
    assert "gaik.cost.eur" not in turn.attributes
    chats = spans("chat m")
    assert sum(c.attributes["gaik.cost.eur"] for c in chats) == pytest.approx(0.0378)


def test_a_turn_with_no_reported_cost_has_no_cost(spans):
    agent = {"turn_results": [("turn", _result(total_cost_usd=None))], "query_unfinished": True}
    _turn(_frames(agent_service.sse({"done": True})), [(agent, False)])

    (turn,) = spans("wizard.turn")
    # The estimate for a query whose cost never arrived is for the usage caps only.
    assert "gaik.turn.cost.usd" not in turn.attributes


def test_a_turn_whose_reply_is_an_error_frame_is_an_error(spans):
    _turn(_frames(agent_service.sse({"error": True, "message": "x"})), [])
    (turn,) = spans("wizard.turn")
    assert not turn.status.is_ok


def test_stopping_at_the_turn_limit_is_not_an_error(spans):
    from wizard_api.routers.sessions import _turn_failed

    frame = agent_service.sse(agent_service.TURN_LIMIT_FRAME)
    assert agent_service.frame_is_error(frame)  # the UI shows it as a notice
    assert not _turn_failed(frame)
    assert _turn_failed(agent_service.sse({"error": True, "message": "x"}))


def test_a_turn_the_client_left_is_marked_aborted_and_ended(spans):
    agent = {"turn_results": [("setup", _result(total_cost_usd=0.01))]}

    async def go():
        stream = telemetry.traced_turn(
            _frames(agent_service.sse({"delta": "a"}), agent_service.sse({"delta": "b"})),
            {},
            lambda: [(agent, False)],
            "m",
            agent_service.frame_is_error,
        )
        await stream.__anext__()
        await stream.aclose()  # what Starlette does when the client disconnects

    asyncio.run(go())

    (turn,) = spans("wizard.turn")
    assert turn.attributes["gaik.turn.aborted"] is True
    assert len(spans("chat m")) == 1  # what had arrived is still counted, once


def test_a_failed_query_answered_by_a_retry_is_not_an_error(spans):
    old = {"turn_results": [("turn", _result(is_error=True, subtype="error_during_execution"))]}
    new = {"turn_results": [("setup", _result(total_cost_usd=0.01)), ("turn", _result())]}

    _turn(_frames(agent_service.sse({"done": True})), [(old, True), (new, False)])

    (turn,) = spans("wizard.turn")
    assert turn.status.is_ok
    replaced, setup, answered = spans("chat m")
    assert replaced.attributes["gaik.agent.replaced"] is True
    assert replaced.status.is_ok
    assert setup.status.is_ok and answered.status.is_ok


def test_a_turn_that_crashes_is_an_error_with_only_the_exception_type(spans):
    async def crashing():
        yield agent_service.sse({"delta": "a"})
        raise RuntimeError("database at 10.0.0.5 refused user someone@example.com")

    with pytest.raises(RuntimeError):
        _turn(crashing(), [])

    (turn,) = spans("wizard.turn")
    assert not turn.status.is_ok
    assert turn.attributes["error.type"] == "RuntimeError"
    assert "someone@example.com" not in _all_values(turn)
    assert not turn.events  # no exception event with the message in it


def _gate_session():
    return SimpleNamespace(id=uuid.uuid4(), gate_statuses={"gate_1": "pending"}, active_version=1)


def _gate_update():
    from wizard_api.routers.sessions import SessionUpdate

    return SessionUpdate(gate_statuses={"gate_1": "approved"})


def test_a_gate_change_that_crashes_is_an_error(spans):
    from wizard_api.routers.sessions import _gate_span

    with pytest.raises(RuntimeError), _gate_span(_gate_session(), _gate_update()):
        raise RuntimeError("could not serialize access")

    (gate,) = spans("wizard.gate")
    assert not gate.status.is_ok
    assert gate.attributes["error.type"] == "RuntimeError"
    assert "gaik.gate.refused" not in gate.attributes


def test_a_refused_gate_change_is_an_answer_not_an_error(spans):
    from wizard_api.routers.sessions import _gate_span

    with pytest.raises(HTTPException), _gate_span(_gate_session(), _gate_update()):
        raise HTTPException(409, detail={"error": "gate_not_ready"})

    (gate,) = spans("wizard.gate")
    assert gate.status.is_unset
    assert gate.attributes["gaik.gate.refused"] == "gate_not_ready"


def test_a_gate_change_the_api_could_not_do_is_an_error(spans):
    from wizard_api.routers.sessions import _gate_span

    with pytest.raises(HTTPException), _gate_span(_gate_session(), _gate_update()):
        raise HTTPException(503, detail={"error": "sandbox_unavailable"})

    (gate,) = spans("wizard.gate")
    assert not gate.status.is_ok
    assert gate.attributes["error.type"] == "sandbox_unavailable"


def test_a_sandbox_start_the_api_could_not_do_is_an_error(spans):
    @telemetry.sandbox_start_span("run")
    def start(session_id):
        raise HTTPException(503, detail={"error": "sandbox_unavailable"})

    with pytest.raises(HTTPException):
        start(session_id="s-1")

    (span,) = spans("wizard.sandbox.start")
    assert not span.status.is_ok
    assert span.attributes["gaik.sandbox.refused"] == "sandbox_unavailable"


def test_a_sandbox_start_that_crashes_is_an_error(spans):
    @telemetry.sandbox_start_span("run")
    def start(session_id):
        raise RuntimeError("Kubernetes API unreachable")

    with pytest.raises(RuntimeError):
        start(session_id="s-1")

    (span,) = spans("wizard.sandbox.start")
    assert not span.status.is_ok
    assert span.attributes["error.type"] == "RuntimeError"


def test_a_refused_sandbox_start_is_an_answer_not_an_error(spans):
    @telemetry.sandbox_start_span("run")
    def start(session_id):
        raise HTTPException(409, detail={"error": "gate_not_approved"})

    with pytest.raises(HTTPException):
        start(session_id="s-1")

    (span,) = spans("wizard.sandbox.start")
    assert span.status.is_unset
    assert span.attributes["gaik.sandbox.refused"] == "gate_not_approved"


class _Client:
    """A ClaudeSDKClient that answers every query with one ResultMessage."""

    def __init__(self, *args, **kwargs):
        self.results = [_result(total_cost_usd=0.01), _result(total_cost_usd=0.02)]

    async def connect(self):
        pass

    async def query(self, text):
        pass

    async def receive_response(self):
        yield self.results.pop(0)


def test_the_agents_bootstrap_is_kept_for_the_first_turn(tmp_path, monkeypatch):
    (tmp_path / "SKILL.md").write_text("skill")
    monkeypatch.setattr(agent_service, "resolve_wizard_dir", lambda: tmp_path)
    monkeypatch.setattr(agent_service, "_build_options", lambda *a, **k: None)
    monkeypatch.setattr(agent_service, "ClaudeSDKClient", _Client)
    monkeypatch.setattr(agent_service, "AGENT_SESSIONS", {})

    agent = asyncio.run(
        agent_service._start_session("s-1", str(tmp_path / "out"), "fi", None, None, None)
    )

    assert [purpose for purpose, _ in agent["turn_results"]] == ["setup"]


def test_a_reply_language_change_is_kept_for_the_turn_that_asked_for_it(monkeypatch):
    agent = {"client": _Client(), "locale": "fi", "last_active": 0}
    monkeypatch.setattr(agent_service, "AGENT_SESSIONS", {"s-1": agent})

    asyncio.run(agent_service.get_or_create_session("s-1", "/tmp/unused", "en"))

    assert [purpose for purpose, _ in agent["turn_results"]] == ["language"]


def test_a_turns_query_is_kept_for_its_span():
    class _Turn:
        async def receive_response(self):
            yield sdk.AssistantMessage(content=[sdk.TextBlock(text="ok")], model="m")
            yield _result()

    agent = {"client": _Turn(), "id": "t", "last_active": 0}

    async def go():
        return [f async for f in agent_service._stream_turn(agent, [])]

    asyncio.run(go())

    assert [purpose for purpose, _ in agent["turn_results"]] == ["turn"]


@requires_postgres
def test_a_chat_message_is_one_turn_span_with_its_usage_and_no_text(client, monkeypatch, spans):
    async def fake_get_or_create_session(session_id, output_dir, locale=None, **kwargs):
        # A new agent: its bootstrap query is counted with the first turn.
        return {"lock": asyncio.Lock(), "turn_results": [("setup", _result(total_cost_usd=0.01))]}

    async def fake_stream_turn_for(agent, message, parts):
        agent["turn_results"].append(("turn", _result()))
        parts.append("Tässä on vastaukseni.")
        yield agent_service.sse({"delta": "Tässä on vastaukseni."})
        yield agent_service.sse({"done": True})

    monkeypatch.setattr(agent_service, "get_or_create_session", fake_get_or_create_session)
    monkeypatch.setattr(agent_service, "stream_turn_for", fake_stream_turn_for)
    # The web UI sends the user's e-mail address as the user id.
    email = "matti.meikalainen@example.com"
    sid = client.post(
        "/sessions", json={"user_id": email, "title": "T", "aiops_recording": "stored"}
    ).json()["id"]

    client.post(
        f"/sessions/{sid}/chat",
        json={"message": "Salainen liiketoimintaongelma"},
        headers={"X-Wizard-User-Id": email},
    )

    (turn,) = spans("wizard.turn")
    assert turn.attributes["gaik.session.id"] == sid
    assert turn.attributes["gaik.step"] == 1
    assert "gate_1=pending" in turn.attributes["gaik.gate_statuses"]
    assert turn.attributes["gaik.config.blueprint_version"] == 1
    assert "enduser.id" not in turn.attributes
    assert turn.status.is_ok
    # The chat request's own (root) span names the session and version too: MLflow
    # reads the trace's session and tags there.
    root = _request_root(spans, "POST /sessions/{session_id}/chat")
    assert root.attributes["gaik.session.id"] == sid
    assert root.attributes["gaik.config.blueprint_version"] == 1
    setup, chat = spans(f"chat {agent_service._model()}")
    assert setup.attributes["gaik.agent.purpose"] == "setup"
    assert setup.attributes["gaik.cost.usd"] == 0.01
    assert chat.attributes["gaik.agent.purpose"] == "turn"
    # The SDK's running total was 0.042 after the turn: the turn itself cost 0.032.
    assert chat.attributes["gaik.cost.usd"] == pytest.approx(0.032)
    for span in (setup, chat):
        assert span.parent.span_id == turn.context.span_id
    # This session answered the notice that said text is not stored, and the
    # deployment has not switched text on either.
    for span in (root, turn, setup, chat):
        assert "Salainen" not in _all_values(span)
        assert "vastaukseni" not in _all_values(span)
        assert email not in _all_values(span)
        assert "mlflow.spanInputs" not in span.attributes
        assert "mlflow.spanOutputs" not in span.attributes


def _fake_reply(monkeypatch, reply: str = "Tässä on vastaukseni.") -> None:
    """An agent that answers ``reply`` to any message, with one setup and one turn query."""

    async def fake_get_or_create_session(session_id, output_dir, locale=None, **kwargs):
        return {"lock": asyncio.Lock(), "turn_results": [("setup", _result(total_cost_usd=0.01))]}

    async def fake_stream_turn_for(agent, message, parts):
        agent["turn_results"].append(("turn", _result()))
        parts.append(reply)
        yield agent_service.sse({"delta": reply})
        yield agent_service.sse({"done": True})

    monkeypatch.setattr(agent_service, "get_or_create_session", fake_get_or_create_session)
    monkeypatch.setattr(agent_service, "stream_turn_for", fake_stream_turn_for)


def _chat(client, user: str, message: str, **session) -> str:
    """Create a session for ``user`` and send it one chat message; the session's id."""
    headers = {"X-Wizard-User-Id": user}
    created = client.post(
        "/sessions", json={"user_id": user, "title": "T", **session}, headers=headers
    )
    assert created.status_code == 201
    sid = created.json()["id"]
    sent = client.post(f"/sessions/{sid}/chat", json={"message": message}, headers=headers)
    assert sent.status_code == 200
    return sid


@requires_postgres
def test_a_turn_records_its_message_and_reply_for_a_session_that_allowed_the_text(
    client, monkeypatch, spans
):
    import json

    _fake_reply(monkeypatch)
    monkeypatch.setenv("WIZARD_AIOPS_RECORD_TEXT", "1")
    email = "matti.meikalainen@example.com"

    _chat(
        client,
        email,
        "Salainen liiketoimintaongelma",
        aiops_recording="stored",
        aiops_notice_version=2,
    )

    (turn,) = spans("wizard.turn")
    # On the request's own span too: MLflow reads a trace's request and response there.
    root = _request_root(spans, "POST /sessions/{session_id}/chat")
    for span in (turn, root):
        # What the user wrote, without the gate context the agent is sent with it.
        assert json.loads(span.attributes["mlflow.spanInputs"]) == {
            "messages": [{"role": "user", "content": "Salainen liiketoimintaongelma"}]
        }
        assert json.loads(span.attributes["mlflow.spanOutputs"]) == {
            "messages": [{"role": "assistant", "content": "Tässä on vastaukseni."}]
        }
        assert "gaik.content.message.truncated" not in span.attributes
        assert "gaik.content.reply.truncated" not in span.attributes
        assert email not in _all_values(span)
    # The model-usage spans stay numbers only.
    for chat in spans(f"chat {agent_service._model()}"):
        assert "Salainen" not in _all_values(chat)
        assert "vastaukseni" not in _all_values(chat)
        assert "mlflow.spanInputs" not in chat.attributes


# The web app starts a session's first message with lines of its own, such as this one.
START_LINE = "Tahti: nopea. Kysy vain se, mitä et voi kohtuudella olettaa."
WRITTEN = "Tarvitsen apua laskujen käsittelyyn"


def _first_chat_with_text_allowed(client, monkeypatch, body: dict) -> tuple[str, list[str]]:
    """Send ``body`` as the first chat message of a session that allows its text.

    The session's id, and the messages the agent was given.
    """
    given: list[str] = []

    async def fake_get_or_create_session(session_id, output_dir, locale=None, **kwargs):
        return {"lock": asyncio.Lock(), "turn_results": []}

    async def fake_stream_turn_for(agent, message, parts):
        given.append(message)
        agent["turn_results"].append(("turn", _result()))
        parts.append("Tässä on vastaukseni.")
        yield agent_service.sse({"delta": "Tässä on vastaukseni."})
        yield agent_service.sse({"done": True})

    monkeypatch.setattr(agent_service, "get_or_create_session", fake_get_or_create_session)
    monkeypatch.setattr(agent_service, "stream_turn_for", fake_stream_turn_for)
    monkeypatch.setenv("WIZARD_AIOPS_RECORD_TEXT", "1")
    headers = {"X-Wizard-User-Id": "writer"}
    created = client.post(
        "/sessions",
        json={
            "user_id": "writer",
            "title": "T",
            "aiops_recording": "stored",
            "aiops_notice_version": 2,
        },
        headers=headers,
    )
    assert created.status_code == 201
    sid = created.json()["id"]
    sent = client.post(f"/sessions/{sid}/chat", json=body, headers=headers)
    assert sent.status_code == 200
    return sid, given


def _recorded_message(span) -> str:
    import json

    return json.loads(span.attributes["mlflow.spanInputs"])["messages"][0]["content"]


@requires_postgres
def test_a_first_message_is_recorded_without_the_lines_the_web_app_put_before_it(
    client, monkeypatch, spans
):
    message = f"{START_LINE}\n{WRITTEN}"

    sid, given = _first_chat_with_text_allowed(
        client, monkeypatch, {"message": message, "written": WRITTEN}
    )

    (turn,) = spans("wizard.turn")
    root = _request_root(spans, "POST /sessions/{session_id}/chat")
    for span in (turn, root):
        assert _recorded_message(span) == WRITTEN
        assert "gaik.content.message.truncated" not in span.attributes
    # The web app's line is on no span at all.
    assert not [s.name for s in _EXPORTER.get_finished_spans() if "Tahti" in _all_values(s)]
    # The agent still gets the whole message, and the transcript keeps what it kept before.
    assert message in given[0]
    detail = client.get(f"/sessions/{sid}", headers={"X-Wizard-User-Id": "writer"}).json()
    assert detail["messages"][0]["content"] == message


@requires_postgres
@pytest.mark.parametrize(
    "written",
    [
        None,  # a caller that names none: the whole message, as before
        "Jotain, mitä ei lähetetty",  # words that were not sent
        "Tarvitsen apua",  # a part of the message that is not its end
        " ",  # nothing
    ],
)
def test_what_is_named_as_written_is_recorded_only_when_the_message_ends_with_it(
    client, monkeypatch, spans, written
):
    message = f"{START_LINE}\n{WRITTEN} "
    body = {"message": message} if written is None else {"message": message, "written": written}

    _first_chat_with_text_allowed(client, monkeypatch, body)

    (turn,) = spans("wizard.turn")
    root = _request_root(spans, "POST /sessions/{session_id}/chat")
    for span in (turn, root):
        assert _recorded_message(span) == message


@requires_postgres
@pytest.mark.parametrize(
    ("switch", "notice"),
    [
        ("1", 1),  # the user answered the notice that said text is not stored
        (None, 2),  # the deployment has not switched text on
    ],
)
def test_a_stored_turn_keeps_its_text_out_without_the_switch_or_the_notice_that_names_it(
    client, monkeypatch, spans, switch, notice
):
    _fake_reply(monkeypatch)
    if switch is None:
        monkeypatch.delenv("WIZARD_AIOPS_RECORD_TEXT", raising=False)
    else:
        monkeypatch.setenv("WIZARD_AIOPS_RECORD_TEXT", switch)

    sid = _chat(
        client,
        "text-user",
        "Salainen liiketoimintaongelma",
        aiops_recording="stored",
        aiops_notice_version=notice,
    )

    # The turn is recorded as before, with its numbers and without its text.
    (turn,) = spans("wizard.turn")
    assert turn.attributes["gaik.session.id"] == sid
    root = _request_root(spans, "POST /sessions/{session_id}/chat")
    for span in (turn, root, *spans(f"chat {agent_service._model()}")):
        assert "Salainen" not in _all_values(span)
        assert "vastaukseni" not in _all_values(span)
        assert "mlflow.spanInputs" not in span.attributes
        assert "mlflow.spanOutputs" not in span.attributes


@requires_postgres
def test_a_turn_with_a_reply_longer_than_the_limit_says_the_reply_was_cut(
    client, monkeypatch, spans
):
    import json

    limit = telemetry.TEXT_MAX_CHARS
    _fake_reply(monkeypatch, reply="v" * (limit + 5))
    monkeypatch.setenv("WIZARD_AIOPS_RECORD_TEXT", "1")

    _chat(client, "text-user", "Lyhyt kysymys", aiops_recording="stored", aiops_notice_version=2)

    (turn,) = spans("wizard.turn")
    root = _request_root(spans, "POST /sessions/{session_id}/chat")
    for span in (turn, root):
        (answered,) = json.loads(span.attributes["mlflow.spanOutputs"])["messages"]
        assert answered["content"] == "v" * limit
        assert span.attributes["gaik.content.reply.truncated"] is True
        # The message was whole, and is not said to be cut.
        assert "gaik.content.message.truncated" not in span.attributes


@requires_postgres
def test_a_chat_request_that_names_no_user_records_no_text(client, monkeypatch, spans):
    # The service token alone (the header is optional until a deployment requires
    # it): nobody checked whose request this is, and its span names no session.
    _fake_reply(monkeypatch)
    monkeypatch.setenv("WIZARD_AIOPS_RECORD_TEXT", "1")
    monkeypatch.delenv("WIZARD_REQUIRE_USER_HEADER", raising=False)
    created = client.post(
        "/sessions",
        json={
            "user_id": "text-user",
            "title": "T",
            "aiops_recording": "stored",
            "aiops_notice_version": 2,
        },
        headers={"X-Wizard-User-Id": "text-user"},
    )

    sent = client.post(
        f"/sessions/{created.json()['id']}/chat", json={"message": "Salainen liiketoimintaongelma"}
    )

    assert sent.status_code == 200
    (turn,) = spans("wizard.turn")
    root = _request_root(spans, "POST /sessions/{session_id}/chat")
    assert "gaik.session.id" not in root.attributes
    for span in (turn, root):
        assert "Salainen" not in _all_values(span)
        assert "vastaukseni" not in _all_values(span)
        assert "mlflow.spanInputs" not in span.attributes
        assert "mlflow.spanOutputs" not in span.attributes


@requires_postgres
def test_the_recorded_reply_is_the_one_the_transcript_keeps_with_its_stopped_note(
    client, monkeypatch, spans
):
    import json

    async def fake_get_or_create_session(session_id, output_dir, locale=None, **kwargs):
        return {"lock": asyncio.Lock()}

    async def stopped_stream(agent, message, parts):
        parts.append("Aloitan työn")
        yield agent_service.sse({"delta": "Aloitan työn"})
        yield agent_service.sse({"stopped": True, "tool": None})

    monkeypatch.setattr(agent_service, "get_or_create_session", fake_get_or_create_session)
    monkeypatch.setattr(agent_service, "stream_turn_for", stopped_stream)
    monkeypatch.setenv("WIZARD_AIOPS_RECORD_TEXT", "1")
    headers = {"X-Wizard-User-Id": "text-user"}
    sid = client.post(
        "/sessions",
        json={
            "user_id": "text-user",
            "title": "T",
            "aiops_recording": "stored",
            "aiops_notice_version": 2,
        },
        headers={"X-Wizard-User-Id": "text-user"},
    ).json()["id"]

    client.post(
        f"/sessions/{sid}/chat", json={"message": "Tee tämä", "locale": "fi"}, headers=headers
    )

    user, reply = client.get(f"/sessions/{sid}", headers=headers).json()["metadata"]["messages"]
    assert reply["content"] == f"Aloitan työn\n\n{agent_service.stopped_note('fi')}"
    (turn,) = spans("wizard.turn")
    (said,) = json.loads(turn.attributes["mlflow.spanInputs"])["messages"]
    (answered,) = json.loads(turn.attributes["mlflow.spanOutputs"])["messages"]
    # The same two texts the user sees in the conversation, the server's note included.
    assert said["content"] == user["content"] == "Tee tämä"
    assert answered["content"] == reply["content"]


@requires_postgres
def test_a_session_answered_in_its_chat_under_the_first_notice_records_no_text(
    client, monkeypatch, spans
):
    # A page that still showed "text is not stored" names no notice with its answer.
    _fake_reply(monkeypatch)
    monkeypatch.setenv("WIZARD_AIOPS_RECORD_TEXT", "1")
    headers = {"X-Wizard-User-Id": "text-user"}
    sid = client.post("/sessions", json={"user_id": "text-user", "title": "T"}).json()["id"]
    client.post(f"/sessions/{sid}/recording", json={"aiops_recording": "stored"}, headers=headers)
    # The same answer pressed again on a page with the new notice changes nothing.
    client.post(
        f"/sessions/{sid}/recording",
        json={"aiops_recording": "stored", "notice_version": 2},
        headers=headers,
    )

    client.post(f"/sessions/{sid}/chat", json={"message": "Kysymykseni"}, headers=headers)

    (turn,) = spans("wizard.turn")
    assert turn.attributes["gaik.session.id"] == sid
    root = _request_root(spans, "POST /sessions/{session_id}/chat")
    for span in (turn, root):
        assert "Kysymykseni" not in _all_values(span)
        assert "vastaukseni" not in _all_values(span)
        assert "mlflow.spanInputs" not in span.attributes
        assert "mlflow.spanOutputs" not in span.attributes


@requires_postgres
def test_a_reply_that_ends_after_the_client_left_is_on_the_turn_and_not_on_the_request(
    client, monkeypatch, spans
):
    import json

    from wizard_api.main import app

    monkeypatch.setenv("WIZARD_AIOPS_RECORD_TEXT", "1")
    sid = client.post(
        "/sessions",
        json={
            "user_id": "text-user",
            "title": "T",
            "aiops_recording": "stored",
            "aiops_notice_version": 2,
        },
        headers={"X-Wizard-User-Id": "text-user"},
    ).json()["id"]

    async def scenario() -> None:
        release = asyncio.Event()
        left = asyncio.Event()

        async def fake_get_or_create_session(session_id, output_dir, locale=None, **kwargs):
            return {"lock": asyncio.Lock()}

        async def slow_stream(agent, message, parts):
            yield agent_service.sse({"delta": "Katson"})
            await release.wait()
            parts.append("Valmista tuli.")
            yield agent_service.sse({"delta": "Valmista tuli."})
            yield agent_service.sse({"done": True})

        monkeypatch.setattr(agent_service, "get_or_create_session", fake_get_or_create_session)
        monkeypatch.setattr(agent_service, "stream_turn_for", slow_stream)

        body = json.dumps({"message": "Tee tämä"}).encode()
        delivered: list[bool] = []

        async def receive() -> dict:
            if not delivered:
                delivered.append(True)
                return {"type": "http.request", "body": body, "more_body": False}
            # The page is closed once the first words of the reply have arrived.
            await left.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            if message["type"] == "http.response.body" and b"Katson" in message.get("body", b""):
                left.set()

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": f"/sessions/{sid}/chat",
            "raw_path": f"/sessions/{sid}/chat".encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [
                (b"host", b"testserver"),
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"x-wizard-user-id", b"text-user"),
            ],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
        }
        await asyncio.wait_for(app(scope, receive, send), timeout=10)
        # The request is over and its span has ended; the turn goes on without it.
        assert left.is_set()
        assert agent_service.running_turn(sid) is not None
        release.set()
        for _ in range(500):
            if agent_service.running_turn(sid) is None:
                return
            await asyncio.sleep(0.01)
        raise AssertionError("the turn did not end")

    asyncio.run(scenario())

    (turn,) = spans("wizard.turn")
    assert "Tee tämä" in turn.attributes["mlflow.spanInputs"]
    assert "Valmista tuli." in turn.attributes["mlflow.spanOutputs"]
    # The message was known while the request was open; the reply came too late for it.
    root = _request_root(spans, "POST /sessions/{session_id}/chat")
    assert "Tee tämä" in root.attributes["mlflow.spanInputs"]
    assert "mlflow.spanOutputs" not in root.attributes
    # And it went nowhere else: the turn's span is the only one with the reply.
    with_reply = [s.name for s in _EXPORTER.get_finished_spans() if "Valmista" in _all_values(s)]
    assert with_reply == ["wizard.turn"]


@requires_postgres
def test_a_session_answered_in_its_chat_records_text_by_the_notice_it_answered(
    client, monkeypatch, spans
):
    # The web app's way: the session is made unasked and its chat asks.
    _fake_reply(monkeypatch)
    monkeypatch.setenv("WIZARD_AIOPS_RECORD_TEXT", "1")
    headers = {"X-Wizard-User-Id": "text-user"}
    sid = client.post("/sessions", json={"user_id": "text-user", "title": "T"}).json()["id"]
    client.post(
        f"/sessions/{sid}/recording",
        json={"aiops_recording": "stored", "notice_version": 2},
        headers=headers,
    )

    client.post(f"/sessions/{sid}/chat", json={"message": "Kysymykseni"}, headers=headers)

    (turn,) = spans("wizard.turn")
    assert "Kysymykseni" in turn.attributes["mlflow.spanInputs"]
    assert "vastaukseni" in turn.attributes["mlflow.spanOutputs"]


@requires_postgres
@pytest.mark.parametrize("later_step_fails", [False, True])
def test_a_turn_names_the_blueprint_version_its_draft_became(
    client, db_session, monkeypatch, spans, later_step_fails
):
    # The agent's draft is adopted as a new version after the reply: the turn
    # that made version 2 is recorded under 2, not under the 1 it started from,
    # also when a step of the sync after the adoption fails.
    from test_artifact_sync import DRAFT, write_draft
    from wizard_api.routers import sessions as sessions_router
    from wizard_api.services import session_service

    if later_step_fails:

        def reopen_fails(db, session):
            raise RuntimeError("the gate check failed")

        monkeypatch.setattr(sessions_router, "_reopen_if_approved_content_changed", reopen_fails)

    async def fake_get_or_create_session(session_id, output_dir, locale=None, **kwargs):
        return {"lock": asyncio.Lock()}

    async def fake_stream_turn_for(agent, message, parts):
        write_draft(output_dir, DRAFT)
        parts.append("ok")
        yield agent_service.sse({"done": True})

    monkeypatch.setattr(agent_service, "get_or_create_session", fake_get_or_create_session)
    monkeypatch.setattr(agent_service, "stream_turn_for", fake_stream_turn_for)
    sid = client.post("/sessions", json={"user_id": "v", "title": "V"}).json()["id"]
    output_dir = session_service.get_session(db_session, uuid.UUID(sid)).output_dir

    client.post(f"/sessions/{sid}/chat", json={"message": "tee luonnos"})

    assert client.get(f"/sessions/{sid}").json()["active_version"] == 2
    (turn,) = spans("wizard.turn")
    assert turn.attributes["gaik.config.blueprint_version"] == 2


@requires_postgres
def test_a_turn_whose_blueprint_version_cannot_be_read_says_so(client, monkeypatch, spans, caplog):
    # Only a session deleted meanwhile is passed over quietly; any other
    # failure to read the version is logged, and the turn keeps its start one.
    from wizard_api.routers import sessions as sessions_router

    async def fake_get_or_create_session(session_id, output_dir, locale=None, **kwargs):
        return {"lock": asyncio.Lock()}

    async def fake_stream_turn_for(agent, message, parts):
        parts.append("ok")
        yield agent_service.sse({"done": True})

    def sync_that_detaches(db, session):
        db.expire(session)
        db.expunge(session)  # reading it again now fails, and not as a deleted row

    monkeypatch.setattr(agent_service, "get_or_create_session", fake_get_or_create_session)
    monkeypatch.setattr(agent_service, "stream_turn_for", fake_stream_turn_for)
    monkeypatch.setattr(sessions_router, "_sync_artifacts_and_advance", sync_that_detaches)
    sid = client.post("/sessions", json={"user_id": "v", "title": "V"}).json()["id"]

    client.post(f"/sessions/{sid}/chat", json={"message": "hei"})

    (turn,) = spans("wizard.turn")
    assert turn.attributes["gaik.config.blueprint_version"] == 1
    assert "blueprint version of a turn could not be read" in caplog.text


@requires_postgres
def test_usage_is_counted_once(client, monkeypatch, spans):
    agent = {"lock": asyncio.Lock()}

    async def fake_get_or_create_session(session_id, output_dir, locale=None, **kwargs):
        return agent

    totals = iter([0.03, 0.05])  # the SDK's running total after each message

    async def fake_stream_turn_for(agent, message, parts):
        agent.setdefault("turn_results", []).append(("turn", _result(total_cost_usd=next(totals))))
        parts.append("ok")
        yield agent_service.sse({"done": True})

    monkeypatch.setattr(agent_service, "get_or_create_session", fake_get_or_create_session)
    monkeypatch.setattr(agent_service, "stream_turn_for", fake_stream_turn_for)
    sid = client.post("/sessions", json={"user_id": "u", "title": "T"}).json()["id"]

    client.post(f"/sessions/{sid}/chat", json={"message": "yksi"})
    client.post(f"/sessions/{sid}/chat", json={"message": "kaksi"})

    assert len(spans("wizard.turn")) == 2
    costs = [s.attributes["gaik.cost.usd"] for s in spans(f"chat {agent_service._model()}")]
    assert costs == [pytest.approx(0.03), pytest.approx(0.02)]


@requires_postgres
def test_a_refused_gate_approval_says_why(client, spans):
    sid = client.post("/sessions", json={"user_id": "g", "title": "G"}).json()["id"]

    response = client.patch(f"/sessions/{sid}", json={"gate_statuses": {"gate_1": "approved"}})

    assert response.status_code == 409
    (gate,) = spans("wizard.gate")
    assert gate.attributes["gaik.gate"] == "gate_1"
    assert gate.attributes["gaik.gate.from"] == "pending"
    assert gate.attributes["gaik.gate.to"] == "approved"
    assert gate.attributes["gaik.gate.refused"] == "gate_not_ready"


@requires_postgres
def test_an_approved_gate_is_recorded(client, db_session, spans):
    from helpers import write_gate_artifacts
    from wizard_api.services import session_service

    created = client.post("/sessions", json={"user_id": "g", "title": "G"}).json()
    session = session_service.get_session(db_session, uuid.UUID(created["id"]))
    write_gate_artifacts(session.output_dir, through="gate_1")

    response = client.patch(
        f"/sessions/{created['id']}", json={"gate_statuses": {"gate_1": "approved"}}
    )

    assert response.status_code == 200
    (gate,) = spans("wizard.gate")
    assert gate.attributes["gaik.gate.to"] == "approved"
    assert gate.attributes["gaik.config.blueprint_version"] == 1
    assert "gaik.gate.refused" not in gate.attributes


@requires_postgres
def test_an_approval_taken_back_from_the_panel_is_recorded_without_its_reason(
    client, db_session, spans
):
    from test_gate_reopen import _session_past_gate_2

    sid = _session_past_gate_2(client, db_session, user="panel")["id"]
    approvals = len(spans("wizard.gate"))

    client.post(f"/sessions/{sid}/gates/1/reopen", json={"reason": "Lisää kenttä: toimittaja"})

    (reopened,) = spans("wizard.gate")[approvals:]
    assert reopened.attributes["gaik.session.id"] == sid
    # Gate 1 and the approved gate after it; the gates that were pending did not change.
    assert reopened.attributes["gaik.gate"] == "gate_1, gate_2"
    assert reopened.attributes["gaik.gate.from"] == "approved, approved"
    assert reopened.attributes["gaik.gate.to"] == "pending, pending"
    assert reopened.attributes["gaik.gate.reopened_by"] == "user"
    assert "toimittaja" not in _all_values(reopened)


@requires_postgres
def test_an_approval_the_agent_takes_back_is_recorded(client, db_session, spans):
    from test_gate_reopen import _session_past_gate_2
    from wizard_api.routers import sessions as sessions_router

    sid = _session_past_gate_2(client, db_session, user="tool")["id"]
    approvals = len(spans("wizard.gate"))

    sessions_router._reopen_gate_for_agent(sid, 2, "Vaihda tarkastaja")

    (reopened,) = spans("wizard.gate")[approvals:]
    assert reopened.attributes["gaik.gate"] == "gate_2"
    assert reopened.attributes["gaik.gate.reopened_by"] == "agent"
    assert "tarkastaja" not in _all_values(reopened)


@requires_postgres
def test_a_reopening_that_is_refused_makes_no_gate_span(client, db_session, spans):
    from test_gate_reopen import _session_past_gate_2

    sid = _session_past_gate_2(client, db_session, user="refused")["id"]
    approvals = len(spans("wizard.gate"))

    assert client.post(f"/sessions/{sid}/gates/3/reopen").status_code == 409

    assert len(spans("wizard.gate")) == approvals


@requires_postgres
def test_a_request_that_changes_no_gate_makes_no_gate_span(client, spans):
    sid = client.post("/sessions", json={"user_id": "g", "title": "G"}).json()["id"]
    client.patch(f"/sessions/{sid}", json={"title": "Renamed"})
    assert spans("wizard.gate") == []


@requires_postgres
def test_a_sandbox_run_refused_before_gate_2_is_recorded(client, spans):
    sid = client.post("/sessions", json={"user_id": "s", "title": "S"}).json()["id"]

    assert client.post(f"/sessions/{sid}/runs").status_code == 409

    (start,) = spans("wizard.sandbox.start")
    assert start.attributes["gaik.sandbox.kind"] == "run"
    assert start.attributes["gaik.sandbox.refused"] == "gate_not_approved"
    assert start.attributes["gaik.config.blueprint_version"] == 1
    assert "gaik.sandbox.run_id" not in start.attributes


class _Runner:
    """Stands in for SandboxRunner: a preflight that starts and fails."""

    def __init__(self, *args, **kwargs):
        pass

    def start_check(self, session_id, version, *, user_id=None):
        return {"run_id": "run-9-chk", "phase": "pending", "reused": False}

    def check_run_of_session(self, run_id, session_id):
        pass

    def stream_logs(self, run_id):
        yield "ModuleNotFoundError: no module named 'gaik'"

    def final_status(self, run_id, **_):
        from wizard_api.services.sandbox_runner import RunStatus

        return RunStatus(run_id, "failed", exit_code=1)

    def run_kind(self, run_id):
        return "check"


@requires_postgres
def test_a_sandbox_check_is_recorded_when_it_starts_and_when_it_settles(
    client, db_session, monkeypatch, spans
):
    from test_poc_endpoints import _write_poc
    from wizard_api.services import sandbox_runner, session_service

    monkeypatch.setattr(sandbox_runner, "SandboxRunner", _Runner)
    sid = client.post("/sessions", json={"user_id": "s", "title": "S"}).json()["id"]
    _write_poc(session_service.get_session(db_session, uuid.UUID(sid)).output_dir)

    assert client.post(f"/sessions/{sid}/poc/check").status_code == 201
    client.get(f"/sessions/{sid}/runs/run-9-chk/stream")

    (start,) = spans("wizard.sandbox.start")
    assert start.attributes["gaik.sandbox.kind"] == "check"
    assert start.attributes["gaik.sandbox.run_id"] == "run-9-chk"
    assert start.attributes["gaik.config.blueprint_version"] == 1
    (result,) = spans("wizard.sandbox.result")
    assert result.attributes["gaik.sandbox.run_id"] == "run-9-chk"
    assert result.attributes["gaik.sandbox.phase"] == "failed"
    assert result.attributes["gaik.sandbox.exit_code"] == 1
    assert not result.status.is_ok
    assert "ModuleNotFoundError" not in _all_values(result)


@requires_postgres
def test_a_case_run_refused_before_gate_2_is_recorded(client, spans):
    sid = client.post("/sessions", json={"user_id": "c", "title": "C"}).json()["id"]

    response = client.post(f"/sessions/{sid}/cases/case-1/submit", json={})

    assert response.status_code in (404, 409)
    (start,) = spans("wizard.sandbox.start")
    assert start.attributes["gaik.sandbox.kind"] == "case"
    assert start.attributes["gaik.config.blueprint_version"] == 1
    assert "gaik.sandbox.refused" in start.attributes


@requires_postgres
def test_a_request_that_makes_a_blueprint_version_names_the_new_one(client, db_session, spans):
    # The ownership check names the version a request starts from; a save, an
    # undo or an edit that makes version 2 is recorded under 2.
    from wizard_api.services import blueprint_service, session_service

    sid = client.post("/sessions", json={"user_id": "v", "title": "V"}).json()["id"]
    session = session_service.get_session(db_session, uuid.UUID(sid))

    with telemetry.tracer.start_as_current_span("PATCH /sessions/{session_id}/blueprint"):
        telemetry.name_blueprint_version(session.active_version)
        blueprint_service.add_version(db_session, session, note="saved")
        db_session.commit()

    (request,) = spans("PATCH /sessions/{session_id}/blueprint")
    assert request.attributes["gaik.config.blueprint_version"] == 2


def _request_root(spans, name: str):
    """The request's own span, FastAPI's root span named by route template."""
    (root,) = [s for s in spans(name) if s.parent is None or s.parent.is_remote]
    return root


@requires_postgres
def test_a_real_request_names_its_session_and_version_on_its_root_span(client, spans):
    # MLflow reads trace tags (and the collector copies the version to one) only
    # on the root span, not on FastAPI's fastapi.dependencies/endpoint children.
    headers = {"X-Wizard-User-Id": "v"}
    sid = client.post(
        "/sessions",
        json={"user_id": "v", "title": "V", "aiops_recording": "stored"},
        headers=headers,
    )
    sid = sid.json()["id"]

    client.get(f"/sessions/{sid}", headers=headers)
    root = _request_root(spans, "GET /sessions/{session_id}")
    assert root.attributes["gaik.config.blueprint_version"] == 1
    assert root.attributes["gaik.session.id"] == sid
    assert root.attributes["gaik.agent.model"] == agent_service.agent_model()
    assert root.attributes["gaik.agent.reasoning"] == "default"

    client.post(f"/sessions/{sid}/versions", json={"note": "saved"}, headers=headers)
    root = _request_root(spans, "POST /sessions/{session_id}/versions")
    assert root.attributes["gaik.config.blueprint_version"] == 2


@requires_postgres
def test_a_blueprint_version_rolled_back_is_not_named(client, db_session, spans):
    # A write that fails after add_version rolls the version back: the request
    # keeps the version it started from, the one the session still has.
    from wizard_api.services import blueprint_service, session_service

    sid = client.post("/sessions", json={"user_id": "v", "title": "V"}).json()["id"]
    session = session_service.get_session(db_session, uuid.UUID(sid))

    with telemetry.tracer.start_as_current_span("PATCH /sessions/{session_id}/blueprint"):
        telemetry.name_blueprint_version(session.active_version)
        blueprint_service.add_version(db_session, session, note="saved")
        db_session.rollback()
        db_session.commit()  # a later commit does not bring the version back

    (request,) = spans("PATCH /sessions/{session_id}/blueprint")
    assert request.attributes["gaik.config.blueprint_version"] == 1


@requires_postgres
def test_a_saved_version_stays_saved_when_naming_it_fails(
    client, db_session, monkeypatch, spans, caplog
):
    # Naming runs after the commit: an error there must not reach the request
    # as a failed write when the version is already in the database.
    from wizard_api.services import blueprint_service, session_service

    sid = client.post("/sessions", json={"user_id": "v", "title": "V"}).json()["id"]
    session = session_service.get_session(db_session, uuid.UUID(sid))

    def broken(version, span=None):
        raise RuntimeError("telemetry broke")

    with telemetry.tracer.start_as_current_span("PATCH /sessions/{session_id}/blueprint"):
        blueprint_service.add_version(db_session, session, note="saved")
        monkeypatch.setattr(telemetry, "name_blueprint_version", broken)
        db_session.commit()

    versions = blueprint_service.list_versions(db_session, uuid.UUID(sid))
    assert [v.version for v in versions] == [1, 2]
    assert "could not be named" in caplog.text


def test_an_ended_span_keeps_its_blueprint_version(spans):
    # A turn outlives its request: a version made in the turn leaves the
    # request's ended span as it was.
    with telemetry.tracer.start_as_current_span("request") as span:
        telemetry.name_blueprint_version(1)
    telemetry.name_blueprint_version(2, span)

    (request,) = spans("request")
    assert request.attributes["gaik.config.blueprint_version"] == 1


def test_the_agents_model_and_reasoning_level_go_on_the_request_span(spans):
    with telemetry.tracer.start_as_current_span("request"):
        telemetry.name_agent("claude-sonnet-x", "high")

    (request,) = spans("request")
    assert request.attributes["gaik.agent.model"] == "claude-sonnet-x"
    assert request.attributes["gaik.agent.reasoning"] == "high"


def test_an_agent_given_no_reasoning_level_is_named_default(spans):
    with telemetry.tracer.start_as_current_span("request"):
        telemetry.name_agent("claude-sonnet-x", None)

    (request,) = spans("request")
    assert request.attributes["gaik.agent.reasoning"] == "default"


def test_an_ended_span_is_not_named_an_agent(spans):
    with telemetry.tracer.start_as_current_span("request") as span:
        pass
    telemetry.name_agent("claude-sonnet-x", "high", span)

    (request,) = spans("request")
    assert "gaik.agent.model" not in request.attributes


@pytest.mark.parametrize(
    ("value", "on"), [(None, False), ("", False), ("0", False), ("true", False), ("1", True)]
)
def test_message_text_is_off_unless_the_deployment_switches_it_on(monkeypatch, value, on):
    from wizard_api import config

    if value is None:
        monkeypatch.delenv("WIZARD_AIOPS_RECORD_TEXT", raising=False)
    else:
        monkeypatch.setenv("WIZARD_AIOPS_RECORD_TEXT", value)
    assert config.trace_text_enabled() is on


def test_a_message_and_a_reply_are_recorded_in_the_shape_mlflow_reads_as_a_conversation():
    import json

    said = telemetry.message_attributes('Hyvää päivää,\n"lasku" tänne')
    answered = telemetry.reply_attributes("Selvä.")

    assert json.loads(said["mlflow.spanInputs"]) == {
        "messages": [{"role": "user", "content": 'Hyvää päivää,\n"lasku" tänne'}]
    }
    assert json.loads(answered["mlflow.spanOutputs"]) == {
        "messages": [{"role": "assistant", "content": "Selvä."}]
    }
    # Letters are kept as written, so MLflow's preview reads as the text did.
    assert "päivää" in said["mlflow.spanInputs"]
    assert not [name for name in said | answered if "truncated" in name]


def test_a_text_longer_than_the_limit_is_cut_and_said_to_be_cut():
    import json

    limit = telemetry.TEXT_MAX_CHARS

    whole = telemetry.message_attributes("a" * limit)
    cut = telemetry.message_attributes("a" * limit + "loppu")

    assert "gaik.content.message.truncated" not in whole
    assert cut["gaik.content.message.truncated"] is True
    # Cut before encoding: what is recorded is still JSON, with the text's start.
    assert json.loads(cut["mlflow.spanInputs"])["messages"][0]["content"] == "a" * limit


def test_a_cut_message_and_a_cut_reply_are_told_apart():
    long = "a" * (telemetry.TEXT_MAX_CHARS + 1)

    # One span has both texts: a cut message must not say the reply was cut too.
    turn = telemetry.message_attributes(long) | telemetry.reply_attributes("Lyhyt vastaus.")

    assert turn["gaik.content.message.truncated"] is True
    assert "gaik.content.reply.truncated" not in turn
    assert telemetry.reply_attributes(long)["gaik.content.reply.truncated"] is True


@pytest.mark.parametrize(
    ("switch", "answer", "notice", "recorded"),
    [
        ("1", "stored", 2, True),
        ("1", "stored", 1, False),  # answered the notice that said text is not stored
        ("1", "not_stored", 2, False),
        ("1", "not_asked", 2, False),
        (None, "stored", 2, False),  # the deployment has not switched it on
    ],
)
def test_text_is_recorded_only_with_the_switch_and_an_answer_to_the_notice_that_names_it(
    monkeypatch, switch, answer, notice, recorded
):
    if switch is None:
        monkeypatch.delenv("WIZARD_AIOPS_RECORD_TEXT", raising=False)
    else:
        monkeypatch.setenv("WIZARD_AIOPS_RECORD_TEXT", switch)
    assert telemetry.text_recorded(answer, notice) is recorded


def test_text_goes_on_the_requests_span_while_it_is_open_and_not_after(spans):
    said = telemetry.message_attributes("Kysymys")
    with telemetry.tracer.start_as_current_span("request") as span:
        token = telemetry._request_span.set(span)
        try:
            telemetry.record_on_request(said)
        finally:
            telemetry._request_span.reset(token)
    # The turn outlived its request: the reply has no open request span to go on.
    token = telemetry._request_span.set(span)
    try:
        telemetry.record_on_request(telemetry.reply_attributes("Vastaus"))
    finally:
        telemetry._request_span.reset(token)

    (request,) = spans("request")
    assert request.attributes["mlflow.spanInputs"] == said["mlflow.spanInputs"]
    assert "mlflow.spanOutputs" not in request.attributes


def test_text_goes_on_no_span_when_there_is_no_request(spans):
    # Outside a request the current span is some other work's, a sandbox start's say.
    assert telemetry._request_span.get() is None
    with telemetry.tracer.start_as_current_span("wizard.sandbox.start"):
        telemetry.record_on_request(telemetry.message_attributes("Kysymys"))

    (other,) = spans("wizard.sandbox.start")
    assert "mlflow.spanInputs" not in other.attributes
