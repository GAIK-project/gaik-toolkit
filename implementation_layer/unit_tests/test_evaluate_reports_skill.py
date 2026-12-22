"""Offline tests of the evaluate-reports skill's scripts. A fake client replaces the judge model."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = (
    Path(__file__).resolve().parents[1]
    / "no-code-assets/agent-skills/skills/evaluate-reports/scripts"
)
NAMES = ("common", "prepare", "check_rules", "judge", "score")

REPORT = """# Meeting report

## Summary

The beta is on January 15 (notes.txt). Costs rose by 1.5 % in Q3, i.e. slightly. [plan.md, p. 2]
The date was agreed.

## Actions

| Action | Owner |
| --- | --- |
| Send the plan (notes.txt) | Lisa |

- Call the client. (plan.md, "Notes (draft)")
"""
NOTES = "The beta release is on January 15. Lisa sends the plan."
PLAN = "Costs rose by 1.5 % in Q3. Call the client."


@pytest.fixture
def skill(monkeypatch):
    """The scripts, imported the way they import each other, and removed again afterwards."""
    saved = {name: sys.modules.pop(name, None) for name in NAMES}
    monkeypatch.syspath_prepend(str(SCRIPTS))
    modules = {name: importlib.import_module(name) for name in NAMES}
    yield type("Skill", (), modules)
    for name, module in saved.items():
        sys.modules.pop(name, None)
        if module is not None:
            sys.modules[name] = module


@pytest.fixture
def case(tmp_path):
    (tmp_path / "report.md").write_text(REPORT, encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "notes.txt").write_text(NOTES, encoding="utf-8")
    (tmp_path / "src" / "plan.md").write_text(PLAN, encoding="utf-8")
    checklist = {
        "approved": True,
        "required_sections": ["Summary"],
        "facts": [
            {
                "id": "F1",
                "fact": "The beta is on January 15",
                "source": "notes.txt",
                "quote": "The beta release is on January 15",
                "critical": True,
            }
        ],
        "instructions": [{"id": "I1", "section": "Actions", "check": "Actions are in a table"}],
    }
    (tmp_path / "checklist.json").write_text(json.dumps(checklist), encoding="utf-8")
    return tmp_path


def run(monkeypatch, module, *args):
    monkeypatch.setattr(sys, "argv", [module.__name__, *map(str, args)])
    module.main()


class FakeClient:
    """Approves everything, except what a test overrides for one item id."""

    def __init__(self, overrides=None, skip=False):
        self.overrides, self.skip, self.calls = overrides or {}, skip, 0

    def chat_parsed(self, messages, response_format, **kwargs):
        self.calls += 1
        listing = messages[1]["content"].split("# Items\n")[1].split("\n\nReturn exactly")[0]
        ids = [line.split(": ", 1)[0] for line in listing.split("\n")]
        good = {
            "reason": "ok",
            "verdict": "supported",
            "absence": False,
            "source": "notes.txt",
            "quote": "The beta release is on January 15",
            "followed": True,
            "supports": True,
            "yes": True,
        }
        if response_format.__name__ == "CoverageAnswers":
            good |= {"verdict": "included", "quote": "The beta is on January 15"}
        answers = [{"id": i, **good, **self.overrides.get(i, {})} for i in ids]
        return response_format.model_validate({"answers": answers[:1] if self.skip else answers})


def evaluate(monkeypatch, skill, case, client, *extra):
    work, checklist = case / "work", case / "checklist.json"
    run(monkeypatch, skill.prepare, "--report", case / "report.md", "--source", case / "src",
        "--work", work)  # fmt: skip
    run(monkeypatch, skill.check_rules, "--work", work, "--checklist", checklist, *extra)
    monkeypatch.setattr(skill.judge, "make_client", lambda provider, model: client)
    run(monkeypatch, skill.judge, "--work", work, "--checklist", checklist,
        "--provider", "azure", "--model", "m")  # fmt: skip
    run(monkeypatch, skill.score, "--work", work)
    return json.loads((work / "evaluation.json").read_text(encoding="utf-8"))


def test_report_is_split_into_statements_with_their_citations(skill):
    _, statements = skill.prepare.split_report(REPORT, ["notes.txt", "plan.md"])
    assert [(s["text"], s["citations"]) for s in statements] == [
        ("The beta is on January 15 (notes.txt).", ["notes.txt"]),
        ("Costs rose by 1.5 % in Q3, i.e. slightly. [plan.md, p. 2]", ["plan.md, p. 2"]),
        ("The date was agreed.", []),
        ("Action: Send the plan (notes.txt); Owner: Lisa", ["notes.txt"]),
        ('Call the client. (plan.md, "Notes (draft)")', ['plan.md, "Notes (draft)"']),
    ]


@pytest.mark.parametrize(
    ("quote", "found"),
    [
        ("the BETA release is on January 15", True),
        ("beta release ... Lisa sends", True),
        ("Lisa sends ... beta release", False),
        ("January 1", False),
        ("", False),
    ],
)
def test_quotes_must_be_in_the_text(skill, quote, found):
    assert skill.common.contains(NOTES, quote) is found


def test_scores_are_shares_and_the_overall_leaves_out_what_does_not_apply(monkeypatch, skill, case):
    client = FakeClient({"S002": {"verdict": "not_found"}, "Q1": {"yes": False, "quote": "Costs"}})
    result = evaluate(monkeypatch, skill, case, client)
    scores = {k: v["score"] for k, v in result["criteria"].items()}
    # S003 has no citation after it in its paragraph, so 4 of 5 statements are cited.
    assert scores == {
        "faithfulness": 8.0,
        "coverage": 10.0,
        "template": None,
        "instructions": 10.0,
        "citations": 8.0,
        "clarity": 9.0,
    }
    assert result["overall"] == 9.0
    assert result["result"] == "pass"


def test_same_report_reuses_the_saved_verdicts(monkeypatch, skill, case):
    client = FakeClient()
    first = evaluate(monkeypatch, skill, case, client)
    calls = client.calls
    assert evaluate(monkeypatch, skill, case, client) == first
    assert client.calls == calls


def test_a_contradicted_critical_fact_needs_correction(monkeypatch, skill, case):
    result = evaluate(monkeypatch, skill, case, FakeClient({"F1": {"verdict": "contradicted"}}))
    assert result["result"] == "needs correction"


def test_a_missing_required_section_needs_correction(monkeypatch, skill, case):
    text = REPORT.replace("## Summary", "## Overview")
    (case / "report.md").write_text(text, encoding="utf-8")
    result = evaluate(monkeypatch, skill, case, FakeClient())
    assert result["blocking"] == ["Required section missing: Summary"]


def test_a_quote_that_is_not_in_the_source_does_not_support_a_statement(monkeypatch, skill, case):
    result = evaluate(monkeypatch, skill, case, FakeClient({"S001": {"quote": "made up words"}}))
    assert result["criteria"]["faithfulness"]["passed"] == 4


def test_a_clarity_problem_without_a_quote_does_not_count(monkeypatch, skill, case):
    result = evaluate(
        monkeypatch, skill, case, FakeClient({"Q1": {"yes": False, "quote": "not in it"}})
    )
    assert result["criteria"]["clarity"]["score"] == 10.0


def test_items_the_model_skips_are_asked_again(monkeypatch, skill, case):
    result = evaluate(monkeypatch, skill, case, FakeClient(skip=True))
    assert result["criteria"]["faithfulness"]["checked"] == 5


def test_template_rules(monkeypatch, skill, case):
    rules = {
        "sections": [
            {"title": "Summary", "max_words": 5},
            {"title": "Actions", "format": "table", "columns": ["Action", "Owner"]},
            {"title": "Next steps"},
        ]
    }
    (case / "template.json").write_text(json.dumps(rules), encoding="utf-8")
    result = evaluate(monkeypatch, skill, case, FakeClient(), "--template", case / "template.json")
    failed = [r["rule"] for r in result["details"]["template"] if not r["passed"]]
    assert failed == ["Summary: at most 5 words", "Next steps: section is present"]
    assert result["result"] == "needs correction"


def test_an_unapproved_checklist_stops_the_judge(monkeypatch, skill, case):
    path = case / "checklist.json"
    checklist = json.loads(path.read_text(encoding="utf-8")) | {"approved": False}
    path.write_text(json.dumps(checklist), encoding="utf-8")
    with pytest.raises(skill.common.EvalError, match="not approved"):
        evaluate(monkeypatch, skill, case, FakeClient())


def test_a_checklist_quote_must_be_in_its_source(monkeypatch, skill, case):
    path = case / "checklist.json"
    checklist = json.loads(path.read_text(encoding="utf-8"))
    checklist["facts"][0]["quote"] = "The beta release is on January 16"
    path.write_text(json.dumps(checklist), encoding="utf-8")
    with pytest.raises(skill.common.EvalError, match="F1"):
        evaluate(monkeypatch, skill, case, FakeClient())
