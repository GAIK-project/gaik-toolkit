"""Traces reach MLflow through the collector, pseudonymised, in the right experiment and session.

Content is dropped on the way, except the wizard API's span inputs and outputs: the text of a chat
message and its reply, which it sends only for a session whose user allowed storing it.

Sends one synthetic llm_call span to the collector's OTLP/HTTP endpoint and reads it back from MLflow.
Skipped when the stack (collector and MLflow) is not reachable.
"""

import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

COLLECTOR = "http://127.0.0.1:4318"
# The wizard API's own way in, and the token it asks for (the compose stack's local-only value).
WIZARD_API_WAY_IN = "http://127.0.0.1:4321"
WIZARD_API_TOKEN = os.environ.get("OTLP_WIZARD_API_TOKEN", "wizard-api-local-only")
MLFLOW = "http://127.0.0.1:5000"
PROM = "http://127.0.0.1:9090"
EXPERIMENT = os.environ.get("MLFLOW_TRACES_EXPERIMENT_ID", "0")


def _get(url: str):
    with urllib.request.urlopen(url, timeout=5) as resp:
        return json.load(resp)


def _up() -> bool:
    try:
        urllib.request.urlopen(f"{MLFLOW}/health", timeout=3)
        urllib.request.urlopen(urllib.request.Request(f"{COLLECTOR}/v1/traces", data=b"{}",
                                                      headers={"Content-Type": "application/json"}), timeout=3)
    except Exception:  # noqa: BLE001
        return False
    return True


pytestmark = pytest.mark.skipif(not _up(), reason="collector or MLflow not running")


def _attr(key: str, value):
    kind = "intValue" if isinstance(value, int) else "stringValue"
    return {"key": key, "value": {kind: str(value) if kind == "intValue" else value}}


def _send_span(service: str, *extra: dict, environment: str | None = None) -> str:
    """Send one span and return its MLflow trace id (MLflow keeps the OTel trace id)."""
    trace_id = secrets.token_hex(16)
    now = time.time_ns()
    span = {
        "traceId": trace_id,
        "spanId": secrets.token_hex(8),
        "name": "chat synthetic-model",
        "kind": 3,
        "startTimeUnixNano": str(now - 1_000_000_000),
        "endTimeUnixNano": str(now),
        "attributes": [
            _attr("gaik.event.class", "llm_call"),
            _attr("gen_ai.request.model", "synthetic-model"),
            _attr("gen_ai.usage.input_tokens", 2104),
            _attr("enduser.id", "someone@example.com"),
            _attr("client.address", "192.0.2.147"),
            _attr("gen_ai.input.messages", "prompt text that must not be stored"),
            _attr("gen_ai.output.messages", "response text that must not be stored"),
            _attr("mlflow.spanInputs", "span input that must not be stored"),
            _attr("mlflow.spanOutputs", "span output that must not be stored"),
            *extra,
        ],
    }
    _post_spans(service, [span], environment=environment)
    return f"tr-{trace_id}"


