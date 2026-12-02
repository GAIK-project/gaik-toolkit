"""A resumed agent is charged for what it spends, not again for what it spent before.

The CLI goes on from the cost its transcript holds when it resumes a conversation, so
``total_cost_usd`` of a resumed agent starts at the spend that was charged before. The
last test runs the CLI the SDK bundles against a stand-in for the model's API on
127.0.0.1, with a made-up key: where the CLI keeps that cost is not documented, so an
SDK update that changes it has to fail here.
"""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from claude_agent_sdk import ClaudeSDKClient, ResultMessage
from wizard_api import telemetry
from wizard_api.services import agent_service, agent_tool_guard

SDK_ID = "11111111-1111-4111-8111-111111111111"


def _total(usd: float | None) -> SimpleNamespace:
    return SimpleNamespace(total_cost_usd=usd)


@pytest.fixture()
def transcript(tmp_path, monkeypatch):
    monkeypatch.setenv("WIZARD_AGENT_STATE_DIR", str(tmp_path / "state"))
    path = tmp_path / "state" / "projects" / "-solution-wizard" / f"{SDK_ID}.jsonl"
    path.parent.mkdir(parents=True)
    return path


def _state(usd) -> str:
    return json.dumps({"type": "cost-state", "sessionId": SDK_ID, "totalCostUSD": usd})


# --- what a reply of a resumed agent is charged ------------------------------


def test_a_resumed_agent_is_not_charged_for_what_it_cost_before() -> None:
    agent = {"resumed_cost_usd": 3.0}
    assert telemetry.query_cost(agent, _total(3.2)) == pytest.approx(0.2)
    assert telemetry.query_cost(agent, _total(3.5)) == pytest.approx(0.3)
    # Since it was started, as its budget is counted (fit_budget, unreported_query_cost).
    assert agent["cost_total_usd"] == pytest.approx(0.5)
    assert telemetry.query_cost(agent, _total(None)) is None


def test_a_resumed_agent_that_starts_from_zero_is_charged_all_it_reports() -> None:
    agent = {"resumed_cost_usd": 3.0}
    assert telemetry.query_cost(agent, _total(0.4)) == pytest.approx(0.4)
    assert telemetry.query_cost(agent, _total(3.6)) == pytest.approx(3.2)


# --- what the transcript says ------------------------------------------------


def test_the_last_cost_in_the_transcript_is_where_a_resume_goes_on(transcript) -> None:
    said = json.dumps({"type": "user", "message": {"content": _state(99.0)}})
    transcript.write_text(
        "\n".join([_state(0.4), said, _state(1.25), said, '{"type": "cost-state", "totalCo']),
        encoding="utf-8",
    )
    assert agent_service.transcript_cost(SDK_ID) == pytest.approx(1.25)


@pytest.mark.parametrize(
    "text",
    ["", "{}\n", _state(None), _state("x"), _state(-1), _state(float("nan")), '["cost-state"]'],
)
def test_a_transcript_without_a_usable_cost_takes_nothing_off(transcript, text) -> None:
    transcript.write_text(text, encoding="utf-8")
    assert agent_service.transcript_cost(SDK_ID) == 0.0


