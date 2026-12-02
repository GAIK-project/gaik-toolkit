"""A session whose user did not allow storing leaves no span outside the pod (WP5 M2)."""

import asyncio
import uuid

import pytest
from helpers import requires_postgres
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from wizard_api import telemetry

_EXPORTER = InMemorySpanExporter()


@pytest.fixture
def exported():
    """What left through the recording guard during the test, as the collector would get it."""
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    if not getattr(provider, "_recording_test_exporter", False):
        provider.add_span_processor(telemetry.recording.guard(SimpleSpanProcessor(_EXPORTER)))
        provider._recording_test_exporter = True
    _EXPORTER.clear()
    yield _EXPORTER.get_finished_spans
    _EXPORTER.clear()


def _names(spans) -> list[str]:
    return sorted(s.name for s in spans)


def _mentions(spans, text: str) -> list[str]:
    """The exported spans that hold ``text`` anywhere: name, attribute or event."""
    found = []
    for span in spans:
        values = [span.name, *map(str, (span.attributes or {}).values())]
        for event in span.events:
            values += [event.name, *map(str, (event.attributes or {}).values())]
        if any(text in value for value in values):
            found.append(span.name)
    return found


def test_a_trace_is_exported_when_its_request_span_ends(exported):
    with telemetry.tracer.start_as_current_span("request"):
        with telemetry.tracer.start_as_current_span("child"):
            pass
        assert exported() == ()  # held until the request's span has ended
    assert _names(exported()) == ["child", "request"]


def test_a_withheld_trace_exports_nothing_not_even_what_ended_before(exported):
    with telemetry.tracer.start_as_current_span("request") as request:
        with telemetry.tracer.start_as_current_span("before"):
            pass
        telemetry.recording.withhold(request)
        with telemetry.tracer.start_as_current_span("after"):
            pass
    assert exported() == ()


def test_a_span_that_ends_after_its_request_follows_the_requests_trace(exported):
    # A wizard.turn runs in its own task and ends long after the request.
    with telemetry.tracer.start_as_current_span("kept"):
        kept_turn = telemetry.tracer.start_span("wizard.turn")
    with telemetry.tracer.start_as_current_span("dropped") as request:
        telemetry.recording.withhold(request)
        dropped_turn = telemetry.tracer.start_span("wizard.turn")
    for turn in (kept_turn, dropped_turn):
        chat = telemetry.tracer.start_span("chat m", context=trace.set_span_in_context(turn))
        chat.end()
        turn.end()
    spans = exported()
    assert _names(spans) == ["chat m", "kept", "wizard.turn"]
    assert {s.context.trace_id for s in spans} == {kept_turn.get_span_context().trace_id}


def test_a_span_naming_a_session_not_known_as_stored_withholds_its_trace(exported):
    # Spans made outside a request (a gate reopened by the agent) name their
    # session themselves; nothing else says whether it is stored.
    unknown, stored = str(uuid.uuid4()), str(uuid.uuid4())
    telemetry.recording.allow(stored)
    for session in (unknown, stored):
        with telemetry.tracer.start_as_current_span("wizard.gate") as span:
            span.set_attribute("gaik.session.id", session)
            with telemetry.tracer.start_as_current_span("inner"):
                pass
    spans = exported()
    assert _names(spans) == ["inner", "wizard.gate"]
    assert _mentions(spans, unknown) == []


def test_a_request_path_with_a_session_not_known_as_stored_is_withheld(exported):
    # FastAPI puts the raw path, with the session's id, on the request's span.
    unknown = str(uuid.uuid4())
    with telemetry.tracer.start_as_current_span("GET /sessions/{session_id}") as span:
        span.set_attribute("url.path", f"/sessions/{unknown}/poc")
    assert exported() == ()


def test_a_session_that_is_no_longer_stored_is_withheld_again(exported):
    session = str(uuid.uuid4())
    telemetry.recording.allow(session)
    telemetry.recording.forget(session)
    with telemetry.tracer.start_as_current_span("wizard.gate") as span:
        span.set_attribute("gaik.session.id", session)
    assert exported() == ()