def _post_spans(service: str | None, spans: list[dict], *more_resource: dict,
                environment: str | None = None, own_way_in: bool = False) -> None:
    """Send the spans in one request: they reach MLflow, or are left out, together.

    own_way_in sends them as the wizard API does, to its own receiver with its token; otherwise they
    go to the receiver every producer shares. A service of None names none.
    """
    resource = [*([_attr("service.name", service)] if service else []), *more_resource]
    if environment:
        resource.append(_attr("deployment.environment.name", environment))
    body = {"resourceSpans": [{
        "resource": {"attributes": resource},
        "scopeSpans": [{"scope": {"name": "test"}, "spans": spans}],
    }]}
    headers = {"Content-Type": "application/json"}
    if own_way_in:
        headers["Authorization"] = f"Bearer {WIZARD_API_TOKEN}"
    req = urllib.request.Request(f"{WIZARD_API_WAY_IN if own_way_in else COLLECTOR}/v1/traces",
                                 data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 200


def _find_trace(trace_id: str, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            return _get(f"{MLFLOW}/api/3.0/mlflow/traces/get?trace_id={trace_id}")["trace"]
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
        time.sleep(1)
    raise AssertionError(f"trace {trace_id} did not reach MLflow")


def _experiment_of(trace: dict) -> str:
    return trace["trace_info"]["trace_location"]["mlflow_experiment"]["experiment_id"]


def _experiment_id(name: str) -> str:
    query = urllib.parse.urlencode({"experiment_name": name})
    return _get(f"{MLFLOW}/api/2.0/mlflow/experiments/get-by-name?{query}")["experiment"]["experiment_id"]


@pytest.fixture(scope="module")
def stored_trace() -> dict:
    # An unlisted service: goes to the Default experiment.
    return _find_trace(_send_span(f"synthetic-{secrets.token_hex(4)}"))


@pytest.fixture(scope="module")
def stored_span(stored_trace) -> dict:
    [span] = stored_trace["spans"]
    return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}


def test_trace_reaches_mlflow_with_its_measures(stored_span):
    assert stored_span["gaik.event.class"] == "llm_call"
    assert stored_span["gen_ai.request.model"] == "synthetic-model"
    assert int(stored_span["gen_ai.usage.input_tokens"]) == 2104


def test_identity_is_replaced_by_a_pseudonym(stored_span):
    assert "enduser.id" not in stored_span
    assert len(stored_span["enduser.pseudo.id"]) == 64
    assert "someone@example.com" not in json.dumps(stored_span)


def test_client_address_is_masked(stored_span):
    assert stored_span["client.address"] == "192.0.2.0"


def test_prompt_and_response_content_is_dropped(stored_span):
    assert "gen_ai.input.messages" not in stored_span
    assert "gen_ai.output.messages" not in stored_span
    assert "mlflow.spanInputs" not in stored_span
    assert "mlflow.spanOutputs" not in stored_span
    assert "must not be stored" not in json.dumps(stored_span)


def test_content_is_dropped_from_the_trace_too(stored_trace):
    # MLflow shows a trace's request and response in its list: neither is filled from dropped content.
    assert "must not be stored" not in json.dumps(stored_trace)


def _conversation(role: str, text: str) -> str:
    """One chat message as the wizard API writes a span's input or output."""
    return json.dumps({"messages": [{"role": role, "content": text}]}, ensure_ascii=False)


def _wizard_chat_trace(*extra: dict) -> tuple[str, list[dict]]:
    """A chat request as the wizard API sends it: the request's spans and its wizard.turn, with text."""
    trace_id, spans = _request_trace("POST /sessions/{session_id}/chat", "/sessions/{session_id}/chat",
                                     "wizard_api.routers.sessions.chat")
    root = spans[0]
    turn = {**root, "spanId": secrets.token_hex(8), "parentSpanId": root["spanId"], "name": "wizard.turn",
            "kind": 1, "attributes": []}
    for span in (root, turn):
        span["attributes"] += [
            _attr("mlflow.spanInputs", _conversation("user", "What is on the café’s invoice?\nThanks.")),
            _attr("mlflow.spanOutputs", _conversation("assistant", "Three lines, 12,50 € in all.")),
            *extra,
        ]
    return trace_id, [*spans, turn]


def _span_attributes(trace: dict, name: str) -> dict:
    [span] = [s for s in trace["spans"] if s["name"] == name]
    return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}


def test_the_wizard_apis_message_and_reply_text_reach_mlflow():
    trace_id, spans = _wizard_chat_trace()
    _post_spans("wizard-v2-api", spans, own_way_in=True)
    trace = _find_trace(trace_id)
    # The trace's request and response, which MLflow reads from the root span, as the text was written.
    assert trace["trace_info"]["request_preview"] == "What is on the café’s invoice?\nThanks."
    assert trace["trace_info"]["response_preview"] == "Three lines, 12,50 € in all."
    for name in ("POST /sessions/{session_id}/chat", "wizard.turn"):
        # MLflow hands the conversation back as a structure, not as the string that was sent.
        attributes = {key: json.dumps(value, ensure_ascii=False)
                      for key, value in _span_attributes(trace, name).items()}
        assert "What is on the café’s invoice?" in attributes["mlflow.spanInputs"]
        assert "Three lines, 12,50 € in all." in attributes["mlflow.spanOutputs"]


