"""One pseudonym per user across destinations, and the two collector configs kept in step.

The collector pseudonymises once, before branching, so an audit row in Postgres and a trace in MLflow
carry the same pseudonym for the same identity. The stack test is skipped when the stack is
not running; the config test always runs.
"""

import json
import re
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path

import psycopg
import pytest
import yaml

OTLP = "http://127.0.0.1:4318"
MLFLOW = "http://127.0.0.1:5000"
READER = "host=127.0.0.1 port=55432 dbname=observability user=collection_reader password=reader-local-only"
COMPOSE = Path(__file__).resolve().parents[4] / "deploy" / "compose"


def _privacy_statements(path: Path, key_source: str) -> list[str]:
    text = path.read_text()
    block = text[text.index("  transform/privacy:"):]
    # Up to the next processor, whose name may hold a hyphen.
    block = block[: re.search(r"\n  [a-z][\w/-]*:\n", block[1:]).start() + 1]
    lines = [line.strip() for line in block.splitlines() if line.strip().startswith(("- set", "- delete", "- replace"))]
    return [line.replace(key_source, "<key>") for line in lines]


def test_the_openbao_overlay_differs_from_the_base_only_in_the_key_source():
    base = _privacy_statements(COMPOSE / "otel-collector.yaml", "${env:PSEUDONYM_KEY}")
    vault = _privacy_statements(COMPOSE / "openbao" / "otel-collector.openbao.yaml", "${file:/run/bao/pseudonym_key}")
    assert base and base == vault


TEXT = r'delete_matching_keys(span.attributes, "^mlflow\\.span(Inputs|Outputs)$$")'
WIZARD_API_SPANS = (' where resource.attributes["service.name"] != "wizard-v2-api"'
                    ' or (span.name != "wizard.turn" and span.name != "POST /sessions/{session_id}/chat")')


def test_content_is_dropped_for_every_producer_but_the_wizard_apis_span_inputs_and_outputs():
    statements = _privacy_statements(COMPOSE / "otel-collector.yaml", "${env:PSEUDONYM_KEY}")
    content = [s for s in statements if s.startswith("- delete_matching_keys(")]
    # The gen_ai content rules have no exception, on spans and on span events.
    for context in ("span", "spanevent"):
        for pattern in (r'"^gen_ai\\.(input|output)\\.messages$$"', r'"^gen_ai\\.(prompt|completion)"'):
            assert f"- delete_matching_keys({context}.attributes, {pattern})" in content, (context, pattern)
    # On span events nothing is excepted, the wizard API's span inputs and outputs neither.
    assert r'- delete_matching_keys(spanevent.attributes, "^mlflow\\.span(Inputs|Outputs)$$")' in content
    # No privacy rule has an exception. Span inputs and outputs on a span are decided where a trace
    # comes in: dropped by the shared ways in, kept by the wizard API's own on its two chat spans.
    assert [s for s in content if " where " in s] == []
    processors = yaml.safe_load((COMPOSE / "otel-collector.yaml").read_text())["processors"]
    for name, statement in (("transform/text-drop", TEXT), ("transform/text-wizard-api", TEXT + WIZARD_API_SPANS)):
        assert processors[name] == {
            "error_mode": "propagate",
            "trace_statements": [{"context": "span", "statements": [statement]}],
        }, name


def test_the_session_id_is_pseudonymised_before_it_names_the_mlflow_session():
    base = (COMPOSE / "otel-collector.yaml").read_text()
    statements = _privacy_statements(COMPOSE / "otel-collector.yaml", "${env:PSEUDONYM_KEY}")
    # Every name MLflow reads a session from, on spans and on logs.
    for context in ("span", "log"):
        for name in ("gaik.session.id", "session.id", "gen_ai.conversation.id"):
            # Hashed apart, every occurrence of the raw value removed, the hash written back once.
            pattern = name.replace(".", r"\\.")
            steps = [
                f'- set({context}.cache["{name}"], SHA256(Concat(["<key>", "session:", {context}.attributes["{name}"]], "")))'
                f' where {context}.attributes["{name}"] != nil',
                f'- delete_matching_keys({context}.attributes, "^{pattern}$$")',
                f'- set({context}.attributes["{name}"], {context}.cache["{name}"]) where {context}.cache["{name}"] != nil',
            ]
            first = statements.index(steps[0])
            assert statements[first:first + 3] == steps, (context, name)
    # The copy to session.id runs after the privacy processor, so it copies the pseudonym.
    assert "processors: [transform/privacy, transform/session, batch]" in base
    # The overlay overrides transform/privacy only; the session rule lives in the base config.
    assert "transform/session" not in (COMPOSE / "openbao" / "otel-collector.openbao.yaml").read_text()


