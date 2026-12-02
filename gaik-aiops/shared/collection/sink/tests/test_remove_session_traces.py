"""The operator's tool for removing one session's traces from MLflow (remove_session_traces.py).

It finds a session by the pseudonym the collector makes of its id, so it must make the same one;
it deletes that session's traces and no other's; and without --apply it deletes nothing. The stack
tests send traces as the wizard API does and are skipped when the stack is not running.
"""

import hashlib
import importlib.util
import json
import os
import secrets
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest
import test_mlflow_stack as stack

TOOL = Path(__file__).resolve().parents[4] / "deploy/k8s/stack/overlays/rahti/remove_session_traces.py"
OPENBAO = os.environ.get("OPENBAO_ADDR", "http://127.0.0.1:8200")


def _tool():
    spec = importlib.util.spec_from_file_location("remove_session_traces", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_pseudonym_is_the_collectors_keyed_hash_of_the_session_id():
    session_id = "0f8fad5b-d9cb-469f-a165-70867728950e"
    expected = hashlib.sha256(f"a-keysession:{session_id}".encode()).hexdigest()
    tool = _tool()
    assert tool.pseudonym("a-key", session_id) == expected
    # However the id is written, it is the one the wizard API sends: lower case, with hyphens.
    for written in (session_id.upper(), session_id.replace("-", ""), "{" + session_id + "}"):
        assert tool.pseudonym("a-key", written) == expected
    with pytest.raises(ValueError):
        tool.pseudonym("a-key", "not a session id")


def test_without_the_key_or_with_something_that_is_no_session_id_nothing_is_asked_of_mlflow(monkeypatch, capsys):
    tool = _tool()
    monkeypatch.setattr(tool, "_post", lambda *args: pytest.fail("MLflow was called"))
    monkeypatch.delenv("PSEUDONYM_KEY", raising=False)
    assert tool.main([str(uuid.uuid4()), "--apply"]) == 2
    monkeypatch.setenv("PSEUDONYM_KEY", "a-key")
    assert tool.main(["not a session id", "--apply"]) == 2
    assert "a-key" not in "".join(capsys.readouterr())


def _stack_key() -> str:
    """The pseudonym key the running stack uses: the vault's with the OpenBao overlay, else compose's."""
    request = urllib.request.Request(f"{OPENBAO}/v1/gaik/data/collection/pseudonym",
                                     headers={"X-Vault-Token": os.environ.get("OPENBAO_ROOT_TOKEN", "root-local-only")})
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return json.load(response)["data"]["data"]["key"]
    except (urllib.error.URLError, OSError):
        return os.environ.get("PSEUDONYM_KEY", "local-dev-key")


def _turn(session_id: str, text: str) -> str:
    """One chat turn of that session, with its text, sent as the wizard API sends it; its trace id."""
    trace_id, spans = stack._wizard_chat_trace(stack._attr("gaik.session.id", session_id))
    for span in spans:
        for attribute in span["attributes"]:
            if attribute["key"] == "mlflow.spanInputs":
                attribute["value"]["stringValue"] = stack._conversation("user", text)
    stack._post_spans("wizard-v2-api", spans, own_way_in=True)
    stack._find_trace(trace_id)
    return trace_id


def _stored(trace_id: str) -> bool:
    try:
        stack._get(f"{stack.MLFLOW}/api/3.0/mlflow/traces/get?trace_id={trace_id}")
    except urllib.error.HTTPError as exc:
        assert exc.code == 404
        return False
    return True


@pytest.mark.skipif(not stack._up(), reason="collector or MLflow not running")
def test_one_sessions_traces_are_listed_then_deleted_and_no_other_sessions(monkeypatch, capsys):
    tool = _tool()
    monkeypatch.setenv("PSEUDONYM_KEY", _stack_key())
    monkeypatch.setenv("MLFLOW_URL", stack.MLFLOW)
    asked, other = str(uuid.uuid4()), str(uuid.uuid4())
    word = f"word-{secrets.token_hex(6)}"
    theirs = [_turn(asked, f"{word} first"), _turn(asked, f"{word} second")]
    kept = _turn(other, "another session's message")

    # Without --apply: both of the session's traces are named, and nothing is deleted.
    assert tool.main([asked.upper()]) == 0
    listed = capsys.readouterr().out
    assert all(trace_id in listed for trace_id in theirs) and kept not in listed
    assert "2 trace(s)" in listed and "Nothing deleted" in listed
    # The tool prints ids and times, not what was written.
    assert word not in listed
    assert all(_stored(trace_id) for trace_id in [*theirs, kept])

    assert tool.main([asked, "--apply"]) == 0
    assert "Checked: MLflow holds no trace under this session now." in capsys.readouterr().out
    assert not any(_stored(trace_id) for trace_id in theirs)
    # The other session's trace is untouched, text and all.
    assert _stored(kept)
    assert "another session" in json.dumps(stack._find_trace(kept), ensure_ascii=False)

    # Asked again, there is nothing left to name.
    assert tool.main([asked, "--apply"]) == 0
    assert "0 trace(s)" in capsys.readouterr().out