def test_the_same_text_from_another_producer_is_dropped():
    trace_id, spans = _wizard_chat_trace()
    _post_spans(f"synthetic-{secrets.token_hex(4)}", spans)
    trace = _find_trace(trace_id)
    assert "invoice" not in json.dumps(trace, ensure_ascii=False).lower()
    assert "request_preview" not in trace["trace_info"]
    assert "response_preview" not in trace["trace_info"]


def test_text_from_a_sender_that_only_says_it_is_the_wizard_api_is_dropped():
    # The service name is the sender's own word. The same spans under the same name, sent the way every
    # producer can send, lose their text.
    trace_id, spans = _wizard_chat_trace()
    _post_spans("wizard-v2-api", spans)
    trace = _find_trace(trace_id)
    assert "invoice" not in json.dumps(trace, ensure_ascii=False).lower()
    assert "request_preview" not in trace["trace_info"]
    assert "response_preview" not in trace["trace_info"]
    for name in ("POST /sessions/{session_id}/chat", "wizard.turn"):
        attributes = _span_attributes(trace, name)
        assert "mlflow.spanInputs" not in attributes and "mlflow.spanOutputs" not in attributes


@pytest.mark.parametrize("authorization", [None, "Bearer not-the-token", WIZARD_API_TOKEN],
                         ids=["no token", "another token", "the token without its scheme"])
@pytest.mark.parametrize("signal", ["traces", "logs", "metrics"])
def test_the_wizard_apis_own_way_in_refuses_a_request_without_its_token(signal, authorization):
    headers = {"Content-Type": "application/json"}
    if authorization:
        headers["Authorization"] = authorization
    req = urllib.request.Request(f"{WIZARD_API_WAY_IN}/v1/{signal}", data=b"{}", headers=headers)
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(req, timeout=5)
    assert refused.value.code == 401


# What the shared way in does with text must not depend on what else a request carries, or on how its
# attribute lists are written: OTLP lets a list name a key more than once.
EXTRAS = {
    "resource-1": ([("service.name", "wizard-v2-api")] * 2, []),
    "resource-2": ([("gaik.collector.sender", "wizard-v2-api")], []),
    "resource-3": ([("gaik.collector.sender", "wizard-v2-api")] * 2, []),
    "resource-4": ([("gaik.collector.sender", "wizard-v2-api")] * 3, []),
    "span-1": ([], [("mlflow.spanInputs", "the invoice once more"),
                    ("mlflow.spanOutputs", "the invoice once more")] * 2),
}


@pytest.mark.parametrize("on_resource,on_spans", EXTRAS.values(), ids=EXTRAS.keys())
def test_text_by_the_shared_way_in_is_dropped_whatever_else_the_request_carries(on_resource, on_spans):
    trace_id, spans = _wizard_chat_trace(*(_attr(key, value) for key, value in on_spans))
    _post_spans("wizard-v2-api", spans, *(_attr(key, value) for key, value in on_resource))
    trace = _find_trace(trace_id)
    assert "invoice" not in json.dumps(trace, ensure_ascii=False).lower()
    assert "request_preview" not in trace["trace_info"]
    assert "response_preview" not in trace["trace_info"]
    for name in ("POST /sessions/{session_id}/chat", "wizard.turn"):
        attributes = _span_attributes(trace, name)
        assert "mlflow.spanInputs" not in attributes and "mlflow.spanOutputs" not in attributes