RAHTI_INGRESS = COMPOSE.parent / "k8s" / "stack" / "overlays" / "rahti" / "otlp-ingress-collector.yaml"
OVERLAYS = (COMPOSE / "openbao" / "otel-collector.openbao.yaml", RAHTI_INGRESS)


def _merged(*paths: Path) -> dict:
    """The files as the collector reads them one after another: maps merge, lists are replaced."""
    def merge(under: dict, over: dict) -> dict:
        out = dict(under)
        for key, value in over.items():
            out[key] = merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
        return out

    config: dict = {}
    for path in paths:
        config = merge(config, yaml.safe_load(path.read_text()))
    return config


def _configs() -> list[tuple[str, dict]]:
    base = COMPOSE / "otel-collector.yaml"
    return [("base", _merged(base)), *((overlay.name, _merged(base, overlay)) for overlay in OVERLAYS)]

def _text_statements(config: dict) -> dict[str, list[str]]:
    """Every statement on a span's inputs and outputs, by the processor that holds it, whatever its name."""
    found: dict[str, list[str]] = {}
    for name, processor in config["processors"].items():
        for group in (processor or {}).get("trace_statements", []):
            for statement in group["statements"] if group.get("context") == "span" else []:
                if "Inputs" in statement or "Outputs" in statement:
                    found.setdefault(name, []).append(statement)
    return found


@pytest.mark.parametrize("name,config", _configs(), ids=[name for name, _ in _configs()])
def test_only_the_wizard_apis_own_way_in_keeps_text(name, config):
    pipelines = config["service"]["pipelines"]
    # Two processors touch a span's inputs and outputs, and one of them has an exception.
    assert _text_statements(config) == {
        "transform/text-drop": [TEXT],
        "transform/text-wizard-api": [TEXT + WIZARD_API_SPANS],
    }
    # The traces pipeline takes only what an entry pipeline has been through.
    assert pipelines["traces"]["receivers"] == ["forward/traces"]
    entries = {key: p for key, p in pipelines.items() if "forward/traces" in p.get("exporters", [])}
    assert set(entries) == {"traces/in", "traces/in-wizard-api"}
    # The pipeline with the exception has the token-checked receiver alone; every other way in drops.
    assert entries["traces/in-wizard-api"]["receivers"] == ["otlp/wizard-api"]
    assert "transform/text-wizard-api" in entries["traces/in-wizard-api"]["processors"]
    assert "otlp/wizard-api" not in entries["traces/in"]["receivers"]
    assert "transform/text-drop" in entries["traces/in"]["processors"]
    assert not [key for key, p in pipelines.items()
                if key != "traces/in-wizard-api" and "transform/text-wizard-api" in p.get("processors", [])]
    # Nothing takes spans around the two: no other pipeline of traces has a receiver of its own.
    receivers = set(config["receivers"])
    assert not [key for key, p in pipelines.items()
                if key.startswith("traces") and key not in entries and receivers & set(p["receivers"])]


@pytest.mark.parametrize("name,config", _configs(), ids=[name for name, _ in _configs()])
def test_the_wizard_apis_own_way_in_asks_for_its_own_token(name, config):
    receiver = config["receivers"]["otlp/wizard-api"]["protocols"]
    assert list(receiver) == ["http"]
    authenticator = receiver["http"]["auth"]["authenticator"]
    assert config["extensions"][authenticator] == {"scheme": "Bearer", "token": "${env:OTLP_WIZARD_API_TOKEN}"}
    assert authenticator in config["service"]["extensions"]
    # No other receiver is behind that authenticator, and nothing else in the configuration reads the
    # variable its token comes from.
    others = [key for key, r in config["receivers"].items() if key != "otlp/wizard-api"
              and authenticator in json.dumps(r)]
    assert others == []
    rest = {**config, "extensions": {k: v for k, v in config["extensions"].items() if k != authenticator}}
    assert "OTLP_WIZARD_API_TOKEN" not in json.dumps(rest)
    # Every token-checked receiver has a token source of its own.
    tokens = [e["token"] for k, e in config["extensions"].items() if k.startswith("bearertokenauth")]
    assert len(tokens) == len(set(tokens))


