"""The agent's review_bpmn tool: a fresh snapshot of the diagram the server draws from the
current blueprint, with its mapping and source blueprint under one digest, for the
agent's own session only, never changing the blueprint, and within the host's limit of
one review and one verification per cycle."""

from __future__ import annotations

import asyncio
import json
import os
import uuid

import pytest
from helpers import requires_postgres
from wizard_api.routers import sessions as sessions_router
from wizard_api.schemas.session import SessionUpdate
from wizard_api.services import (
    agent_service,
    artifact_sync,
    bpmn_review,
    bpmn_service,
    session_service,
)

requires_solution_wizard = pytest.mark.skipif(
    not bpmn_service.solution_wizard_available(),
    reason="solution_wizard package not installed",
)

BLUEPRINT = {
    "name": "Invoices",
    "description": "Test",
    "goal": "Classify invoices",
    "steps": [
        {"id": "input", "name": "Invoice intake", "type": "io"},
        {"id": "extract", "name": "Data extraction", "type": "ai", "component": "extractor"},
        {"id": "review", "name": "Approval", "type": "human_review"},
    ],
}


def _session(client, db_session) -> dict:
    created = client.post("/sessions", json={"user_id": "review", "title": "Review"}).json()
    client.patch(f"/sessions/{created['id']}/blueprint", json={"content": BLUEPRINT})
    session = session_service.get_session(db_session, uuid.UUID(created["id"]))
    session_service.update_session(
        db_session,
        session,
        SessionUpdate(step=artifact_sync.STEP_BPMN, gate_statuses={"gate_1": "approved"}),
    )
    return created


def _snapshot(sid: str, purpose: str = bpmn_review.REVIEW, turn: str = "t1") -> tuple[str, bool]:
    return sessions_router._bpmn_snapshot_for_agent(sid, purpose, turn)


def _turn_ended_whole(db_session, sid: str, turn: str) -> None:
    """What the chat route does when turn ``turn`` ends with a whole reply."""
    db_session.expire_all()
    session = session_service.get_session(db_session, uuid.UUID(sid))
    sessions_router._bpmn_review_done(db_session, session, turn)


def _parts(text: str) -> dict:
    """The snapshot's JSON block (everything after its first blank line)."""
    return json.loads(text.split("\n\n", 1)[1])


def _write_draft(output_dir: str, draft: dict) -> None:
    os.makedirs(output_dir, exist_ok=True)
    with open(os.path.join(output_dir, artifact_sync.DRAFT_BLUEPRINT_FILE), "w") as fh:
        json.dump(draft, fh)


@requires_postgres
@requires_solution_wizard
def test_the_snapshot_holds_the_diagram_its_mapping_and_its_source_under_one_digest(
    client, db_session
):
    sid = _session(client, db_session)["id"]

    text, refused = _snapshot(sid)

    assert not refused, text
    parts = _parts(text)
    assert parts["digest"] == bpmn_review.source_digest(parts["blueprint"])
    assert parts["xml"].lstrip().startswith("<?xml")
    # Every mapped element is in the XML, and its path resolves in the blueprint given.
    steps = parts["blueprint"]["workflow"]["steps"]
    for element_id, entry in parts["mapping"].items():
        assert f'id="{element_id}"' in parts["xml"]
        path = entry.get("blueprint_path", "")
        if path.startswith("workflow.steps["):
            index = int(path.split("[")[1].split("]")[0])
            assert index < len(steps)
    # The same process as the Workflow tab shows, without its coordinates.
    shown = client.get(f"/sessions/{sid}/bpmn").text
    assert parts["xml"] == bpmn_review.process_xml(shown)
    assert "BPMNDiagram" in shown and "BPMNDiagram" not in parts["xml"]


@requires_postgres
@requires_solution_wizard
def test_the_snapshot_follows_a_change_made_earlier_in_the_same_turn(client, db_session):
    created = _session(client, db_session)
    sid = created["id"]
    first = _parts(_snapshot(sid)[0])

    # The agent edits its draft blueprint during the turn, after the turn's ui_view.
    draft = json.loads(json.dumps(first["blueprint"]))
    draft["workflow"]["steps"][0]["name"] = "Invoice intake by e-mail"
    _write_draft(created["output_dir"], draft)

    text, refused = _snapshot(sid, bpmn_review.VERIFY)

    assert not refused, text
    second = _parts(text)
    assert second["digest"] != first["digest"]
    assert "Invoice intake by e-mail" in second["xml"]
    assert second["blueprint"]["workflow"]["steps"][0]["name"] == "Invoice intake by e-mail"