def test_no_transcript_takes_nothing_off(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("WIZARD_AGENT_STATE_DIR", str(tmp_path))
    assert agent_service.transcript_cost(SDK_ID) == 0.0
    monkeypatch.delenv("WIZARD_AGENT_STATE_DIR")
    monkeypatch.delenv("WIZARD_SESSION_OUTPUT_ROOT", raising=False)
    assert agent_service.transcript_cost(SDK_ID) == 0.0


# --- starting an agent -------------------------------------------------------


class _Client:
    def __init__(self, fails=False):
        self.fails = fails

    async def connect(self):
        if self.fails:
            raise RuntimeError("cannot resume")

    async def query(self, _prompt):
        pass

    async def receive_response(self):
        return
        yield

    async def disconnect(self):
        pass


@pytest.mark.parametrize(("fails", "cost"), [(False, 2.5), (True, 0.0)])
def test_only_an_agent_that_was_resumed_has_an_earlier_cost(
    transcript, tmp_path, monkeypatch, fails, cost
) -> None:
    transcript.write_text(_state(2.5), encoding="utf-8")
    wizard = tmp_path / "solution_wizard"
    wizard.mkdir()
    (wizard / "SKILL.md").write_text("")
    clients = iter([_Client(fails=fails), _Client()])
    monkeypatch.setattr(agent_service, "_SDK_AVAILABLE", True)
    monkeypatch.setattr(agent_service, "resolve_wizard_dir", lambda: wizard)
    monkeypatch.setattr(agent_service, "_build_options", lambda *a, **k: None)
    monkeypatch.setattr(agent_service, "ClaudeSDKClient", lambda options=None: next(clients))
    monkeypatch.setattr(agent_service, "AGENT_SESSIONS", {})

    agent = asyncio.run(
        agent_service.get_or_create_session(
            "s", str(tmp_path / "out"), "en", resume_id=SDK_ID, transcript=[], user_id="u"
        )
    )

    assert (agent["resumed"] == "sdk") is not fails
    assert agent["resumed_cost_usd"] == cost


# --- the CLI the SDK bundles -------------------------------------------------


class _Api(BaseHTTPRequestHandler):
    """Answers every model request with the same short, priced reply."""

    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        message = {
            "id": "m",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-5-5",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        events = [
            {"type": "message_start", "message": message},
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "ok"},
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 40000},
            },
            {"type": "message_stop"},
        ]
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_the_bundled_cli_goes_on_from_the_cost_in_its_transcript(tmp_path, monkeypatch) -> None:
    state = tmp_path / "state"
    wizard = tmp_path / "solution_wizard"
    (wizard / "scripts").mkdir(parents=True)
    (wizard / "SKILL.md").write_text("")
    out = tmp_path / "out"
    out.mkdir()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for name in ("CLAUDE_CODE_USE_FOUNDRY", "ANTHROPIC_AUTH_TOKEN", "WIZARD_AGENT_BRIDGE_SOCKET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("WIZARD_AGENT_STATE_DIR", str(state))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(state))
    monkeypatch.setenv("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "made-up-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setattr(agent_service, "_model", lambda: "claude-sonnet-5-5")

    async def replies(count: int, resume: str | None = None, budget: float | None = None):
        """What ``count`` replies of one agent are charged, and their results."""
        options = agent_service._build_options(
            wizard,
            out,
            resume=resume,
            guard=agent_tool_guard.ToolGuard(wizard, out),
            budget_usd=budget,
        )
        options.permission_mode = "default"  # as root the CLI refuses the wizard's own
        agent = {"resumed_cost_usd": agent_service.transcript_cost(resume) if resume else 0.0}
        client = ClaudeSDKClient(options=options)
        charged, results = [], []
        async with asyncio.timeout(90):
            await client.connect()
            try:
                for _ in range(count):
                    await client.query("hello")
                    async for message in client.receive_response():
                        if isinstance(message, ResultMessage):
                            results.append(message)
                            charged.append(telemetry.query_cost(agent, message))
            finally:
                await client.disconnect()
        return charged, results

    async def scenario() -> None:
        (price, *_), (first, *_) = await replies(2)
        sid = first.session_id
        assert price > 0.1  # the CLI knows the model's price
        assert agent_service.transcript_cost(sid) == pytest.approx(2 * price, rel=0.01)

        # Resumed: the CLI's total goes on, what is charged does not.
        charged, results = await replies(2, resume=sid)
        assert results[0].total_cost_usd == pytest.approx(3 * price, rel=0.01)
        assert charged == pytest.approx([price, price], rel=0.01)

        # A killed CLI writes no record: the resume goes on from the one before.
        (path,) = (state / "projects").glob(f"*/{sid}.jsonl")
        lines = path.read_text(encoding="utf-8").splitlines()
        last = max(i for i, x in enumerate(lines) if json.loads(x).get("type") == "cost-state")
        path.write_text("\n".join(lines[:last] + lines[last + 1 :]) + "\n", encoding="utf-8")
        charged, results = await replies(1, resume=sid)
        assert results[0].total_cost_usd == pytest.approx(3 * price, rel=0.01)
        assert charged == pytest.approx([price], rel=0.01)

        # Its budget is counted from the resume, as cost_total_usd is.
        charged, results = await replies(2, resume=sid, budget=1.5 * price)
        assert [r.subtype for r in results] == ["success", "error_max_budget_usd"]
        assert charged == pytest.approx([price, price], rel=0.01)

    try:
        asyncio.run(scenario())
    finally:
        server.shutdown()
        server.server_close()