def test_the_two_tokens_on_rahti_come_from_two_secrets():
    # The variables are filled from Secrets by the manifests: the wizard API's in the base, the shared
    # way in's in the Rahti overlay. One Secret behind both would make them one token again.
    stack = COMPOSE.parent / "k8s" / "stack"
    manifests = [*yaml.safe_load_all((stack / "base" / "otel-collector.yaml").read_text()),
                 *yaml.safe_load_all((stack / "overlays" / "rahti" / "patch-otlp-ingress.yaml").read_text())]
    sources = {}
    for manifest in manifests:
        if manifest["kind"] != "Deployment":
            continue
        for container in manifest["spec"]["template"]["spec"]["containers"]:
            for variable in container.get("env", []):
                if variable["name"].startswith("OTLP_") and variable["name"].endswith("_TOKEN"):
                    ref = variable["valueFrom"]["secretKeyRef"]
                    sources[variable["name"]] = (ref["name"], ref["key"])
    assert set(sources) == {"OTLP_WIZARD_API_TOKEN", "OTLP_INGRESS_TOKEN"}
    assert sources["OTLP_WIZARD_API_TOKEN"][0] != sources["OTLP_INGRESS_TOKEN"][0]


def test_a_file_merged_over_the_base_keeps_its_receivers_and_extensions():
    # Lists are replaced, so a file that names a pipeline's receivers or the extensions names the base's too.
    base = yaml.safe_load((COMPOSE / "otel-collector.yaml").read_text())["service"]
    for overlay in OVERLAYS:
        service = yaml.safe_load(overlay.read_text())["service"]
        assert set(base["extensions"]) <= set(service.get("extensions", base["extensions"])), overlay.name
        for key, pipeline in service["pipelines"].items():
            if key in base["pipelines"] and "receivers" in pipeline:
                assert set(base["pipelines"][key]["receivers"]) <= set(pipeline["receivers"]), (overlay.name, key)


