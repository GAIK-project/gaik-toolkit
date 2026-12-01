"""Which page a PoC package gets, decided from its blueprint (page_plan)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from solution_wizard.blueprint import Blueprint  # noqa: E402
from solution_wizard.page_plan import PagePlanError, page_plan  # noqa: E402

EXAMPLES = Path(__file__).parent.parent / "examples"


def _blueprint(
    components: list[str] = ("DocumentsToStructuredData",),
    *,
    ui: dict | None = None,
    output_types: list[str] | None = None,
    sections: bool = False,
    review: bool = False,
    page: bool = True,
) -> Blueprint:
    data = json.loads((EXAMPLES / "document_extraction_blueprint.json").read_text(encoding="utf-8"))
    steps = [{"id": "upload", "name": "Upload", "type": "user_task", "outputs": ["doc"]}]
    for i, component in enumerate(components):
        steps.append(
            {
                "id": f"s{i}",
                "name": f"Step {i}",
                "type": "automated_task",
                "component": component,
                "inputs": ["doc"],
                "outputs": [f"out{i}"],
                "depends_on": [steps[-1]["id"]],
            }
        )
    if review:
        steps.append(
            {
                "id": "review",
                "name": "Review",
                "type": "human_review",
                "inputs": ["out0"],
                "depends_on": [steps[-1]["id"]],
            }
        )
    data["workflow"]["steps"] = steps
    spec = data.setdefault("technical_spec", {})
    if page and (ui is None or "include" not in ui):
        # The user said yes to the page unless a test says otherwise.
        ui = {"include": True, **(ui or {})}
    if ui is not None:
        spec["ui"] = ui
    if output_types is not None:
        spec["output_types"] = output_types
    if sections:
        data["target_output_spec"] = {
            "fields": [{"id": "summary", "title": "Summary", "instructions": "Sum up."}]
        }
    return Blueprint(**data)


def test_a_blueprint_without_ui_settings_gets_defaults():
    plan = page_plan(_blueprint(page=False), "document_to_structured")
    assert plan.include is False
    assert plan.settings == {}
    assert plan.out_of_scope == ""


@pytest.mark.parametrize(
    ("value", "expected"),
    [(True, True), (False, False), ("yes", False), (1, False), (None, False)],
)
def test_the_page_is_included_only_on_an_explicit_yes(value, expected):
    assert page_plan(_blueprint(ui={"include": value}), "_generic").include is expected


@pytest.mark.parametrize(
    ("components", "kwargs", "view"),
    [
        (["Retriever", "AnswerGenerator", "ReportWriter"], {"sections": True}, "synthesis"),
        (["RAGWorkflow", "ReportWriter"], {"output_types": ["answers", "PDF report"]}, "synthesis"),
        (["Extractor"], {"output_types": ["answers to questions"]}, "access"),
    ],
)
def test_the_view_follows_the_deliverable_first(components, kwargs, view):
    assert page_plan(_blueprint(components, **kwargs), "_generic").view == view


@pytest.mark.parametrize(
    ("components", "pattern", "view"),
    [
        (["Extractor"], "document_to_structured", "extraction"),
        (["ReportWriter"], "_generic", "synthesis"),
        (["RAGWorkflow"], "rag", "access"),
        (["Retriever", "MultiSourceReportGenerator"], "_generic", "synthesis"),
    ],
)
def test_components_decide_when_the_deliverable_does_not(components, pattern, view):
    assert page_plan(_blueprint(components), pattern).view == view


@pytest.mark.parametrize("output_type", ["PDF report", "incident summary"])
def test_an_extraction_with_a_report_output_stays_an_extraction(output_type):
    # Review finding 4: the report view shows only report.md, which an extraction lacks.
    plan = page_plan(_blueprint(["Extractor"], output_types=[output_type]), "_generic")
    assert plan.view == "extraction"


@pytest.mark.parametrize("pattern", ["rag", "_generic"])
@pytest.mark.parametrize(
    "output_types", [["answer", "summary"], ["answer", "report"], ["PDF report"]]
)
def test_rag_with_a_report_or_summary_output_keeps_the_question_view(pattern, output_types):
    # The RAG run writes answers (query_result.json), no report.md for the report view.
    plan = page_plan(_blueprint(["RAGWorkflow"], output_types=output_types), pattern)
    assert plan.view == "access"


@pytest.mark.parametrize(
    ("components", "output_types"),
    [
        (["TabularAgent", "DraftReviewer"], ["monthly sales report", "pdf"]),
        (["PostgresAgent"], ["weekly report"]),
        (["Transcriber", "TranscriptEnhancer"], ["meeting summary"]),
        (["DocumentClassifier"], ["classification report"]),
        ([], ["weekly report"]),
    ],
)
def test_a_report_the_agent_wires_without_a_report_component_keeps_the_report_view(
    components, output_types
):
    # A wired pipeline often writes its report in its own step: report.md is its result.
    plan = page_plan(_blueprint(components, output_types=output_types), "_generic")
    assert plan.view == "synthesis"


def test_rag_with_a_report_writing_step_is_shown_as_its_report():
    plan = page_plan(
        _blueprint(["RAGWorkflow", "ReportWriter"], output_types=["answer", "report"]), "rag"
    )
    assert plan.view == "synthesis"


@pytest.mark.parametrize("pattern", ["document_to_structured", "_generic"])
@pytest.mark.parametrize("querying", ["TabularAgent", "Retriever", "PostgresAgent"])
def test_an_extraction_that_also_queries_data_keeps_the_extraction_view(pattern, querying):
    # The run writes the extracted record, in which the question view finds no answer.
    plan = page_plan(_blueprint(["Extractor", querying], output_types=["structured_json"]), pattern)
    assert plan.view == "extraction"


def test_a_no_ignores_stale_page_settings():
    # Review finding 7: a "no" blueprint with an old ui.view still generates.
    plan = page_plan(_blueprint(ui={"include": False, "view": "dashboard"}), "_generic")
    assert plan.include is False


def test_an_explicit_view_wins():
    plan = page_plan(_blueprint(["Extractor"], ui={"view": "synthesis"}), "_generic")
    assert plan.view == "synthesis"


def test_an_unknown_view_is_refused():
    with pytest.raises(PagePlanError, match="dashboard"):
        page_plan(_blueprint(ui={"view": "dashboard"}), "_generic")


def test_evidence_is_on_when_a_step_traces_sources():
    assert page_plan(_blueprint(["Extractor", "SourceTracing"]), "_generic").evidence is True
    assert page_plan(_blueprint(["Extractor"]), "_generic").evidence is False


def test_unknown_settings_keys_are_refused():
    with pytest.raises(PagePlanError, match="colour"):
        page_plan(_blueprint(ui={"settings": {"colour": "red"}}), "_generic")


@pytest.mark.parametrize(
    "settings",
    [
        {"title": "x" * 201},
        {"intro": "x" * 1001},
        {"labels": {"due_date": "x" * 201}},
        {"question_label": "x" * 201},
        {"downloads": [".exe"]},
        {"hidden_fields": [f"f{i}" for i in range(201)]},
        {"field_order": ["x" * 101]},
    ],
)
def test_settings_values_are_bounded(settings):
    with pytest.raises(PagePlanError):
        page_plan(_blueprint(ui={"settings": settings}), "_generic")


def test_valid_settings_are_kept():
    settings = {
        "title": "Invoices",
        "labels": {"due_date": "Due"},
        "hidden_fields": ["reference"],
        "downloads": [".pdf", ".csv"],
    }
    assert page_plan(_blueprint(ui={"settings": settings}), "_generic").settings == settings


def test_out_of_scope_keeps_the_view():
    plan = page_plan(
        _blueprint(review=True, ui={"out_of_scope": "multi-user dashboard"}),
        "document_to_structured",
    )
    assert plan.out_of_scope == "multi-user dashboard"
    assert plan.view == "extraction"