def test_a_withheld_trace_is_forgotten_only_after_its_keep_time():
    now = [1000.0]
    recording = telemetry.Recording(keep_seconds=60, clock=lambda: now[0])
    with telemetry.tracer.start_as_current_span("first") as first:
        recording.withhold(first)
    now[0] += 59
    with telemetry.tracer.start_as_current_span("second") as second:
        recording.withhold(second)
    assert recording._withheld.keys() == {
        first.get_span_context().trace_id,
        second.get_span_context().trace_id,
    }
    now[0] += 2  # first is 61 s old, second 2 s
    with telemetry.tracer.start_as_current_span("third") as third:
        recording.withhold(third)
    assert first.get_span_context().trace_id not in recording._withheld
    assert second.get_span_context().trace_id in recording._withheld


def _create(client, answer: str | None, user: str = "rec-user") -> str:
    body = {"user_id": user, "title": "T"}
    if answer is not None:
        body["aiops_recording"] = answer
    created = client.post("/sessions", json=body, headers={"X-Wizard-User-Id": user})
    assert created.status_code == 201
    return created.json()["id"]


@requires_postgres
def test_a_stored_sessions_requests_are_exported_and_named(client, exported):
    sid = _create(client, "stored")
    headers = {"X-Wizard-User-Id": "rec-user"}
    assert client.get(f"/sessions/{sid}", headers=headers).status_code == 200

    (root,) = [s for s in exported() if s.name == "GET /sessions/{session_id}"]
    assert root.attributes["gaik.session.id"] == sid
    assert root.attributes["gaik.config.blueprint_version"] == 1
    # The id is on the span once, where the collector pseudonymises it: the
    # path keeps its shape without it.
    assert root.attributes["url.path"] == "/sessions/{session_id}"
    for span in exported():
        where = [key for key, value in (span.attributes or {}).items() if sid in str(value)]
        assert where in ([], ["gaik.session.id"])


@requires_postgres
@pytest.mark.parametrize("answer", ["not_stored", None])
def test_a_session_that_is_not_stored_works_and_exports_no_span_of_itself(client, exported, answer):
    sid = _create(client, answer)
    headers = {"X-Wizard-User-Id": "rec-user"}

    assert client.get(f"/sessions/{sid}", headers=headers).status_code == 200
    patched = client.patch(f"/sessions/{sid}", json={"metadata": {"note": "n"}}, headers=headers)
    assert patched.status_code == 200
    saved = client.post(f"/sessions/{sid}/versions", json={"note": "saved"}, headers=headers)
    assert saved.status_code in (200, 201)
    assert client.get(f"/sessions/{sid}", headers=headers).json()["active_version"] == 2

    spans = exported()
    assert _mentions(spans, sid) == []
    # Creating a session and listing them name no session: exported as before.
    assert "POST /sessions" in _names(spans)
    assert not [s for s in spans if "{session_id}" in s.name]


@requires_postgres
def test_a_refused_request_for_a_session_that_is_not_stored_exports_nothing(client, exported):
    sid = _create(client, "not_stored")
    _EXPORTER.clear()

    other = client.get(f"/sessions/{sid}", headers={"X-Wizard-User-Id": "someone-else"})
    assert other.status_code == 404
    client.get(f"/sessions/{sid}")  # no user header: the sandbox Job's caller

    assert exported() == ()