@requires_postgres
@requires_solution_wizard
def test_taking_a_snapshot_changes_no_blueprint(client, db_session):
    created = _session(client, db_session)
    sid = created["id"]
    before = client.get(f"/sessions/{sid}").json()
    draft_path = os.path.join(created["output_dir"], artifact_sync.DRAFT_BLUEPRINT_FILE)
    draft_before = open(draft_path).read() if os.path.exists(draft_path) else None

    _snapshot(sid)

    db_session.expire_all()
    after = client.get(f"/sessions/{sid}").json()
    assert after["blueprint"] == before["blueprint"]
    assert after["active_version"] == before["active_version"]
    draft_after = open(draft_path).read() if os.path.exists(draft_path) else None
    assert draft_after == draft_before


@requires_postgres
@requires_solution_wizard
def test_one_review_and_one_verification_then_stop_and_retries_do_not_reset(client, db_session):
    sid = _session(client, db_session)["id"]

    assert not _snapshot(sid, bpmn_review.REVIEW, "t1")[1]
    assert not _snapshot(sid, bpmn_review.REVIEW, "t1")[1]  # the same review again: a retry
    assert not _snapshot(sid, bpmn_review.VERIFY, "t1")[1]
    text, refused = _snapshot(sid, bpmn_review.VERIFY, "t1")
    assert refused and "finished" in text
    text, refused = _snapshot(sid, bpmn_review.REVIEW, "t1")
    assert refused and "finished" in text

    db_session.expire_all()
    stored = client.get(f"/sessions/{sid}").json()["metadata"][bpmn_review.STATE_KEY]
    assert stored["cycle"] == 1
    assert stored["stage"] == "verified"


@requires_postgres
@requires_solution_wizard
def test_the_tool_reaches_only_its_own_session(client, db_session):
    mine = _session(client, db_session)["id"]
    other = _session(client, db_session)["id"]

    # The tool reads no session from its call: its session is the one it was made for.
    seen: list[str] = []
    original = agent_service._bpmn_snapshotter

    def record(session_id, purpose, turn, turn_digest):
        seen.append(session_id)
        return ("ok", False)

    agent_service.set_bpmn_snapshotter(record)
    try:
        asyncio.run(
            agent_service.review_bpmn_for_agent(mine, {"purpose": "review", "session_id": other})
        )
    finally:
        agent_service.set_bpmn_snapshotter(original)
    assert seen == [mine]

    # My finished cycle leaves the other session's state, and its limit, alone.
    _snapshot(mine, bpmn_review.REVIEW, "t1")
    _snapshot(mine, bpmn_review.VERIFY, "t1")
    db_session.expire_all()
    assert bpmn_review.STATE_KEY not in client.get(f"/sessions/{other}").json()["metadata"]
    other_text, refused = _snapshot(other, bpmn_review.REVIEW, "t1")
    assert not refused, other_text
    assert _parts(other_text)["cycle"] == 1


def test_a_session_that_no_longer_exists_gets_a_refusal(monkeypatch):
    monkeypatch.setattr(session_service, "get_session", lambda db, session_id: None)
    text, refused = sessions_router._bpmn_snapshot_for_agent(str(uuid.uuid4()), "review", "t")
    assert refused and "no longer exists" in text


def test_the_tool_answers_a_refusal_as_an_error_and_passes_the_turn(monkeypatch):
    calls: list[tuple] = []

    def snapshotter(session_id, purpose, turn, turn_digest):
        calls.append((session_id, purpose, turn, turn_digest))
        return ("refused", True)

    monkeypatch.setattr(agent_service, "_bpmn_snapshotter", snapshotter)
    sid = str(uuid.uuid4())
    turn = agent_service.Turn("hello")
    turn.workflow_digest = "start"
    monkeypatch.setitem(agent_service.TURNS, sid, turn)

    monkeypatch.setattr(agent_service, "create_sdk_mcp_server", lambda name, tools: tools)
    handler = next(t.handler for t in agent_service._wizard_tools(sid) if t.name == "review_bpmn")
    answer = asyncio.run(handler({"purpose": "verify"}))

    assert answer == {"content": [{"type": "text", "text": "refused"}], "is_error": True}
    assert calls == [(sid, "verify", turn.id, "start")]