def test_span_text_on_another_span_of_the_wizard_api_is_dropped():
    # The exception is for the chat turn and the chat request, not for the service's every span.
    trace_id, spans = _wizard_chat_trace()
    root = spans[0]
    elsewhere = [
        _attr("mlflow.spanInputs", _conversation("user", "input that must not be stored")),
        _attr("mlflow.spanOutputs", _conversation("assistant", "output that must not be stored")),
    ]
    model_call = {**root, "spanId": secrets.token_hex(8), "parentSpanId": root["spanId"],
                  "name": "chat synthetic-model", "kind": 3, "attributes": list(elsewhere)}
    [endpoint] = [s for s in spans if s["name"] == "fastapi.endpoint"]
    endpoint["attributes"] += elsewhere
    _post_spans("wizard-v2-api", [*spans, model_call], own_way_in=True)
    trace = _find_trace(trace_id)
    assert "must not be stored" not in json.dumps(trace)
    for name in ("chat synthetic-model", "fastapi.endpoint"):
        attributes = _span_attributes(trace, name)
        assert "mlflow.spanInputs" not in attributes and "mlflow.spanOutputs" not in attributes
    # The two spans the text belongs on kept theirs.
    assert "mlflow.spanInputs" in _span_attributes(trace, "wizard.turn")


def test_span_text_on_a_span_event_is_dropped_also_from_the_wizard_api():
    trace_id, spans = _wizard_chat_trace()
    [turn] = [s for s in spans if s["name"] == "wizard.turn"]
    turn["events"] = [{
        "timeUnixNano": turn["endTimeUnixNano"], "name": "note",
        "attributes": [_attr("mlflow.spanInputs", "event text that must not be stored"),
                       _attr("mlflow.spanOutputs", "event text that must not be stored")],
    }]
    _post_spans("wizard-v2-api", spans, own_way_in=True)
    trace = _find_trace(trace_id)
    assert "must not be stored" not in json.dumps(trace)
    # The span's own text, which is allowed, is still there.
    assert "mlflow.spanInputs" in _span_attributes(trace, "wizard.turn")


def test_span_text_from_a_producer_that_names_no_service_is_dropped():
    # The exception is for one named service: a span that names none is not it, also when it comes
    # in by the wizard API's own way in.
    trace_id, spans = _wizard_chat_trace()
    _post_spans(None, spans, environment="nameless", own_way_in=True)
    trace = _find_trace(trace_id)
    assert "invoice" not in json.dumps(trace, ensure_ascii=False).lower()
    assert "mlflow.spanInputs" not in _span_attributes(trace, "wizard.turn")


def test_the_wizard_apis_gen_ai_content_is_dropped_like_everyones():
    # Only the span inputs and outputs are excepted, not the service as a whole.
    trace_id, spans = _wizard_chat_trace(_attr("gen_ai.input.messages", "prompt text that must not be stored"),
                                         _attr("gen_ai.prompt.0.content", "prompt text that must not be stored"))
    _post_spans("wizard-v2-api", spans, own_way_in=True)
    trace = _find_trace(trace_id)
    assert "must not be stored" not in json.dumps(trace)
    assert "gen_ai.input.messages" not in _span_attributes(trace, "wizard.turn")


BLUEPRINT_VERSION = "gaik.config.blueprint_version"