@requires_postgres
def test_a_not_stored_sessions_turn_and_gate_spans_stay_in_the_pod(client, exported):
    stored, not_stored = _create(client, "stored"), _create(client, "not_stored")
    headers = {"X-Wizard-User-Id": "rec-user"}
    for sid in (stored, not_stored):
        client.get(f"/sessions/{sid}", headers=headers)
    _EXPORTER.clear()

    async def frames():
        yield "data: {}\n\n"

    async def turn(sid: str) -> None:
        async for _ in telemetry.traced_turn(
            frames(), {"gaik.session.id": sid}, lambda: [], "m", lambda frame: False
        ):
            pass

    for sid in (stored, not_stored):
        asyncio.run(turn(sid))
        with telemetry.tracer.start_as_current_span("wizard.sandbox.result") as span:
            span.set_attribute("gaik.session.id", sid)

    spans = exported()
    assert _names(spans) == ["wizard.sandbox.result", "wizard.turn"]
    assert _mentions(spans, not_stored) == []


def _query(cost: float):
    """What the agent SDK reports of one query, as far as a chat span reads it."""
    from types import SimpleNamespace

    return SimpleNamespace(
        total_cost_usd=cost,
        duration_ms=10,
        num_turns=1,
        is_error=False,
        usage={"input_tokens": 10, "output_tokens": 20},
    )


@requires_postgres
@pytest.mark.parametrize("answer", ["stored", "not_stored"])
def test_a_chat_turn_answers_and_counts_its_cost_whether_or_not_it_is_stored(
    client, db_session, monkeypatch, exported, answer
):
    from wizard_api.services import agent_service, session_service, usage_caps

    async def fake_get_or_create_session(session_id, output_dir, locale=None, **kwargs):
        return {"lock": asyncio.Lock(), "turn_results": []}

    async def fake_stream_turn_for(agent, message, parts):
        agent["turn_results"].append(("turn", _query(0.25)))
        parts.append("The reply.")
        yield agent_service.sse({"delta": "The reply."})
        yield agent_service.sse({"done": True})

    monkeypatch.setattr(agent_service, "get_or_create_session", fake_get_or_create_session)
    monkeypatch.setattr(agent_service, "stream_turn_for", fake_stream_turn_for)
    sid = _create(client, answer)
    headers = {"X-Wizard-User-Id": "rec-user"}

    reply = client.post(f"/sessions/{sid}/chat", json={"message": "Hello"}, headers=headers)

    # The session works the same either way: the reply, its place in the
    # conversation and the cost the usage caps count (in the database).
    assert "The reply." in reply.text
    detail = client.get(f"/sessions/{sid}", headers=headers).json()
    assert [m["content"] for m in detail["messages"]] == ["Hello", "The reply."]
    db_session.expire_all()
    session = session_service.get_session(db_session, uuid.UUID(sid))
    assert usage_caps.session_spent(session) == pytest.approx(0.25)

    spans = exported()
    turns = [s for s in spans if s.name == "wizard.turn" or s.name.startswith("chat ")]
    if answer == "stored":
        assert len(turns) == 2
        assert sid in {s.attributes.get("gaik.session.id") for s in spans}
    else:
        assert turns == []
        assert _mentions(spans, sid) == []


