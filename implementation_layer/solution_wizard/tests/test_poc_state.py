"""poc_state.py, the helper every package gets for the decision contract: where the
state is kept, open decisions with a stable id, and answers applied once and only
while their decision is open."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

TEMPLATE = (
    Path(__file__).resolve().parents[1] / "templates" / "poc" / "_common" / "poc_state.py.tmpl"
)

QUESTION = {
    "id": "clarify",
    "question": "Ask the supplier for the due date?",
    "answer_key": "confirm_clarification_request",
    "kind": "confirm",
}


@pytest.fixture
def state(tmp_path, monkeypatch):
    """The helper as a package has it, its state in a folder the page would give."""
    monkeypatch.setenv("POC_STATE_DIR", str(tmp_path / "page-state"))
    package = tmp_path / "pkg"
    package.mkdir()
    helper = package / "poc_state.py"
    helper.write_text(TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("poc_state_under_test", helper)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "out").mkdir()
    (tmp_path / "in").mkdir()
    module.out, module.sample = tmp_path / "out", tmp_path / "in"
    return module


def _pending(state, record=None, status="on_hold_missing_information"):
    return state.write_pending(
        state.out,
        item="invoice.pdf",
        case_id="CASE-1",
        status=status,
        questions=[QUESTION],
        record=record or {"invoice_number": "LCS-7781", "due_date": None},
        missing_fields=["due_date"],
    )


def _answer(state, decision_id, **answers):
    (state.sample / "decisions.json").write_text(
        json.dumps(
            {
                "decision_id": decision_id,
                "item": "invoice.pdf",
                "case_id": "CASE-1",
                "answers": answers or {"confirm_clarification_request": True},
            }
        ),
        encoding="utf-8",
    )


def test_the_state_folder_is_the_pages_when_it_gives_one(state, tmp_path):
    assert state.state_dir() == tmp_path / "page-state"
    assert state.state_dir().is_dir()


def test_without_the_page_the_state_folder_is_the_packages_own(state, monkeypatch):
    monkeypatch.delenv("POC_STATE_DIR")
    assert state.state_dir() == Path(state.__file__).resolve().parent / "state"


def test_a_pending_decision_is_written_where_the_page_reads_it(state):
    written = _pending(state)
    on_disk = json.loads((state.out / "invoice.pdf_pending_decision.json").read_text("utf-8"))
    assert on_disk == written
    assert written["decision_id"].startswith("dec_")
    assert len(written["decision_id"]) <= 64
    assert written["questions"] == [QUESTION]


def test_the_same_record_and_question_keep_their_id_and_a_new_record_gets_a_new_one(state):
    first = _pending(state)["decision_id"]
    assert _pending(state)["decision_id"] == first
    changed = _pending(state, record={"invoice_number": "LCS-7781", "due_date": "2026-12-05"})
    assert changed["decision_id"] != first


def test_an_answer_to_the_open_decision_is_applied_once(state):
    decision_id = _pending(state)["decision_id"]
    _answer(state, decision_id)

    assert state.answer_for("invoice.pdf", state.sample) == {"confirm_clarification_request": True}
    # The same answer again (a rerun, a second click) changes nothing.
    assert state.answer_for("invoice.pdf", state.sample) is None


def test_an_answer_to_an_older_version_of_the_record_is_ignored(state):
    old = _pending(state)["decision_id"]
    _pending(state, record={"invoice_number": "LCS-7781", "due_date": "2026-12-05"})
    _answer(state, old)
    assert state.answer_for("invoice.pdf", state.sample) is None


def test_an_answer_for_another_item_or_case_is_ignored(state):
    decision_id = _pending(state)["decision_id"]
    _answer(state, decision_id)
    assert state.answer_for("other.pdf", state.sample) is None
    data = json.loads((state.sample / "decisions.json").read_text("utf-8"))
    data["case_id"] = "CASE-2"
    (state.sample / "decisions.json").write_text(json.dumps(data), encoding="utf-8")
    assert state.answer_for("invoice.pdf", state.sample) is None


def test_the_open_decision_survives_a_new_run_folder(state, tmp_path):
    # The page runs each time in a new folder: only the state folder carries over.
    decision_id = _pending(state)["decision_id"]
    new_sample = tmp_path / "run2-in"
    new_sample.mkdir()
    (new_sample / "decisions.json").write_text(
        json.dumps(
            {
                "decision_id": decision_id,
                "item": "invoice.pdf",
                "case_id": "CASE-1",
                "answers": {"confirm_clarification_request": True},
            }
        ),
        encoding="utf-8",
    )
    assert state.answer_for("invoice.pdf", new_sample) == {"confirm_clarification_request": True}


@pytest.mark.parametrize("content", ["not json", "[1]", '{"decision_id": "../x"}'])
def test_a_broken_decisions_file_is_no_answer(state, content):
    _pending(state)
    (state.sample / "decisions.json").write_text(content, encoding="utf-8")
    assert state.answer_for("invoice.pdf", state.sample) is None


def test_closing_a_decision_removes_its_pending_file(state):
    _pending(state)
    state.close_decision(state.out, "invoice.pdf")
    assert not (state.out / "invoice.pdf_pending_decision.json").exists()
    assert state.open_decision("invoice.pdf") is None


def test_done_marks_an_action_once(state):
    assert state.first_time("export:CASE-1") is True
    assert state.first_time("export:CASE-1") is False
    assert state.first_time("export:CASE-2") is True


def test_every_package_gets_the_helper(tmp_path):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from solution_wizard.blueprint import Blueprint
    from solution_wizard.scaffolder import scaffold_poc

    examples = Path(__file__).resolve().parents[1] / "examples"
    result = scaffold_poc(
        Blueprint.from_file(examples / "document_extraction_blueprint.json"), tmp_path
    )
    helper = result["poc_dir"] / "poc_state.py"
    assert helper in result["files"]
    assert helper.read_text(encoding="utf-8") == TEMPLATE.read_text(encoding="utf-8")


def test_skill_md_tells_the_agent_to_use_the_helper():
    skill = (Path(__file__).resolve().parents[1] / "SKILL.md").read_text(encoding="utf-8")
    flat = " ".join(skill.split())
    assert "poc_state.py" in flat
    for name in ("write_pending", "answer_for", "first_time", "state_dir"):
        assert name in flat, name


def test_the_helper_needs_the_standard_library_only():
    import ast
    import sys

    tree = ast.parse(TEMPLATE.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported - {"__future__"} <= sys.stdlib_module_names