@requires_postgres
@requires_solution_wizard
def test_large_snapshot_files_match_the_snapshot_and_are_readable_by_the_guard(
    client, db_session, monkeypatch
):
    from pathlib import Path

    from wizard_api.services import agent_tool_guard

    created = _session(client, db_session)
    original = bpmn_service.generate_bpmn_view
    expected = {}

    def large_view(*args, **kwargs):
        xml, mapping, blueprint = original(*args, **kwargs)
        xml += "<!--" + "large workflow " * 4_000 + "-->"
        expected.update(
            xml=xml, mapping=bpmn_service.named_mapping(mapping, blueprint), blueprint=blueprint
        )
        return xml, mapping, blueprint

    monkeypatch.setattr(bpmn_service, "generate_bpmn_view", large_view)
    text, refused = _snapshot(created["id"])
    assert not refused, text
    assert len(text.encode("utf-8")) <= bpmn_review.MAX_INLINE_BYTES
    body = _parts(text)
    guard = agent_tool_guard.ToolGuard(
        Path(__file__).resolve().parents[2] / "solution_wizard", Path(created["output_dir"])
    )
    for part, name in body["files"].items():
        path = Path(name)
        assert path.is_relative_to(Path(created["output_dir"]) / "ui_view")
        assert guard.check("Read", {"file_path": str(path)}) is None
        content = path.read_text(encoding="utf-8")
        assert (content if part == "xml" else json.loads(content)) == expected[part]
    assert body["digest"] == bpmn_review.source_digest(expected["blueprint"])


@requires_postgres
@requires_solution_wizard
@pytest.mark.parametrize("purpose", [bpmn_review.REVIEW, bpmn_review.VERIFY])
def test_file_write_failure_does_not_consume_a_large_snapshot_round(
    client, db_session, monkeypatch, purpose
):
    sid = _session(client, db_session)["id"]
    if purpose == bpmn_review.VERIFY:
        assert not _snapshot(sid)[1]
    before = client.get(f"/sessions/{sid}").json()["metadata"].get(bpmn_review.STATE_KEY)
    original = bpmn_service.generate_bpmn_view

    def large_view(*args, **kwargs):
        xml, mapping, blueprint = original(*args, **kwargs)
        return xml + "<!--" + "x" * 60_000 + "-->", mapping, blueprint

    monkeypatch.setattr(bpmn_service, "generate_bpmn_view", large_view)
    monkeypatch.setattr(artifact_sync, "write_ui_view", lambda *args: False)
    text, refused = _snapshot(sid, purpose)
    assert refused and "review did not run" in text
    db_session.expire_all()
    after = client.get(f"/sessions/{sid}").json()["metadata"].get(bpmn_review.STATE_KEY)
    assert after == before


@requires_postgres
@requires_solution_wizard
def test_a_later_turn_whose_change_the_agent_already_undid_gets_a_new_cycle(client, db_session):
    """Seen live: the turn found a broken workflow, the agent corrected it before its
    first call, and the workflow was again the one the last cycle had reviewed."""
    sid = _session(client, db_session)["id"]
    reviewed = _parts(_snapshot(sid, bpmn_review.REVIEW, "t1")[0])["digest"]
    _turn_ended_whole(db_session, sid, "t1")

    refused_text, refused = sessions_router._bpmn_snapshot_for_agent(
        sid, bpmn_review.REVIEW, "t2", reviewed
    )
    assert refused and "same as in the last automatic review" in refused_text

    text, refused = sessions_router._bpmn_snapshot_for_agent(
        sid, bpmn_review.REVIEW, "t3", "broken-at-turn-start"
    )
    assert not refused, text
    assert _parts(text)["cycle"] == 2


@requires_postgres
@requires_solution_wizard
def test_a_snapshot_handed_out_in_an_interrupted_turn_is_not_told_as_a_finished_review(
    client, db_session
):
    """Review point: handing out the snapshot recorded the review as done, so after a
    stop or a turn limit the next turn heard that the review "already checked" it."""
    sid = _session(client, db_session)["id"]
    reviewed = _parts(_snapshot(sid, bpmn_review.REVIEW, "t1")[0])["digest"]
    # t1 ends without a whole reply: nothing records its review as done.

    text, refused = sessions_router._bpmn_snapshot_for_agent(
        sid, bpmn_review.REVIEW, "t2", reviewed
    )

    assert not refused, text
    assert "already checked" not in text
    assert _parts(text)["cycle"] == 2
    db_session.expire_all()
    stored = client.get(f"/sessions/{sid}").json()["metadata"][bpmn_review.STATE_KEY]
    assert stored["finished"] is False and stored["turn"] == "t2"

    # Once a turn has ended whole, an unchanged workflow is not reviewed again.
    _turn_ended_whole(db_session, sid, "t2")
    text, refused = sessions_router._bpmn_snapshot_for_agent(
        sid, bpmn_review.REVIEW, "t3", reviewed
    )
    assert refused and "already checked" in text


def test_the_tool_is_allowed_and_guarded_like_the_other_wizard_tools():
    from wizard_api.services import agent_tool_guard

    assert agent_service.REVIEW_BPMN_TOOL == "mcp__wizard__review_bpmn"
    assert agent_service.REVIEW_BPMN_TOOL in agent_tool_guard._WIZARD_TOOLS