@requires_postgres
@pytest.mark.parametrize("answer", ["stored", "not_stored"])
def test_with_text_switched_on_the_answer_decides_whether_a_turns_text_leaves(
    client, monkeypatch, exported, answer
):
    # The web app's way: the session starts unasked, its chat asks under the notice
    # that names the text, and the user presses one of the two answers.
    from wizard_api.services import agent_service

    async def fake_get_or_create_session(session_id, output_dir, locale=None, **kwargs):
        return {"lock": asyncio.Lock(), "turn_results": []}

    async def fake_stream_turn_for(agent, message, parts):
        agent["turn_results"].append(("turn", _query(0.25)))
        parts.append("The reply about invoices.")
        yield agent_service.sse({"delta": "The reply about invoices."})
        yield agent_service.sse({"done": True})

    monkeypatch.setattr(agent_service, "get_or_create_session", fake_get_or_create_session)
    monkeypatch.setattr(agent_service, "stream_turn_for", fake_stream_turn_for)
    monkeypatch.setenv("WIZARD_AIOPS_RECORD_TEXT", "1")
    sid = _create(client, None)
    headers = {"X-Wizard-User-Id": "rec-user"}
    given = client.post(
        f"/sessions/{sid}/recording",
        json={"aiops_recording": answer, "notice_version": 2},
        headers=headers,
    )
    assert given.status_code == 200

    reply = client.post(
        f"/sessions/{sid}/chat", json={"message": "Our secret question"}, headers=headers
    )

    # The user gets the reply either way.
    assert "The reply about invoices." in reply.text
    spans = exported()
    if answer == "stored":
        (turn,) = [s for s in spans if s.name == "wizard.turn"]
        assert "Our secret question" in turn.attributes["mlflow.spanInputs"]
        assert "The reply about invoices." in turn.attributes["mlflow.spanOutputs"]
        # Nowhere but the turn and the chat request.
        assert sorted(set(_mentions(spans, "Our secret question"))) == [
            "POST /sessions/{session_id}/chat",
            "wizard.turn",
        ]
    else:
        # Nothing of the session leaves: no span, no id, no text.
        assert _mentions(spans, sid) == []
        assert _mentions(spans, "Our secret question") == []
        assert _mentions(spans, "The reply about invoices.") == []
        assert [s.name for s in spans if s.name == "wizard.turn"] == []


@requires_postgres
@pytest.mark.parametrize("answer", ["stored", "not_stored"])
def test_a_gate_is_approved_whether_or_not_the_session_is_stored(client, exported, answer):
    from helpers import write_gate_artifacts

    sid = _create(client, answer)
    headers = {"X-Wizard-User-Id": "rec-user"}
    write_gate_artifacts(client.get(f"/sessions/{sid}", headers=headers).json()["output_dir"])

    approved = client.patch(
        f"/sessions/{sid}", json={"gate_statuses": {"gate_1": "approved"}}, headers=headers
    )

    assert approved.status_code == 200
    assert approved.json()["gate_statuses"]["gate_1"] == "approved"
    gates = [s for s in exported() if s.name == "wizard.gate"]
    assert len(gates) == (1 if answer == "stored" else 0)
    if answer != "stored":
        assert _mentions(exported(), sid) == []


def test_a_chat_span_stays_in_the_pod_when_its_trace_is_no_longer_remembered(exported):
    # Under load the withheld traces are forgotten oldest first, and a turn can
    # run long after its request: its chat spans must not depend on that memory.
    session = str(uuid.uuid4())
    with telemetry.tracer.start_as_current_span("request") as request:
        telemetry.recording.withhold(request)
        turn = telemetry.tracer.start_span("wizard.turn")
        turn.set_attribute("gaik.session.id", session)
    telemetry.recording._withheld.clear()  # as if 50 000 other requests came since

    telemetry.record_turn_usage(turn, _query(0.1), "m", cost=0.1)
    turn.end()

    assert exported() == ()


def test_remembering_a_withheld_trace_looks_only_at_the_oldest_ones():
    # Every span of a withheld trace comes through here, under one lock: it
    # must not walk all the traces it remembers.
    class Counting(dict):
        looked = 0

        def __iter__(self):
            Counting.looked += 1
            return super().__iter__()

        def items(self):
            raise AssertionError("walked every remembered trace")

    recording = telemetry.Recording(keep_seconds=3600)
    recording._withheld = Counting({trace_id: 0.0 for trace_id in range(1, 5001)})
    for trace_id in recording._withheld:
        recording._withheld[trace_id] = telemetry.time.monotonic()
    Counting.looked = 0

    recording._withhold(9999)

    assert len(recording._withheld) == 5001
    assert Counting.looked == 1


