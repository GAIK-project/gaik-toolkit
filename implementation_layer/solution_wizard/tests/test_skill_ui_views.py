"""SKILL.md tells the agent how the PoC's page is chosen, adapted and refused, what the
run writes for it, and that a person's decisions stay on the command line."""

from __future__ import annotations

from pathlib import Path

SKILL = (Path(__file__).resolve().parents[1] / "SKILL.md").read_text(encoding="utf-8")


def _page_paragraph() -> str:
    start = SKILL.index("**The PoC's browser page (`technical_spec.ui`).**")
    # One line: the file wraps its sentences anywhere.
    return " ".join(SKILL[start : SKILL.index("\n\n**", start + 10)].split())


def test_the_wizard_asks_before_it_writes_a_page():
    assert "technical_spec.ui.include" in SKILL
    assert "Do you also want a simple browser page" in SKILL
    # Round 2's technical fields and the technical_spec list both name it.
    round_two = SKILL[SKILL.index("**Round 2 — Technical") :][:2000]
    assert "ui.include" in round_two
    spec_list = SKILL[SKILL.index("**`technical_spec`**") :][:1500]
    assert "ui" in spec_list


def test_the_page_is_fixed_and_adapted_by_settings_only():
    paragraph = _page_paragraph()
    assert "write no front-end code" in paragraph
    for key in (
        "title",
        "intro",
        "labels",
        "field_order",
        "hidden_fields",
        "question_label",
        "downloads",
    ):
        assert f"`{key}`" in paragraph, key
    assert "technical_spec.ui.settings" in paragraph
    assert "technical_spec.ui.view" in paragraph


def test_a_value_besides_the_files_comes_from_the_text_field():
    paragraph = _page_paragraph()
    # A client account, a period: typed on the page, read by the run from input.txt.
    assert "sample_input/input.txt" in paragraph
    assert "`text` in `technical_spec.input_types`" in paragraph


def test_a_bigger_ui_is_refused_and_recorded():
    paragraph = _page_paragraph()
    assert "technical_spec.ui.out_of_scope" in paragraph
    assert "Assumption" in paragraph
    # Only an interface is refused there; other scope limits are assumptions.
    assert "`out_of_scope` is about the interface only" in paragraph


def test_human_decisions_stay_on_the_command_line():
    paragraph = _page_paragraph()
    # The page shows results; it takes no decisions and keeps no state between runs.
    assert "takes no decisions" in paragraph
    assert "command line" in paragraph
    assert "exits 0" in paragraph
    for gone in ("POC_STATE_DIR", "decision_id", "review module"):
        assert gone not in paragraph, gone


def test_the_trace_file_is_required_when_the_page_shows_sources():
    paragraph = _page_paragraph()
    assert "_source_trace.json" in paragraph
    assert "package check" in paragraph


def test_the_output_names_the_views_read_are_named():
    paragraph = _page_paragraph()
    for name in ("report.md", "sources.json", "citations", "_result.json", "_source_trace.json"):
        assert name in paragraph, name