def _traces_matching(experiment_id: str, filter_string: str) -> set[str]:
    body = {"locations": [{"type": "MLFLOW_EXPERIMENT", "mlflow_experiment": {"experiment_id": experiment_id}}],
            "filter": filter_string, "max_results": 100}
    req = urllib.request.Request(f"{MLFLOW}/api/3.0/mlflow/traces/search", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        return {t["trace_id"] for t in json.load(resp).get("traces", [])}


def test_a_spans_blueprint_version_becomes_a_trace_tag():
    # WP5 M2: the wizard names the session's blueprint version on its spans.
    trace = _find_trace(_send_span("example-producer", _attr(BLUEPRINT_VERSION, 3)))
    assert trace["trace_info"].get("tags", {})[BLUEPRINT_VERSION] == "3"


def test_only_the_root_span_carries_the_trace_tag_attribute():
    # MLflow reads mlflow.traceTag.* on the root span only; a child span keeps just its own attribute.
    trace_id, spans = _request_trace("POST /sessions/{session_id}/chat", "/sessions/{session_id}/chat",
                                     "wizard_api.routers.sessions.chat")
    for span in spans:
        span["attributes"].append(_attr(BLUEPRINT_VERSION, 4))
    _post_spans("example-producer", spans)
    trace = _find_trace(trace_id)
    keys = {s["name"]: {a["key"] for a in s["attributes"]} for s in trace["spans"]}
    assert trace["trace_info"].get("tags", {})[BLUEPRINT_VERSION] == "4"
    assert BLUEPRINT_VERSION in keys["fastapi.endpoint"]
    assert f"mlflow.traceTag.{BLUEPRINT_VERSION}" not in keys["fastapi.endpoint"]


def test_a_trace_without_a_blueprint_version_gets_no_tag(stored_trace):
    assert BLUEPRINT_VERSION not in stored_trace["trace_info"].get("tags", {})


def test_the_trace_search_tells_blueprint_versions_apart():
    # A tag of this run's own, so traces left by earlier runs cannot crowd these out of the results.
    run = secrets.token_hex(4)
    marked = _attr("mlflow.traceTag.test_run", run)
    first = _send_span("example-producer", _attr(BLUEPRINT_VERSION, 1), marked)
    second = _send_span("example-producer", _attr(BLUEPRINT_VERSION, 2), marked)
    for trace_id in (first, second):
        _find_trace(trace_id)
    experiment = _experiment_id("example-producer")
    assert _traces_matching(experiment, f"tags.test_run = '{run}'") == {first, second}
    assert _traces_matching(experiment, f"tags.test_run = '{run}' AND tags.`{BLUEPRINT_VERSION}` = '2'") == {second}


@pytest.mark.parametrize(("attribute", "value"), [("gaik.agent.model", "synthetic-model-2"),
                                                 ("gaik.agent.reasoning", "high")])
def test_the_agents_model_and_reasoning_level_become_trace_tags(attribute, value):
    # WP5: sessions are compared by the model the agent ran on and how hard it reasoned.
    trace = _find_trace(_send_span("example-producer", _attr(attribute, value)))
    assert trace["trace_info"].get("tags", {})[attribute] == value


def test_a_trace_without_an_agent_gets_neither_tag(stored_trace):
    tags = stored_trace["trace_info"].get("tags", {})
    assert "gaik.agent.model" not in tags and "gaik.agent.reasoning" not in tags


def test_the_service_version_and_environment_become_trace_tags_by_themselves():
    # No collector rule: MLflow makes resource attributes tags. The wizard sends its build
    # version as service.version, and each environment names itself.
    trace_id, spans = _request_trace("POST /sessions/{session_id}/chat", "/sessions/{session_id}/chat",
                                     "wizard_api.routers.sessions.chat")
    _post_spans("example-producer", spans, _attr("service.version", "0.5.2-test"), environment="s4")
    tags = _find_trace(trace_id)["trace_info"].get("tags", {})
    assert tags["service.version"] == "0.5.2-test"
    assert tags["deployment.environment.name"] == "s4"


def test_a_listed_application_gets_its_own_experiment():
    # example-producer is in the default MLFLOW_EXPERIMENTS list (deploy/compose/docker-compose.yml).
    trace = _find_trace(_send_span("example-producer"))
    assert _experiment_of(trace) == _experiment_id("example-producer")
    assert _experiment_of(trace) != EXPERIMENT


def test_an_unlisted_service_goes_to_the_default_experiment(stored_trace):
    assert _experiment_of(stored_trace) == EXPERIMENT


def _session_of(trace: dict) -> str | None:
    return trace["trace_info"].get("trace_metadata", {}).get("mlflow.trace.session")


def _attributes(trace: dict) -> dict:
    [span] = trace["spans"]
    return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}


def test_a_wizard_session_becomes_one_mlflow_session_under_a_pseudonym():
    session = f"wizard-session-{secrets.token_hex(4)}"
    first = _find_trace(_send_span("synthetic-wizard", _attr("gaik.session.id", session)))
    second = _find_trace(_send_span("synthetic-wizard", _attr("gaik.session.id", session)))
    pseudonym = _session_of(first)
    assert pseudonym == _session_of(second)
    assert len(pseudonym) == 64 and pseudonym != session
    # The raw id, which leads to the session's owner, is stored nowhere.
    assert _attributes(first)["gaik.session.id"] == pseudonym
    assert session not in json.dumps(first)