@requires_postgres
@pytest.mark.parametrize("answer", ["stored", "not_stored"])
def test_a_session_that_was_not_asked_takes_its_answer_once(client, answer):
    sid = _create(client, None)
    headers = {"X-Wizard-User-Id": "rec-user"}
    other = "not_stored" if answer == "stored" else "stored"

    given = client.post(
        f"/sessions/{sid}/recording", json={"aiops_recording": answer}, headers=headers
    )
    assert given.status_code == 200
    assert given.json()["aiops_recording"] == answer
    # The same answer again is fine (a click sent twice); another one is refused.
    again = client.post(
        f"/sessions/{sid}/recording", json={"aiops_recording": answer}, headers=headers
    )
    assert again.status_code == 200
    changed = client.post(
        f"/sessions/{sid}/recording", json={"aiops_recording": other}, headers=headers
    )
    assert changed.status_code == 409
    assert changed.json()["detail"]["error"] == "recording_answered"
    # The refusal says which answer stands, and which notice it was given to.
    assert changed.json()["detail"]["aiops_recording"] == answer
    assert changed.json()["detail"]["aiops_notice_version"] == 1
    assert client.get(f"/sessions/{sid}", headers=headers).json()["aiops_recording"] == answer


@requires_postgres
def test_only_the_owner_answers_and_only_with_one_of_the_two_answers(client):
    sid = _create(client, None)
    stranger = client.post(
        f"/sessions/{sid}/recording",
        json={"aiops_recording": "stored"},
        headers={"X-Wizard-User-Id": "someone-else"},
    )
    assert stranger.status_code == 404
    invalid = client.post(
        f"/sessions/{sid}/recording",
        json={"aiops_recording": "not_asked"},
        headers={"X-Wizard-User-Id": "rec-user"},
    )
    assert invalid.status_code == 422


@requires_postgres
def test_spans_leave_only_after_the_answer_stored(client, exported):
    sid = _create(client, None)
    headers = {"X-Wizard-User-Id": "rec-user"}
    client.get(f"/sessions/{sid}", headers=headers)
    client.post(f"/sessions/{sid}/recording", json={"aiops_recording": "stored"}, headers=headers)
    # Nothing of the session so far, the request that answered included.
    assert _mentions(exported(), sid) == []

    client.get(f"/sessions/{sid}", headers=headers)

    (root,) = [s for s in exported() if s.name == "GET /sessions/{session_id}"]
    assert root.attributes["gaik.session.id"] == sid


@requires_postgres
def test_after_the_answer_not_stored_nothing_leaves(client, exported):
    sid = _create(client, None)
    headers = {"X-Wizard-User-Id": "rec-user"}
    client.post(
        f"/sessions/{sid}/recording", json={"aiops_recording": "not_stored"}, headers=headers
    )
    client.get(f"/sessions/{sid}", headers=headers)
    assert _mentions(exported(), sid) == []


@requires_postgres
def test_an_answer_that_lost_the_race_is_not_taken(client, db_session):
    # Two answers at the same moment both read the session as not asked. The
    # second one's write must find the row answered and leave it as it is.
    from sqlalchemy import update
    from wizard_api.models import WizardSession
    from wizard_api.services import session_service

    sid = uuid.UUID(_create(client, None))
    session = session_service.get_session(db_session, sid)
    assert session.aiops_recording == "not_asked"
    # The other request's answer lands while this one still holds the old row.
    db_session.execute(
        update(WizardSession).where(WizardSession.id == sid).values(aiops_recording="not_stored")
    )
    db_session.commit()

    in_force = session_service.answer_recording(db_session, session, "stored")

    assert in_force == "not_stored"
    db_session.expire_all()
    assert session_service.get_session(db_session, sid).aiops_recording == "not_stored"


@requires_postgres
def test_the_session_export_says_what_was_answered(client, db_session):
    from wizard_api.services import session_export, session_service

    # Answered under the second notice: the column's default (1) would not pass.
    sid = _create(client, None)
    given = client.post(
        f"/sessions/{sid}/recording",
        json={"aiops_recording": "not_stored", "notice_version": 2},
        headers={"X-Wizard-User-Id": "rec-user"},
    )
    assert given.status_code == 200
    db_session.expire_all()
    record = session_export.session_record(session_service.get_session(db_session, uuid.UUID(sid)))
    assert record["aiops_recording"] == "not_stored"
    assert record["aiops_notice_version"] == 2


