"""A review_bpmn snapshot counts as a finished review only when the chat turn that took
it ends with a whole reply. A turn the user stopped, one cut at the turn limit, and one
that ends with nothing said leave the review open, and the next message may take the same
workflow up again (bounded by ``bpmn_review.MAX_RESUMED_REVIEWS``).

The chat route runs as it does in production; the agent is a fake whose query calls the
real review_bpmn tool in the running turn and then ends the turn as the script says.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid

import pytest
from claude_agent_sdk import ResultMessage
from conftest import requires_postgres
from sqlalchemy.orm import sessionmaker
from wizard_api.db import get_db
from wizard_api.main import app
from wizard_api.schemas.session import SessionUpdate
from wizard_api.services import agent_service as svc
from wizard_api.services import artifact_sync, bpmn_review, bpmn_service, session_service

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

_END = object()


def _result(**overrides) -> ResultMessage:
    fields = dict(
        subtype="success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=False,
        num_turns=1,
        session_id="11111111-1111-4111-8111-111111111111",
    )
    fields.update(overrides)
    return ResultMessage(**fields)


def _delta(text: str):
    import dataclasses

    wanted = {f.name for f in dataclasses.fields(svc.StreamEvent)}
    event = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}}
    kwargs = {"uuid": "u", "session_id": "s", "event": event, "parent_tool_use_id": None}
    return svc.StreamEvent(**{k: v for k, v in kwargs.items() if k in wanted})


class ReviewingAgent:
    """Each query calls review_bpmn in the running turn, then ends as ``endings`` say:
    "whole" (a reply and a success result), "empty" (a success result with nothing
    said), "turn_limit", or "stop" (writes and waits for the user's stop)."""

    def __init__(self, sid: str, endings: list[str]):
        self.sid = sid
        self.endings = endings
        self.answers: list[tuple[str, bool]] = []
        self.stream: asyncio.Queue = asyncio.Queue()
        self.queries = 0

    async def query(self, prompt, session_id="default"):
        ending = self.endings[self.queries]
        self.queries += 1
        self.answers.append(await svc.review_bpmn_for_agent(self.sid, {"purpose": "review"}))
        if ending == "empty":
            await self.stream.put(_result())
            return
        await self.stream.put(_delta("Tarkistin työnkulun."))
        if ending == "whole":
            await self.stream.put(_result())
        elif ending == "turn_limit":
            await self.stream.put(_result(subtype="error_max_turns", is_error=True))

    async def interrupt(self):
        await self.stream.put(
            _result(
                subtype="error_during_execution",
                is_error=True,
                terminal_reason="aborted_streaming",
            )
        )

    async def disconnect(self):
        await self.stream.put(_END)

    async def receive_response(self):
        while True:
            message = await self.stream.get()
            if message is _END:
                return
            yield message
            if isinstance(message, ResultMessage):
                return


@pytest.fixture(autouse=True)
def _fresh_agent_state(monkeypatch):
    monkeypatch.setattr(svc, "AGENT_SESSIONS", {})
    monkeypatch.setattr(svc, "TURNS", {})
    monkeypatch.setattr(svc, "_START_LOCKS", {})
    monkeypatch.setattr(svc, "_STARTING", {})


@pytest.fixture
def client(client, db_engine):
    """A database session of its own for every request: the stop is sent from a
    second thread, as a page sends it."""
    factory = sessionmaker(autocommit=False, autoflush=False, bind=db_engine)

    def own_session():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = own_session
    return client


def _session(client, db_engine) -> str:
    sid = client.post("/sessions", json={"user_id": "review", "title": "Review"}).json()["id"]
    client.patch(f"/sessions/{sid}/blueprint", json={"content": BLUEPRINT})
    db = sessionmaker(bind=db_engine)()
    try:
        session = session_service.get_session(db, uuid.UUID(sid))
        session_service.update_session(
            db,
            session,
            SessionUpdate(step=artifact_sync.STEP_BPMN, gate_statuses={"gate_1": "approved"}),
        )
    finally:
        db.close()
    return sid


def _live_agent(monkeypatch, fake: ReviewingAgent) -> None:
    session: dict = {"client": fake, "last_active": time.time(), "locale": "fi"}

    async def get_or_create_session(session_id, output_dir, locale=None, **kwargs):
        session.setdefault("lock", asyncio.Lock())
        svc.AGENT_SESSIONS[session_id] = session
        return session

    monkeypatch.setattr(svc, "get_or_create_session", get_or_create_session)


def _wait_for(condition, seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def _send(client, sid: str, ending: str):
    """One message whose turn ends as ``ending`` says; the frames the page got."""
    if ending != "stop":
        res = client.post(f"/sessions/{sid}/chat", json={"message": "Jatka", "locale": "fi"})
        assert res.status_code == 200
        return res.text
    sent: dict = {}
    sender = threading.Thread(
        target=lambda: sent.update(
            res=client.post(f"/sessions/{sid}/chat", json={"message": "Jatka", "locale": "fi"})
        )
    )
    sender.start()
    try:
        _wait_for(lambda: svc.running_turn(sid) is not None)
        _wait_for(lambda: len(svc.running_turn(sid).frames) >= 1)
        assert client.post(f"/sessions/{sid}/chat/stop").status_code == 202
    finally:
        sender.join(timeout=10)
    return sent["res"].text


def _review_state(client, sid: str) -> dict:
    return client.get(f"/sessions/{sid}").json()["metadata"][bpmn_review.STATE_KEY]


@requires_postgres
@requires_solution_wizard
@pytest.mark.parametrize("interruption", ["stop", "turn_limit"])
def test_an_interrupted_turn_leaves_its_review_open_for_the_next_message(
    client, db_engine, monkeypatch, interruption
):
    sid = _session(client, db_engine)
    fake = ReviewingAgent(sid, [interruption, "whole", "whole"])
    _live_agent(monkeypatch, fake)

    frames = _send(client, sid, interruption)
    assert '"done": true' not in frames
    first, refused = fake.answers[0]
    assert not refused, first
    assert _review_state(client, sid)["finished"] is False

    # The next message on the same workflow gets the review again, not "already checked".
    _send(client, sid, "whole")
    second, refused = fake.answers[1]
    assert not refused, second
    assert "already checked" not in second
    assert json.loads(second.split("\n\n", 1)[1])["cycle"] == 2
    assert _review_state(client, sid)["finished"] is True

    # That turn ended whole: the review is done, and the next one is told so.
    _send(client, sid, "whole")
    third, refused = fake.answers[2]
    assert refused and "already checked" in third


@requires_postgres
@requires_solution_wizard
def test_a_turn_that_ends_with_nothing_said_leaves_its_review_open(client, db_engine, monkeypatch):
    sid = _session(client, db_engine)
    # The message and both quiet "Please continue." nudges end with no text.
    fake = ReviewingAgent(sid, ["empty", "empty", "empty", "whole", "whole"])
    _live_agent(monkeypatch, fake)

    frames = _send(client, sid, "empty")
    assert fake.queries == 3
    assert '"done": true' in frames
    assert _review_state(client, sid)["finished"] is False

    # The next message on the same workflow gets the review again, not "already checked".
    _send(client, sid, "whole")
    again, refused = fake.answers[3]
    assert not refused and "already checked" not in again
    assert _review_state(client, sid)["finished"] is True

    _send(client, sid, "whole")
    last, refused = fake.answers[4]
    assert refused and "already checked" in last


@requires_postgres
@requires_solution_wizard
def test_reviews_after_turns_cut_at_the_limit_are_bounded(client, db_engine, monkeypatch):
    rounds = bpmn_review.MAX_RESUMED_REVIEWS + 2
    sid = _session(client, db_engine)
    fake = ReviewingAgent(sid, ["turn_limit"] * rounds)
    _live_agent(monkeypatch, fake)

    for _ in range(rounds):
        _send(client, sid, "turn_limit")

    refused = [answer[1] for answer in fake.answers]
    assert refused == [False] * (bpmn_review.MAX_RESUMED_REVIEWS + 1) + [True]
    assert "interrupted" in fake.answers[-1][0]
    assert "already checked" not in fake.answers[-1][0]