def test_a_producers_own_session_id_wins_and_is_pseudonymised_too():
    own = f"producer-session-{secrets.token_hex(4)}"
    wizard = f"wizard-session-{secrets.token_hex(4)}"
    both = _find_trace(_send_span("synthetic-wizard", _attr("session.id", own), _attr("gaik.session.id", wizard)))
    own_only = _find_trace(_send_span("synthetic-wizard", _attr("session.id", own)))
    wizard_only = _find_trace(_send_span("synthetic-wizard", _attr("gaik.session.id", wizard)))
    # The producer's session.id names the session, as its pseudonym, not the wizard's id.
    assert _session_of(both) == _session_of(own_only) != _session_of(wizard_only)
    assert len(_session_of(both)) == 64
    assert own not in json.dumps(both) and wizard not in json.dumps(both)


def test_a_trace_without_a_session_gets_none(stored_trace):
    assert _session_of(stored_trace) is None


def _prometheus_up() -> bool:
    try:
        urllib.request.urlopen(f"{PROM}/-/ready", timeout=3)
    except Exception:  # noqa: BLE001
        return False
    return True


needs_prometheus = pytest.mark.skipif(not _prometheus_up(), reason="Prometheus not running")

HEALTH = ("GET /health", "/health", "wizard_api.main.health")
OPEN_SESSION = ("GET /sessions/{session_id}", "/sessions/{session_id}", "wizard_api.routers.sessions.get_session")
LIST_SESSIONS = ("GET /sessions", "/sessions", "wizard_api.routers.sessions.list_sessions")
PATCH_SESSION = ("PATCH /sessions/{session_id}", "/sessions/{session_id}", "wizard_api.routers.sessions.update_session")
POC_FILES = ("GET /sessions/{session_id}/poc/files", "/sessions/{session_id}/poc/files",
             "wizard_api.routers.sessions.list_poc_files")
REJOIN_STREAM = ("GET /sessions/{session_id}/chat/stream", "/sessions/{session_id}/chat/stream",
                 "wizard_api.routers.sessions.chat_stream")
POC_UPLOAD = ("POST /sessions/{session_id}/poc/input", "/sessions/{session_id}/poc/input",
              "wizard_api.routers.sessions.upload_poc_input")
ERROR = 2  # OTLP STATUS_CODE_ERROR


def _request_trace(name: str, route: str, function: str, status: int = 0,
                   child_status: int = 0) -> tuple[str, list[dict]]:
    """A server span and one FastAPI child span, as the wizard API's instrumentation sends them."""
    trace_id, root_id = secrets.token_hex(16), secrets.token_hex(8)
    now = time.time_ns()
    common = {"traceId": trace_id, "startTimeUnixNano": str(now - 3_000_000), "endTimeUnixNano": str(now)}
    spans = [
        {**common, "spanId": root_id, "name": name, "kind": 2, "status": {"code": status},
         "attributes": [_attr("http.route", route)]},
        {**common, "spanId": secrets.token_hex(8), "parentSpanId": root_id, "name": "fastapi.endpoint", "kind": 1,
         "status": {"code": child_status}, "attributes": [_attr("code.function.name", function)]},
    ]
    return f"tr-{trace_id}", spans


