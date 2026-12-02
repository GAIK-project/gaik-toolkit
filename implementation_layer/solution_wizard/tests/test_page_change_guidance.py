"""SKILL.md's page guidance matches what the scaffolder does.

A page change edits ``ui/solution.json`` only: generating the package again writes
``run_poc.py``, ``README.md`` and ``config.yaml`` anew over what the agent wired.
And the page's text field is promised only where the scaffolder writes one.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).parent))

from solution_wizard.blueprint import Blueprint  # noqa: E402
from solution_wizard.scaffolder import scaffold_poc  # noqa: E402
from test_hybrid_generic import _hybrid_blueprint  # noqa: E402

WIZARD_DIR = Path(__file__).parent.parent
EXAMPLES = WIZARD_DIR / "examples"
SKILL = (WIZARD_DIR / "SKILL.md").read_text(encoding="utf-8")
WIRED_FILES = ("run_poc.py", "README.md", "config.yaml")


def _page_paragraph() -> str:
    start = SKILL.index("**The PoC's browser page (`technical_spec.ui`).**")
    # One line: the file wraps its sentences anywhere.
    return " ".join(SKILL[start : SKILL.index("\n\n**", start + 10)].split())


def _with_text_and_page(data: dict) -> Blueprint:
    spec = data.setdefault("technical_spec", {})
    spec["input_types"] = [*spec.get("input_types", []), "text"]
    spec["ui"] = {"include": True}
    return Blueprint(**data)


def _example(name: str) -> Blueprint:
    return _with_text_and_page(json.loads((EXAMPLES / name).read_text(encoding="utf-8")))


def _input_kinds(poc_dir: Path) -> list[str]:
    solution = json.loads((poc_dir / "ui" / "solution.json").read_text(encoding="utf-8"))
    return [item["kind"] for item in solution["inputs"]]


def test_regenerating_the_package_overwrites_the_files_the_agent_wired(tmp_path):
    # Why the guidance must not send a page change through the scaffolder.
    blueprint = _example("document_extraction_blueprint.json")
    poc_dir = Path(scaffold_poc(blueprint, tmp_path)["poc_dir"])
    for name in WIRED_FILES:
        path = poc_dir / name
        path.write_text(
            path.read_text(encoding="utf-8") + "\n# wired by the agent\n", encoding="utf-8"
        )
    scaffold_poc(blueprint, tmp_path)
    for name in WIRED_FILES:
        assert "# wired by the agent" not in (poc_dir / name).read_text(encoding="utf-8"), name


def test_a_page_change_edits_solution_json_and_does_not_regenerate_the_package():
    paragraph = _page_paragraph()
    assert "generate the package again so `ui/solution.json` matches" not in paragraph
    assert "edit `ui/solution.json`" in paragraph
    assert "Do not generate the whole package again only to bring the page up to date" in (
        paragraph
    )
    # A step change follows the change table, so the two rules do not pull apart.
    assert "change the code as the change table in Gate 3 says" in paragraph
    # The same rule as Gate 3's.
    assert "regenerate only the affected files" in paragraph
    assert "do not re-scaffold everything from scratch" in SKILL


@pytest.mark.parametrize(
    "example",
    [
        "incident_reporting_blueprint.json",
        "document_extraction_blueprint.json",
        "rag_workflow_blueprint.json",
    ],
)
def test_template_packages_get_no_text_field_and_the_guidance_says_so(tmp_path, example):
    poc_dir = Path(scaffold_poc(_example(example), tmp_path)["poc_dir"])
    assert "text" not in _input_kinds(poc_dir)
    paragraph = _page_paragraph()
    assert "The audio, document and RAG packages and the access view have no text field" in (
        paragraph
    )
    assert "`config.yaml` or a command-line argument" in paragraph


def test_a_package_the_agent_wires_gets_the_promised_text_field(tmp_path):
    poc_dir = Path(
        scaffold_poc(_with_text_and_page(_hybrid_blueprint().model_dump()), tmp_path)["poc_dir"]
    )
    assert "text" in _input_kinds(poc_dir)
    paragraph = _page_paragraph()
    assert "`template_wired=False`" in paragraph
    assert "`text` in `technical_spec.input_types`" in paragraph


def test_the_access_view_asks_a_question_and_takes_text_only_as_files(tmp_path):
    data = _hybrid_blueprint().model_dump()
    blueprint = _with_text_and_page(data)
    blueprint.technical_spec["ui"]["view"] = "access"
    poc_dir = Path(scaffold_poc(blueprint, tmp_path)["poc_dir"])
    solution = json.loads((poc_dir / "ui" / "solution.json").read_text(encoding="utf-8"))
    # The question box takes the typed text field's place (the page's takesText() is false
    # when it asks a question); a text input stays only as the .txt and .md files it reads.
    assert solution["asks_question"] is True
    labels = [item["label"] for item in solution["inputs"] if item["kind"] == "text"]
    assert labels == ["A text file"]