def _post(path: str, body: dict) -> None:
    req = urllib.request.Request(f"{OTLP}{path}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 200


def _s(key: str, value: str) -> dict:
    return {"key": key, "value": {"stringValue": value}}


def _up() -> bool:
    try:
        with psycopg.connect(READER, connect_timeout=2):
            pass
        urllib.request.urlopen(f"{MLFLOW}/health", timeout=2)
    except Exception:  # noqa: BLE001
        return False
    return True


@pytest.mark.skipif(not _up(), reason="compose stack not running")
def test_an_audit_row_and_a_trace_share_the_pseudonym():
    identity = f"user-{secrets.token_hex(6)}@example.com"
    trace_id = secrets.token_hex(16)
    resource = {"attributes": [_s("service.name", "pseudonym-test")]}
    _post("/v1/logs", {"resourceLogs": [{"resource": resource, "scopeLogs": [{"logRecords": [{
        "traceId": trace_id,
        "attributes": [_s("gaik.event.class", "audit"), _s("event.name", "auth.login"),
                       _s("gaik.audit.outcome", "success"), _s("enduser.id", identity)],
    }]}]}]})
    now = time.time_ns()
    _post("/v1/traces", {"resourceSpans": [{"resource": resource, "scopeSpans": [{"spans": [{
        "traceId": trace_id, "spanId": secrets.token_hex(8), "name": "chat", "kind": 3,
        "startTimeUnixNano": str(now - 1_000_000), "endTimeUnixNano": str(now),
        "attributes": [_s("gaik.event.class", "llm_call"), _s("enduser.id", identity)],
    }]}]}]})

    deadline = time.monotonic() + 30
    audit = span = None
    while time.monotonic() < deadline and not (audit and span):
        with psycopg.connect(READER) as conn:
            row = conn.execute("SELECT actor_pseudo_id FROM collection.audit_events WHERE trace_id = %s",
                               (trace_id,)).fetchone()
        audit = row[0] if row else None
        try:
            trace = json.load(urllib.request.urlopen(f"{MLFLOW}/api/3.0/mlflow/traces/get?trace_id=tr-{trace_id}",
                                                     timeout=5))["trace"]
            attrs = {a["key"]: next(iter(a["value"].values())) for a in trace["spans"][0]["attributes"]}
            span = attrs.get("enduser.pseudo.id")
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
        time.sleep(1)

    assert audit and span, f"audit={audit!r} span={span!r}"
    assert audit == span
    assert identity not in audit


@pytest.mark.skipif(not _up(), reason="compose stack not running")
def test_no_raw_identity_field_is_stored_however_a_record_lists_it():
    # None of the raw values may be stored, in whatever way a record lists its fields.
    trace_id = secrets.token_hex(16)
    service = f"pseudonym-test-{secrets.token_hex(4)}"
    resource = {"attributes": [_s("service.name", service)]}
    raw = ("first@example.com", "second@example.com", "192.0.2.10", "192.0.2.77", "session-one", "session-two")
    twice = [_s("enduser.id", raw[0]), _s("enduser.id", raw[1]),
             _s("client.address", raw[2]), _s("client.address", raw[3]),
             _s("gaik.session.id", raw[4]), _s("gaik.session.id", raw[5])]
    _post("/v1/logs", {"resourceLogs": [{"resource": resource, "scopeLogs": [{"logRecords": [{
        "traceId": trace_id,
        "attributes": [_s("gaik.event.class", "audit"), _s("event.name", "auth.login"),
                       _s("gaik.audit.outcome", "success"), *twice],
    }]}]}]})
    now = time.time_ns()
    _post("/v1/traces", {"resourceSpans": [{"resource": resource, "scopeSpans": [{"spans": [{
        "traceId": trace_id, "spanId": secrets.token_hex(8), "name": "chat", "kind": 3,
        "startTimeUnixNano": str(now - 1_000_000), "endTimeUnixNano": str(now),
        "attributes": [_s("gaik.event.class", "llm_call"), *twice],
    }]}]}]})

    deadline = time.monotonic() + 30
    row = trace = None
    while time.monotonic() < deadline and not (row and trace):
        with psycopg.connect(READER) as conn:
            row = conn.execute("SELECT actor_pseudo_id, client_address::text, attributes::text"
                               " FROM collection.audit_events WHERE trace_id = %s", (trace_id,)).fetchone()
        try:
            trace = json.load(urllib.request.urlopen(f"{MLFLOW}/api/3.0/mlflow/traces/get?trace_id=tr-{trace_id}",
                                                     timeout=5))["trace"]
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
        time.sleep(1)

    assert row and trace, f"row={row!r} trace={bool(trace)}"
    stored = json.dumps(trace) + " ".join(str(value) for value in row)
    assert [value for value in raw if value in stored] == []
    # What is kept is the pseudonym and the masked address, once.
    attributes = [a["key"] for a in trace["spans"][0]["attributes"]]
    for key in ("enduser.pseudo.id", "client.address", "gaik.session.id"):
        assert attributes.count(key) == 1, key
    assert "enduser.id" not in attributes
    assert "192.0.2.0" in stored and len(row[0]) == 64


def _routes_module():
    """deploy/compose/mlflow/setup_experiments.py, without the mlflow package it imports."""
    import importlib.util
    import sys
    import types

    sys.modules.setdefault("mlflow", types.SimpleNamespace(MlflowClient=object))
    spec = importlib.util.spec_from_file_location("setup_experiments", COMPOSE / "mlflow" / "setup_experiments.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_mlflow_routes_keep_the_base_traces_processors():
    # The routes fragment is merged over the base config and the collector replaces lists:
    # naming receivers or processors there would drop transform/session (or a later rule).
    traces = _routes_module().routes({"wizard-v2-api": "1"})["service"]["pipelines"]["traces"]
    assert traces == {"exporters": ["spanmetrics", "routing/mlflow"]}


def _wizard_filter() -> tuple[dict, list[str]]:
    """The routes fragment for two applications, and the wizard API's filter conditions in it."""
    fragment = _routes_module().routes({"wizard-v2-api": "1", "gaik-poc": "2"})
    [(name, mlflow_filter)] = fragment["processors"].items()
    assert name == "filter/mlflow-wizard-v2-api" and mlflow_filter["error_mode"] == "ignore"
    return fragment, mlflow_filter["traces"]["span"]


UNLESS_FAILED = " and status.code != STATUS_CODE_ERROR"


def test_the_wizard_apis_filter_is_on_its_own_pipeline_to_mlflow_only():
    fragment, _ = _wizard_filter()
    pipelines = fragment["service"]["pipelines"]
    assert pipelines["traces/mlflow-wizard-v2-api"] == {
        "receivers": ["routing/mlflow"],
        "processors": ["filter/mlflow-wizard-v2-api"],
        "exporters": ["otlphttp/mlflow-wizard-v2-api"],
    }
    # Other applications and the Default experiment get every span.
    assert "processors" not in pipelines["traces/mlflow-gaik-poc"]
    assert "processors" not in pipelines["traces/mlflow-default"]
    assert "processors" not in _routes_module().routes({"gaik-poc": "2"})


def test_health_probe_spans_are_left_out_of_mlflow_also_when_the_probe_fails():
    # The GET /health server span, and FastAPI's child spans under it by the endpoint function.
    _, conditions = _wizard_filter()
    assert 'attributes["http.route"] == "/health"' in conditions
    assert 'attributes["code.function.name"] == "wizard_api.main.health"' in conditions


PAGE_REQUESTS = (
    ("GET /sessions", "sessions.list_sessions"),
    ("GET /sessions/{session_id}", "sessions.get_session"),
    ("POST /sessions", "sessions.create_session"),
    ("POST /owners/claim", "owners.claim_legacy_sessions"),
)


def test_page_requests_without_a_session_are_left_out_of_mlflow():
    _, conditions = _wizard_filter()
    for span_name, function in PAGE_REQUESTS:
        assert f'name == "{span_name}"{UNLESS_FAILED}' in conditions
        assert f'attributes["code.function.name"] == "wizard_api.routers.{function}"' in conditions
    # A PATCH of the session is a step of it and is not named, and no condition goes by the route
    # that the PATCH shares with opening a session.
    assert not [c for c in conditions if "PATCH" in c or "update_session" in c]
    assert not [c for c in conditions if '"/sessions' in c]


# What the web app reads in the background while a session is open. Each passes the ownership check,
# so it carries the session and would be a row inside it.
BACKGROUND_READS = (
    ("GET /sessions/{session_id}/poc", "sessions.download_poc"),
    ("GET /sessions/{session_id}/poc/files", "sessions.list_poc_files"),
    ("GET /sessions/{session_id}/poc/file", "sessions.read_poc_file"),
    ("GET /sessions/{session_id}/poc/input", "sessions.list_poc_inputs"),
    ("GET /sessions/{session_id}/chat/stream", "sessions.chat_stream"),
)


def test_a_sessions_background_reads_are_left_out_of_mlflow_and_what_the_user_does_is_not():
    _, conditions = _wizard_filter()
    for span_name, function in BACKGROUND_READS:
        assert f'name == "{span_name}"{UNLESS_FAILED}' in conditions
        assert f'attributes["code.function.name"] == "wizard_api.routers.{function}"' in conditions
    # Only reads are named: the chat turn, an upload, a check, a run and a saved file are stored.
    named = [c for c in conditions if c.startswith("name == ")]
    assert not [c for c in named if not c.startswith(('name == "GET ', 'name == "POST /sessions"', 'name == "POST /owners/claim"'))]
    # Of the chat routes only the rejoined stream is named, not the turn.
    assert [c for c in conditions if "chat" in c] == [
        f'name == "GET /sessions/{{session_id}}/chat/stream"{UNLESS_FAILED}',
        'attributes["code.function.name"] == "wizard_api.routers.sessions.chat_stream"',
    ]


def test_only_the_server_span_of_a_failed_request_is_kept():
    # Kept: the server span with an error status (a 5xx). Its child spans go whatever their status,
    # so a refused request, where only a child span is marked as an error, leaves nothing root-less.
    _, conditions = _wizard_filter()
    kept_when_failed = [c for c in conditions if "status.code" in c]
    assert kept_when_failed == [
        f'name == "{span_name}"{UNLESS_FAILED}' for span_name, _ in PAGE_REQUESTS + BACKGROUND_READS
    ]


def test_no_config_filters_spans_before_the_span_metrics():
    # The span metrics branch off the traces pipeline. Its processors are the base config's, and no
    # file merged over it (the collector replaces lists) names others, so Prometheus counts every span.
    base = yaml.safe_load((COMPOSE / "otel-collector.yaml").read_text())
    processors = base["service"]["pipelines"]["traces"]["processors"]
    assert processors and not [name for name in processors if name.startswith("filter")]
    rahti_ingress = COMPOSE.parent / "k8s" / "stack" / "overlays" / "rahti" / "otlp-ingress-collector.yaml"
    for overlay in (COMPOSE / "openbao" / "otel-collector.openbao.yaml", rahti_ingress):
        traces = yaml.safe_load(overlay.read_text())["service"]["pipelines"].get("traces", {})
        assert "processors" not in traces and "exporters" not in traces, overlay.name
    assert "processors" not in _wizard_filter()[0]["service"]["pipelines"]["traces"]


def test_a_filtered_application_that_is_not_listed_is_named():
    # Without a pipeline of its own the application has no filter: setup_experiments.py warns about it.
    module = _routes_module()
    assert module.unfiltered(["wizard-v2-api", "gaik-poc"]) == []
    assert module.unfiltered(["gaik-poc"]) == ["wizard-v2-api"]
    assert module.unfiltered([]) == ["wizard-v2-api"]