def _requests_counted(service: str, span_name: str) -> float:
    expr = f'sum(traces_span_metrics_calls_total{{service_name="{service}", span_name="{span_name}"}})'
    result = _get(f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": expr}))["data"]["result"]
    return float(result[0]["value"][1]) if result else 0.0


def _wait_until_counted(service: str, span_name: str, counted_before: float) -> None:
    deadline = time.monotonic() + 30
    while _requests_counted(service, span_name) <= counted_before:
        assert time.monotonic() < deadline, f"{span_name} was not counted in the span metrics"
        time.sleep(1)


def _stored_and_left_out(service: str, kept: tuple, *left_out: tuple) -> dict:
    """Send the requests in one OTLP request, the kept one last; return it once MLflow has it.

    One request is one export to MLflow, so when the kept trace is stored the others were handled in
    the same call: none of them may be there, now or a little later.
    """
    sent = [_request_trace(*request) for request in left_out]
    kept_id, kept_spans = _request_trace(*kept)
    _post_spans(service, [span for _, spans in sent for span in spans] + kept_spans)
    stored = _find_trace(kept_id)
    for _ in range(3):
        for trace_id, _spans in sent:
            with pytest.raises(urllib.error.HTTPError) as missing:
                _get(f"{MLFLOW}/api/3.0/mlflow/traces/get?trace_id={trace_id}")
            assert missing.value.code == 404
        time.sleep(1)
    return stored


@needs_prometheus
def test_health_probes_stay_out_of_mlflow_and_in_the_span_metrics():
    counted_before = _requests_counted("wizard-v2-api", "GET /health")
    # A probe that fails is left out as well: an outage must not fill MLflow with probes.
    kept = _stored_and_left_out("wizard-v2-api", PATCH_SESSION, HEALTH, (*HEALTH, ERROR, ERROR))
    assert _experiment_of(kept) == _experiment_id("wizard-v2-api")
    # Prometheus still counts the probe: the span metrics are taken before the filter.
    _wait_until_counted("wizard-v2-api", "GET /health", counted_before)


def test_the_filter_is_the_wizard_apis_alone():
    # The probe's spans from another application are stored, both of them.
    trace_id, spans = _request_trace(*HEALTH)
    _post_spans("example-producer", spans)
    assert len(_find_trace(trace_id)["spans"]) == 2


@needs_prometheus
def test_page_requests_without_a_session_stay_out_of_mlflow_and_in_the_span_metrics():
    counted_before = _requests_counted("wizard-v2-api", "GET /sessions/{session_id}")
    # A PATCH of the session has the same route as opening it, and is stored with both its spans.
    # A refused request (4xx) marks only the child span as an error: it is left out whole.
    refused = (*OPEN_SESSION, 0, ERROR)
    patched = _stored_and_left_out("wizard-v2-api", PATCH_SESSION, OPEN_SESSION, LIST_SESSIONS, refused)
    assert len(patched["spans"]) == 2
    _wait_until_counted("wizard-v2-api", "GET /sessions/{session_id}", counted_before)


def test_what_the_page_reads_in_the_background_stays_out_of_mlflow_and_what_the_user_does_is_stored():
    # The PoC tab lists the package's files every few seconds and a reply's stream is rejoined; an
    # upload to the same tab is something the user did, and is stored with both its spans.
    uploaded = _stored_and_left_out("wizard-v2-api", POC_UPLOAD, POC_FILES, REJOIN_STREAM)
    assert len(uploaded["spans"]) == 2


def test_a_failed_page_request_keeps_its_server_span_in_mlflow():
    # The same request that is left out when it succeeds: failed by the API (5xx), its server span is
    # stored, with the route and the error status; the child spans are not.
    trace_id, spans = _request_trace(*OPEN_SESSION, status=ERROR, child_status=ERROR)
    _post_spans("wizard-v2-api", spans)
    [span] = _find_trace(trace_id)["spans"]
    assert span["name"] == "GET /sessions/{session_id}"


# MLflow stores a trace's resource attributes as its tags, so every environment of an application
# shares its one experiment and the trace search filters by the environment's tag.
ENVIRONMENT = "deployment.environment.name"


def _tags(trace: dict) -> dict:
    return trace["trace_info"].get("tags", {})


def _search(experiment_id: str, filter_string: str) -> set[str]:
    body = {"locations": [{"type": "MLFLOW_EXPERIMENT", "mlflow_experiment": {"experiment_id": experiment_id}}],
            "filter": filter_string, "max_results": 100}
    req = urllib.request.Request(f"{MLFLOW}/api/3.0/mlflow/traces/search", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        return {t["trace_id"] for t in json.load(resp).get("traces", [])}


def test_a_trace_carries_its_environment_as_a_tag():
    trace = _find_trace(_send_span("synthetic-wizard", environment="staging"))
    assert _tags(trace)[ENVIRONMENT] == "staging"


def test_a_trace_without_an_environment_gets_no_tag(stored_trace):
    assert ENVIRONMENT not in _tags(stored_trace)


def test_the_environments_of_an_application_share_its_experiment_and_filter_apart():
    s4 = _send_span("example-producer", environment="s4")
    staging = _send_span("example-producer", environment="staging")
    experiment = _experiment_id("example-producer")
    assert _experiment_of(_find_trace(s4)) == _experiment_of(_find_trace(staging)) == experiment
    # The filter the READMEs give for the trace search.
    found = _search(experiment, f"tags.`{ENVIRONMENT}` = 's4'")
    assert s4 in found and staging not in found


# One endpoint setting serves the API's spans, logs and metrics, so its own way in takes all three
# to where the shared one takes them.
READER = "host=127.0.0.1 port=55432 dbname=observability user=collection_reader password=reader-local-only"


def _post_own_way_in(signal: str, body: dict) -> None:
    req = urllib.request.Request(f"{WIZARD_API_WAY_IN}/v1/{signal}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {WIZARD_API_TOKEN}"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 200


def _query(expr: str) -> list[dict]:
    return _get(f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": expr}))["data"]["result"]


@needs_prometheus
def test_spans_by_the_wizard_apis_own_way_in_are_stored_and_counted_once():
    # The two entry pipelines join before the span metrics: a span must not be counted on the way in
    # and again after it.
    service = f"own-way-in-{secrets.token_hex(4)}"
    trace_id, spans = _request_trace(*PATCH_SESSION)
    _post_spans(service, spans, own_way_in=True)
    assert sorted(s["name"] for s in _find_trace(trace_id)["spans"]) == sorted(s["name"] for s in spans)
    counted = f'sum(traces_span_metrics_calls_total{{service_name="{service}"}})'
    deadline = time.monotonic() + 30
    while not _query(counted):
        assert time.monotonic() < deadline, "the spans were not counted in the span metrics"
        time.sleep(1)
    # Still the number of spans sent after the span metrics have been flushed a few more times.
    time.sleep(12)
    assert float(_query(counted)[0]["value"][1]) == len(spans)


def test_a_log_record_by_the_wizard_apis_own_way_in_reaches_the_audit_store():
    psycopg = pytest.importorskip("psycopg")
    service = f"own-way-in-{secrets.token_hex(4)}"
    _post_own_way_in("logs", {"resourceLogs": [{
        "resource": {"attributes": [_attr("service.name", service)]},
        "scopeLogs": [{"logRecords": [{"attributes": [
            _attr("gaik.event.class", "audit"), _attr("event.name", "auth.login"),
            _attr("gaik.audit.outcome", "success"), _attr("enduser.id", "someone@example.com")]}]}],
    }]})
    deadline = time.monotonic() + 30
    row = None
    while row is None and time.monotonic() < deadline:
        with psycopg.connect(READER) as conn:
            row = conn.execute("SELECT actor_pseudo_id, attributes::text FROM collection.audit_events"
                               " WHERE service_name = %s", (service,)).fetchone()
        time.sleep(1)
    assert row, "the log record did not reach the audit store"
    # Through the same privacy rules as by the shared way in.
    assert len(row[0]) == 64 and "someone@example.com" not in row[1]


@needs_prometheus
def test_a_metric_by_the_wizard_apis_own_way_in_reaches_prometheus():
    name = f"own_way_in_{secrets.token_hex(4)}"
    now = time.time_ns()
    _post_own_way_in("metrics", {"resourceMetrics": [{
        "resource": {"attributes": [_attr("service.name", "wizard-v2-api")]},
        "scopeMetrics": [{"scope": {"name": "test"}, "metrics": [{
            "name": name,
            "sum": {"aggregationTemporality": 2, "isMonotonic": True, "dataPoints": [
                {"asInt": "7", "startTimeUnixNano": str(now - 1_000_000_000), "timeUnixNano": str(now)}]},
        }]}],
    }]})
    deadline = time.monotonic() + 30
    while not (found := _query(f'{{__name__=~"{name}.*"}}')):
        assert time.monotonic() < deadline, "the metric did not reach Prometheus"
        time.sleep(1)
    assert [float(series["value"][1]) for series in found] == [7.0]
