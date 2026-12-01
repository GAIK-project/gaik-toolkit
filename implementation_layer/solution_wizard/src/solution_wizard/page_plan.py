"""Which page a PoC package gets, decided from its blueprint.

The package's page (``app.py`` and ``ui/``) is optional: the wizard asks the
user and writes it only on a yes (``technical_spec.ui.include: true``). The
page itself is the same code in every package; what differs is data in
``ui/solution.json``: which of three views shows the result (extraction,
synthesis, access), whether each value shows its source, and a few settings
(labels, hidden fields).

The view follows what the solution delivers first (a report, answers to
questions) and its components second, so a report workflow that retrieves
internally is still shown as a report. Each view shows one kind of result
(report.md, answers, a record), so a deliverable picks a view only when the
run writes that kind: a report needs a step that writes one, and an extraction
that also queries tables, a database or an index is still shown as its record.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from .blueprint import Blueprint

View = Literal["extraction", "synthesis", "access"]
VIEWS: tuple[str, ...] = ("extraction", "synthesis", "access")

PAGE_SETTINGS_KEYS = frozenset(
    {"title", "intro", "labels", "field_order", "hidden_fields", "question_label", "downloads"}
)
DOWNLOAD_SUFFIXES: tuple[str, ...] = (".pdf", ".docx", ".md", ".csv", ".json", ".txt", ".xlsx")

SYNTHESIS_COMPONENTS = frozenset(
    {"ReportWriter", "MultiSourceReportGenerator", "ReportSynthesizer", "KnowledgeCurator"}
)
EXTRACTION_COMPONENTS = frozenset(
    {
        "Extractor",
        "DataExtractor",
        "VisionExtractor",
        "DocumentsToStructuredData",
        "AudioToStructuredData",
        "FormUnderstander",
    }
)
ACCESS_COMPONENTS = frozenset(
    {"RAGWorkflow", "AnswerGenerator", "Retriever", "PostgresAgent", "TabularAgent"}
)
#: Components whose run writes answers to questions (query_result.json), not a report.
_ANSWERING_COMPONENTS = frozenset({"RAGWorkflow", "AnswerGenerator"})

_MAX_TITLE = 200
_MAX_INTRO = 1000
_MAX_LABEL = 200
_MAX_KEYS = 200
_MAX_KEY = 100
_MAX_REASON = 1000

_REPORT_OUTPUT = re.compile(r"report|summary|memo|brief", re.I)
_ANSWER_OUTPUT = re.compile(r"answer|chat|question", re.I)


class PagePlanError(ValueError):
    """``technical_spec.ui`` holds a value the page cannot take."""


@dataclass(frozen=True)
class PagePlan:
    include: bool
    view: View
    evidence: bool
    settings: dict[str, Any] = field(default_factory=dict)
    out_of_scope: str = ""


def _text(value: Any, limit: int, name: str) -> str:
    if not isinstance(value, str):
        raise PagePlanError(f"technical_spec.ui.settings.{name} must be text")
    if len(value) > limit:
        raise PagePlanError(f"technical_spec.ui.settings.{name} is longer than {limit} characters")
    return value


def _keys(value: Any, name: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(k, str) for k in value):
        raise PagePlanError(f"technical_spec.ui.settings.{name} must be a list of field names")
    if len(value) > _MAX_KEYS:
        raise PagePlanError(f"technical_spec.ui.settings.{name} names more than {_MAX_KEYS} fields")
    for key in value:
        if not key or len(key) > _MAX_KEY:
            raise PagePlanError(
                f"technical_spec.ui.settings.{name} has a field name that is empty "
                f"or longer than {_MAX_KEY} characters"
            )
    return list(value)


def _settings(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise PagePlanError("technical_spec.ui.settings must be an object")
    unknown = sorted(set(raw) - PAGE_SETTINGS_KEYS)
    if unknown:
        raise PagePlanError(
            f"technical_spec.ui.settings has keys the page does not know: {', '.join(unknown)}; "
            f"it takes {', '.join(sorted(PAGE_SETTINGS_KEYS))}"
        )
    settings: dict[str, Any] = {}
    if "title" in raw:
        settings["title"] = _text(raw["title"], _MAX_TITLE, "title")
    if "intro" in raw:
        settings["intro"] = _text(raw["intro"], _MAX_INTRO, "intro")
    if "question_label" in raw:
        settings["question_label"] = _text(raw["question_label"], _MAX_LABEL, "question_label")
    if "labels" in raw:
        labels = raw["labels"]
        if not isinstance(labels, dict) or len(labels) > _MAX_KEYS:
            raise PagePlanError(
                "technical_spec.ui.settings.labels must map at most "
                f"{_MAX_KEYS} field names to labels"
            )
        _keys(list(labels), "labels")
        settings["labels"] = {k: _text(v, _MAX_LABEL, f"labels.{k}") for k, v in labels.items()}
    for name in ("field_order", "hidden_fields"):
        if name in raw:
            settings[name] = _keys(raw[name], name)
    if "downloads" in raw:
        downloads = raw["downloads"]
        if not isinstance(downloads, list) or any(d not in DOWNLOAD_SUFFIXES for d in downloads):
            raise PagePlanError(
                f"technical_spec.ui.settings.downloads may name only {', '.join(DOWNLOAD_SUFFIXES)}"
            )
        settings["downloads"] = list(downloads)
    return settings


def _components(blueprint: Blueprint) -> set[str]:
    return {str(step.component) for step in blueprint.workflow.steps if step.component}


def _deliverable_view(blueprint: Blueprint) -> View | None:
    spec = blueprint.target_output_spec if isinstance(blueprint.target_output_spec, dict) else {}
    fields = spec.get("fields") if isinstance(spec.get("fields"), list) else []
    # A report's sections are objects ({"id", "title", "instructions"}), fields are names.
    if any(isinstance(f, dict) and (f.get("id") or f.get("title")) for f in fields):
        return "synthesis"
    output_types = blueprint.technical_spec.get("output_types")
    names = [str(t) for t in output_types] if isinstance(output_types, list) else []
    # The report view shows report.md. A report-writing step writes one, and so does a
    # pipeline the agent wires with its own report step; an extraction rendered as a PDF
    # report writes its record, and RAG answers with a summary write answers, so those
    # two are no report unless a report-writing step is there too.
    components = _components(blueprint)
    writes_other = not components & SYNTHESIS_COMPONENTS and bool(
        components & (EXTRACTION_COMPONENTS | _ANSWERING_COMPONENTS)
    )
    if not writes_other and any(_REPORT_OUTPUT.search(name) for name in names):
        return "synthesis"
    if any(_ANSWER_OUTPUT.search(name) for name in names):
        return "access"
    return None


def _component_view(blueprint: Blueprint, pattern: str) -> View:
    components = _components(blueprint)
    if pattern == "rag":
        return "access"
    if components & SYNTHESIS_COMPONENTS:
        return "synthesis"
    # The run writes the extracted record, also when a step queries tables, a database
    # or an index along the way; the question view would find no answer in it.
    if components & EXTRACTION_COMPONENTS:
        return "extraction"
    if components & ACCESS_COMPONENTS:
        return "access"
    return "extraction"


def _flag(raw: Any, auto: bool, name: str) -> bool:
    if raw is None or raw == "auto":
        return auto
    if isinstance(raw, bool):
        return raw
    raise PagePlanError(f'technical_spec.ui.{name} must be true, false or "auto"')


def page_plan(blueprint: Blueprint, pattern: str) -> PagePlan:
    """The page this blueprint's package gets; :class:`PagePlanError` on a bad setting."""
    ui = blueprint.technical_spec.get("ui")
    if ui is None:
        ui = {}
    if not isinstance(ui, dict):
        raise PagePlanError("technical_spec.ui must be an object")
    if ui.get("include") is not True:
        # No page: its settings, stale or not, have nothing to apply to.
        view = _deliverable_view(blueprint) or _component_view(blueprint, pattern)
        return PagePlan(include=False, view=view, evidence=False)

    view = ui.get("view", "auto")
    if view in (None, "auto"):
        view = _deliverable_view(blueprint) or _component_view(blueprint, pattern)
    elif view not in VIEWS:
        raise PagePlanError(
            f"technical_spec.ui.view {view!r} is not a page view; use one of {', '.join(VIEWS)}"
        )

    components = _components(blueprint)
    reason = ui.get("out_of_scope") or ""
    if not isinstance(reason, str):
        raise PagePlanError("technical_spec.ui.out_of_scope must be text")
    return PagePlan(
        include=ui.get("include") is True,
        view=view,
        evidence=_flag(ui.get("evidence"), "SourceTracing" in components, "evidence"),
        settings=_settings(ui.get("settings")),
        out_of_scope=reason[:_MAX_REASON],
    )