@requires_postgres
def test_the_answer_keeps_the_version_of_the_notice_it_was_given_to(client):
    sid = _create(client, None)
    headers = {"X-Wizard-User-Id": "rec-user"}
    assert client.get(f"/sessions/{sid}", headers=headers).json()["aiops_notice_version"] == 1

    given = client.post(
        f"/sessions/{sid}/recording",
        json={"aiops_recording": "stored", "notice_version": 2},
        headers=headers,
    )

    assert given.status_code == 200
    assert given.json()["aiops_notice_version"] == 2
    assert client.get(f"/sessions/{sid}", headers=headers).json()["aiops_notice_version"] == 2


@requires_postgres
def test_a_refused_answer_is_told_the_notice_the_standing_one_was_given_to(client):
    # So the page can say whether the session's text is stored.
    sid = _create(client, None)
    headers = {"X-Wizard-User-Id": "rec-user"}
    client.post(
        f"/sessions/{sid}/recording",
        json={"aiops_recording": "stored", "notice_version": 2},
        headers=headers,
    )

    refused = client.post(
        f"/sessions/{sid}/recording",
        json={"aiops_recording": "not_stored", "notice_version": 2},
        headers=headers,
    )

    assert refused.status_code == 409
    assert refused.json()["detail"]["aiops_recording"] == "stored"
    assert refused.json()["detail"]["aiops_notice_version"] == 2


@requires_postgres
def test_an_answer_that_names_no_notice_was_given_to_the_first_one(client):
    # A page rendered before the notice changed sends no version: its user read
    # that message text is not stored.
    sid = _create(client, None)
    headers = {"X-Wizard-User-Id": "rec-user"}

    given = client.post(
        f"/sessions/{sid}/recording", json={"aiops_recording": "stored"}, headers=headers
    )

    assert given.json()["aiops_notice_version"] == 1


@requires_postgres
def test_the_same_answer_to_a_later_notice_does_not_change_what_was_agreed(client):
    sid = _create(client, None)
    headers = {"X-Wizard-User-Id": "rec-user"}
    client.post(f"/sessions/{sid}/recording", json={"aiops_recording": "stored"}, headers=headers)

    again = client.post(
        f"/sessions/{sid}/recording",
        json={"aiops_recording": "stored", "notice_version": 2},
        headers=headers,
    )

    # The same answer is accepted as before, and the first notice still stands.
    assert again.status_code == 200
    assert again.json()["aiops_notice_version"] == 1


@requires_postgres
@pytest.mark.parametrize("version", [0, 3, 7])
def test_a_notice_version_nobody_was_shown_is_refused(client, version):
    # Below the first, or later than the newest notice there is.
    headers = {"X-Wizard-User-Id": "rec-user"}
    sid = _create(client, None)

    refused = client.post(
        f"/sessions/{sid}/recording",
        json={"aiops_recording": "stored", "notice_version": version},
        headers=headers,
    )
    created = client.post(
        "/sessions",
        json={
            "user_id": "rec-user",
            "title": "T",
            "aiops_recording": "stored",
            "aiops_notice_version": version,
        },
        headers=headers,
    )

    assert refused.status_code == 422
    assert created.status_code == 422
    # The refused answer was not taken: the session is still to be asked.
    assert client.get(f"/sessions/{sid}", headers=headers).json()["aiops_recording"] == "not_asked"


@requires_postgres
def test_a_session_created_with_its_answer_keeps_the_notice_version_given(client):
    headers = {"X-Wizard-User-Id": "rec-user"}
    body = {"user_id": "rec-user", "title": "T", "aiops_notice_version": 2}

    answered = client.post("/sessions", json={**body, "aiops_recording": "stored"}, headers=headers)
    # Without an answer the chat still asks, and that answer names its own notice.
    not_asked = client.post("/sessions", json=body, headers=headers)

    assert answered.json()["aiops_notice_version"] == 2
    assert not_asked.json()["aiops_notice_version"] == 1


@requires_postgres
def test_an_answer_to_a_later_notice_is_taken_only_from_a_request_that_names_its_user(client):
    # The service token alone: nobody checked the caller against the session's
    # owner, so it cannot say the owner agreed to more than the first notice.
    sid = _create(client, None)

    answered = client.post(
        f"/sessions/{sid}/recording", json={"aiops_recording": "stored", "notice_version": 2}
    )
    created = client.post(
        "/sessions",
        json={
            "user_id": "rec-user",
            "title": "T",
            "aiops_recording": "stored",
            "aiops_notice_version": 2,
        },
    )

    for refused in (answered, created):
        assert refused.status_code == 400
        assert refused.json()["detail"]["error"] == "notice_needs_user"
    # The session is still to be asked, and its owner's own answer is taken.
    headers = {"X-Wizard-User-Id": "rec-user"}
    assert client.get(f"/sessions/{sid}", headers=headers).json()["aiops_recording"] == "not_asked"
    own = client.post(
        f"/sessions/{sid}/recording",
        json={"aiops_recording": "stored", "notice_version": 2},
        headers=headers,
    )
    assert own.status_code == 200
    assert own.json()["aiops_notice_version"] == 2


@requires_postgres
@pytest.mark.parametrize("answer", ["stored", "not_stored"])
def test_an_answer_to_the_first_notice_is_still_taken_without_a_named_user(client, answer):
    # A test driver or an older caller with the service token alone: as before.
    sid = _create(client, None)

    answered = client.post(f"/sessions/{sid}/recording", json={"aiops_recording": answer})
    created = client.post(
        "/sessions", json={"user_id": "rec-user", "title": "T", "aiops_recording": answer}
    )

    assert answered.status_code == 200
    assert answered.json()["aiops_notice_version"] == 1
    assert created.status_code == 201
    assert created.json()["aiops_notice_version"] == 1


def test_text_may_be_stored_only_for_a_stored_answer_to_a_notice_that_named_it():
    from wizard_api.session_state import text_may_be_stored

    assert text_may_be_stored("stored", 2)
    assert not text_may_be_stored("stored", 1)
    # A later number is not by itself a yes to text: what a notice says is listed.
    assert not text_may_be_stored("stored", 3)
    assert not text_may_be_stored("stored", 0)
    assert not text_may_be_stored("not_stored", 2)
    assert not text_may_be_stored("not_asked", 2)


def test_fastapi_adds_no_exporters_of_its_own_from_the_environment():
    # FASTAPI_OTEL_AUTO_CONFIGURE would install exporters the recording guard is not in front of.
    from wizard_api.main import app

    assert app._telemetry["auto_configure"] is False


@requires_postgres
@pytest.mark.parametrize("form", ["hex", "upper", "braced", "urn"])
def test_a_session_named_in_another_form_of_its_id_is_still_kept_in_the_pod(client, exported, form):
    # The API takes more forms of an id than the hyphenated lower-case one.
    sid = _create(client, "not_stored")
    written = {
        "hex": uuid.UUID(sid).hex,
        "upper": sid.upper(),
        "braced": "{" + sid + "}",
        "urn": uuid.UUID(sid).urn,
    }[form]
    _EXPORTER.clear()

    for headers in ({"X-Wizard-User-Id": "rec-user"}, {"X-Wizard-User-Id": "someone-else"}, {}):
        client.get(f"/sessions/{written}", headers=headers)

    assert exported() == ()


@requires_postgres
def test_a_stored_sessions_refused_request_leaves_without_the_id_in_its_path(client, exported):
    sid = _create(client, "stored")
    client.get(f"/sessions/{sid}", headers={"X-Wizard-User-Id": "rec-user"})
    _EXPORTER.clear()

    assert client.get(f"/sessions/{sid}", headers={"X-Wizard-User-Id": "x"}).status_code == 404
    client.get(f"/sessions/{uuid.UUID(sid).hex}")  # no user header, another form of the id

    spans = exported()
    assert [s for s in spans if s.name == "GET /sessions/{session_id}"]
    assert _mentions(spans, sid) == []
    assert _mentions(spans, uuid.UUID(sid).hex) == []


def test_a_path_names_its_session_in_any_form_the_api_takes():
    sid = "0f8fad5b-d9cb-469f-a165-70867728950e"
    for written in (sid, sid.upper(), uuid.UUID(sid).hex, "{" + sid + "}"):
        assert telemetry.session_in_path(f"/sessions/{written}/poc/file") == (
            sid,
            "/sessions/{session_id}/poc/file",
        )
    assert telemetry.session_in_path("/sessions") is None
    assert telemetry.session_in_path("/sessions/not-an-id/poc") is None
    assert telemetry.session_in_path("/health") is None


def test_a_gate_reopened_outside_a_request_stays_in_the_pod_unless_the_session_is_stored(exported):
    # The panel's "Change", the agent's tool and a chat turn reopen gates with
    # no request span of their own: the span names its session, and that decides.
    unknown, stored = str(uuid.uuid4()), str(uuid.uuid4())
    telemetry.recording.allow(stored)

    for session in (unknown, stored):
        telemetry.record_gates_reopened(session, {"gate_1": ("approved", "pending")}, "agent", 2)

    (gate,) = exported()
    assert gate.name == "wizard.gate"
    assert gate.attributes["gaik.session.id"] == stored
    assert _mentions(exported(), unknown) == []


def test_a_stored_sessions_request_spans_carry_no_file_name_or_query_value(exported):
    """``url.path`` is the route's template and ``url.query`` keeps names only."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI(telemetry={"auto_configure": False})

    @app.delete("/sessions/{session_id}/poc/input/{filename}")
    def remove_input(session_id: str, filename: str) -> dict:
        return {}

    @app.get("/sessions/{session_id}/poc/file")
    def read_file(session_id: str, path: str) -> dict:
        return {}

    @app.get("/sessions")
    def list_sessions(user_id: str) -> list:
        return []

    app.add_middleware(telemetry.SessionPathMiddleware)
    sid = str(uuid.uuid4())
    owner = "o_" + "a" * 32
    telemetry.recording.allow(sid)
    try:
        with TestClient(app) as client:
            client.delete(f"/sessions/{sid}/poc/input/Firstname_Lastname_payslip.pdf")
            client.get(f"/sessions/{sid}/poc/file", params={"path": "sample_input/Lastname_cv.pdf"})
            client.get("/sessions", params={"user_id": owner})
            client.get(f"/sessions/{sid}/no/such/Firstname_route")
    finally:
        telemetry.recording.forget(sid)

    spans = {s.name: s.attributes for s in exported() if "url.path" in (s.attributes or {})}
    assert spans["DELETE /sessions/{session_id}/poc/input/{filename}"]["url.path"] == (
        "/sessions/{session_id}/poc/input/{filename}"
    )
    read = spans["GET /sessions/{session_id}/poc/file"]
    assert read["url.path"] == "/sessions/{session_id}/poc/file"
    assert read["url.query"] == "path="
    assert spans["GET /sessions"]["url.query"] == "user_id="
    for text in ("Lastname", sid, owner):
        assert [n for n in _mentions(exported(), text) if "no/such" not in n] == []
    # A path that matched no route keeps its shape, without the session id.
    (unmatched,) = [a for a in spans.values() if "/no/such/" in a["url.path"]]
    assert unmatched["url.path"] == "/sessions/{session_id}/no/such/Firstname_route"


def test_query_names_only_drops_every_value():
    assert telemetry.query_names_only(b"path=a%2Fb.pdf&user_id=o_1&flag") == "path=&user_id=&flag="
    assert telemetry.query_names_only("") == ""
