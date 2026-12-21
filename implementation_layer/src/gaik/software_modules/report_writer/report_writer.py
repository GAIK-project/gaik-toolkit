"""Write a report from a report spec in three inspectable stages, or in one call.

This module implements ReportWriter: SourceNormalizer, KnowledgeCurator and
ReportSynthesizer run in turn, and each stage saves its result as plain files in a
workspace folder that the next stage reads. A person can edit those files and rerun
only the later stages.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from gaik.observability import component_scope, module_span
from gaik.software_components.draft_reviewer import DraftReviewer
from gaik.software_components.input_limits import InputLimits
from gaik.software_components.knowledge_curator import KnowledgeCurator
from gaik.software_components.knowledge_curator.models import KnowledgeBase
from gaik.software_components.llm import create_llm_client
from gaik.software_components.llm.base import add_usage
from gaik.software_components.report_synthesizer import (
    Report,
    ReportSection,
    ReportSynthesizer,
)
from gaik.software_components.source_material import (
    SourceMaterial,
    with_source_material_instruction,
)
from gaik.software_components.source_normalizer import NormalizedSources, SourceNormalizer

from .prompts import (
    build_proofread_instructions,
    build_proofread_reference,
    build_single_call_prompt,
    single_call_system_prompt,
)
from .spec import ReportSpec

Progress = Callable[[str], None] | None


def _workspace(workspace: str | Path) -> Path:
    path = Path(workspace)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _clear(folder: Path) -> None:
    """Delete a stage folder, so no file of an earlier run survives the new result."""
    if folder.exists():
        shutil.rmtree(folder)


def _sample_text(spec: ReportSpec, workspace: Path) -> str | None:
    """The sample report that ``normalize`` wrote, or None if the spec has none."""
    if spec.sample_report is None:
        return None
    return (workspace / "sample_report.md").read_text(encoding="utf-8-sig")


def _split_sections(answer: str, spec: ReportSpec) -> list[ReportSection]:
    """Split a single-call answer into one section per spec section, in spec order."""
    return _split_markdown_sections(
        answer,
        title=spec.title,
        expected=[(s.id, s.title) for s in spec.sections],
        label="single-call answer",
    )


def _split_markdown_sections(
    markdown: str,
    *,
    title: str,
    expected: list[tuple[str, str]],
    label: str,
) -> list[ReportSection]:
    """Split assembled Markdown into one ``ReportSection`` per ``(id, title)`` pair."""
    head, *blocks = re.split(r"^## ", markdown.strip(), flags=re.MULTILINE)
    expected_titles = [section_title for _, section_title in expected]
    found = [block.partition("\n")[0].strip() for block in blocks]
    if found != expected_titles:
        raise ValueError(
            f"The {label} must have one '## <title>' heading per section, in "
            f"spec order. Expected {expected_titles}, found {found}"
        )
    if head.strip() != f"# {title}":
        raise ValueError(
            f"The {label} must start with '# {title}' and have nothing "
            f"else before the first section, found {head.strip()!r}"
        )
    sections = []
    for (section_id, section_title), block in zip(expected, blocks, strict=True):
        text = block.partition("\n")[2].strip()
        if not text:
            raise ValueError(f"The {label} has an empty section {section_title!r}")
        sections.append(ReportSection(id=section_id, title=section_title, text=text))
    return sections


class ReportWriter:
    """Run the CURACT stages of a report spec in a workspace folder.

    ``normalize`` writes ``normalized/`` (and ``sample_report.md``), ``curate`` reads it
    and writes ``knowledge/``, ``synthesize`` reads that and writes ``report/``. Each
    stage replaces its own folder and reads only files, so a stage can be rerun after
    its input files were edited by hand.
    """

    def __init__(self, config: dict, *, limits: InputLimits | None = None):
        """
        Args:
            config: LLM config from `get_llm_config()`. The spec's `models` override its
                model per step, and its `settings` set how each stage runs.
            limits: Input limits for the sources and the sample report, passed to the
                `SourceNormalizer` in `normalize`; `None` keeps its defaults
                (`InputLimits.local_parsing()`). A file over one raises
                `InputLimitError` before any file is converted.
        """
        self.config = config
        self.limits = limits

    @module_span("ReportWriter", "normalize")
    def normalize(
        self, spec: ReportSpec, workspace: str | Path, *, progress_callback: Progress = None
    ) -> NormalizedSources:
        """Stage 1: convert the sources to ``normalized/`` and the sample report to
        ``sample_report.md``; without a sample report, a stale ``sample_report.md`` is removed.

        The returned sources carry the usage of the sources and the sample report.
        """
        workspace = _workspace(workspace)
        normalizer = SourceNormalizer(
            self.config,
            vision_model=spec.models.vision,
            transcription_model=spec.models.transcription,
            language=spec.settings.transcription_language,
            limits=self.limits,
        )
        sources = normalizer.normalize(spec.sources, progress_callback=progress_callback)
        sample = workspace / "sample_report.md"
        if spec.sample_report is None:
            sample.unlink(missing_ok=True)
        else:
            sample.write_text(normalizer.to_markdown(spec.sample_report), encoding="utf-8")
        _clear(workspace / "normalized")
        sources.save(workspace / "normalized")
        sources.usage = normalizer.usage.snapshot()
        return sources

    @module_span("ReportWriter", "curate")
    def curate(
        self, spec: ReportSpec, workspace: str | Path, *, progress_callback: Progress = None
    ) -> KnowledgeBase:
        """Stage 2: curate ``normalized/`` into one ``knowledge/<section_id>.json`` per section."""
        workspace = _workspace(workspace)
        sources = NormalizedSources.load(workspace / "normalized")
        knowledge = KnowledgeCurator(
            self.config,
            spec.models.curator,
            max_workers=spec.settings.curator_workers,
            chat_options=spec.settings.curator.chat_kwargs(),
        ).curate(
            sources,
            spec.sections,
            instructions=spec.instructions,
            source_precedence=spec.source_precedence,
            progress_callback=progress_callback,
        )
        _clear(workspace / "knowledge")
        knowledge.save(workspace / "knowledge")
        return knowledge

    @module_span("ReportWriter", "synthesize")
    def synthesize(
        self, spec: ReportSpec, workspace: str | Path, *, progress_callback: Progress = None
    ) -> Report:
        """Stage 3: write and review the report from ``knowledge/`` into ``report/``.

        The returned report carries the token usage of the writer and reviewer calls.
        """
        workspace = _workspace(workspace)
        knowledge = KnowledgeBase.load(workspace / "knowledge")
        settings = spec.settings
        synthesizer = ReportSynthesizer(
            self.config,
            spec.models.writer,
            reviewer_model=spec.models.reviewer,
            strict_review=settings.strict_review,
            review_attempts=settings.review_attempts,
            writer_options=settings.writer.chat_kwargs(),
            reviewer_options=settings.reviewer.chat_kwargs(),
            citations=settings.citations,
        )
        report = synthesizer.synthesize(
            knowledge,
            spec.sections,
            title=spec.title,
            language=spec.language,
            instructions=spec.instructions,
            sample_report=_sample_text(spec, workspace),
            progress_callback=progress_callback,
        )
        report.save(workspace / "report", docx=settings.docx)
        (workspace / "report" / "proofread_log.json").unlink(missing_ok=True)
        return report

    @module_span("ReportWriter", "proofread")
    def proofread(
        self,
        spec: ReportSpec,
        workspace: str | Path,
        *,
        instructions: str | None = None,
        strict: bool = False,
        progress_callback: Progress = None,
    ) -> Report:
        """Stage 4 (optional): proofread and harmonize the assembled full report via surgical
        search-and-replace edits, keeping ``report/sections/*.md``, ``report/report.md`` and
        ``report/report.docx`` in sync and recording edits in ``report/proofread_log.json``.

        Uses ``DraftReviewer`` with ``spec.models.reviewer``, ``spec.settings.reviewer`` and
        ``spec.settings.review_attempts``. ``instructions`` overrides the default
        proofreading checks while keeping the surgical-edit, factual-integrity and
        top-level-heading guardrails.
        """
        workspace = _workspace(workspace)
        folder = workspace / "report"
        report = Report.load(folder)
        expected = [(s.id, s.title) for s in report.sections]
        # The edited report is split back into its sections on its '## ' lines, so a
        # section whose own text has one cannot be proofread; say so before the model call.
        for section in report.sections:
            if re.search(r"^## ", section.text, flags=re.MULTILINE):
                raise ValueError(
                    f"Section {section.id!r} ({section.title!r}) has a line starting with "
                    "'## ' in its text, which only section headings may have. Make it a "
                    "'### ' subheading in report/sections/ and run proofread again."
                )
        sample_path = workspace / "sample_report.md"
        sample = (
            sample_path.read_text(encoding="utf-8-sig")
            if spec.sample_report is not None and sample_path.is_file()
            else None
        )
        if progress_callback:
            progress_callback("Proofreading full report")
        reviewer = DraftReviewer(
            self.config,
            spec.models.reviewer,
            max_attempts=spec.settings.review_attempts,
            chat_options=spec.settings.reviewer.chat_kwargs(),
        )
        result = reviewer.review(
            report.markdown,
            reference=build_proofread_reference(spec, sample),
            instructions=build_proofread_instructions(spec, instructions),
        )
        if strict and result.unresolved:
            raise RuntimeError(
                f"Full-report proofread: {len(result.unresolved)} edit(s) could not be "
                "applied (strict=True). Run again, or pass strict=False and inspect "
                "report/proofread_log.json."
            )
        try:
            sections = _split_markdown_sections(
                result.text,
                title=report.title,
                expected=expected,
                label="proofread report",
            )
        except ValueError as exc:
            raise RuntimeError(f"Proofread edit altered top-level report structure: {exc}") from exc

        updated = Report(
            title=report.title,
            sections=sections,
            review_log=report.review_log,
            usage=reviewer.client.usage.snapshot(),
        )
        updated.save(folder, docx=spec.settings.docx)
        (folder / "proofread_log.json").write_text(
            json.dumps(
                {
                    "applied": [e.model_dump() for e in result.applied],
                    "unresolved": [e.model_dump() for e in result.unresolved],
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        if progress_callback:
            progress_callback(
                f"Finished proofreading: {len(result.applied)} edits applied, "
                f"{len(result.unresolved)} unresolved"
            )
        return updated

    def rebuild(self, spec: ReportSpec, workspace: str | Path) -> Report:
        """Rebuild ``report/report.md`` and, if the spec asks for it, ``report/report.docx``
        from the section files.

        No LLM call: this is how hand edits of ``report/sections/*.md`` reach the report.
        """
        folder = _workspace(workspace) / "report"
        report = Report.load(folder)
        report.save(folder, docx=spec.settings.docx)
        return report

    @module_span("ReportWriter")
    def run(
        self,
        spec: ReportSpec,
        workspace: str | Path,
        *,
        mode: Literal["curact", "single_call"] = "curact",
        proofread: bool = False,
        proofread_instructions: str | None = None,
        progress_callback: Progress = None,
    ) -> Report:
        """Run every stage: ``normalize``, ``curate``, ``synthesize`` and optionally
        ``proofread`` (when ``proofread=True`` in ``curact`` mode).

        ``mode="single_call"`` runs ``normalize`` and then writes the whole report in one
        writer call from every normalized source, into ``single_call/``. It is the
        curation-free baseline to compare the CURACT report against.
        """
        if mode not in ("curact", "single_call"):
            raise ValueError(f"Unknown mode {mode!r}; use 'curact' or 'single_call'")
        if mode == "single_call" and (proofread or proofread_instructions is not None):
            raise ValueError("proofread and proofread_instructions apply to mode='curact' only")
        sources = self.normalize(spec, workspace, progress_callback=progress_callback)
        if mode == "curact":
            self.curate(spec, workspace, progress_callback=progress_callback)
            report = self.synthesize(spec, workspace, progress_callback=progress_callback)
            if proofread:
                proofread_report = self.proofread(
                    spec,
                    workspace,
                    instructions=proofread_instructions,
                    progress_callback=progress_callback,
                )
                proofread_report.usage = add_usage(report.usage, proofread_report.usage)
                return proofread_report
            return report

        workspace = Path(workspace)
        if progress_callback:
            progress_callback("Writing the whole report in one call")
        config = {**self.config, "model": spec.models.writer} if spec.models.writer else self.config
        blocks = SourceMaterial()
        prompt = build_single_call_prompt(spec, sources, _sample_text(spec, workspace), blocks)
        system = with_source_material_instruction(
            single_call_system_prompt(spec.settings.citations)
        )
        with component_scope("ReportWriter"):  # the module's own call: no component makes it
            response = create_llm_client(config).chat(
                [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                **spec.settings.writer.chat_kwargs(),
            )
        report = Report(
            title=spec.title,
            sections=_split_sections(blocks.strip_echo(response.text), spec),
            review_log=[],
            usage=response.usage,
        )
        report.save(workspace / "single_call", docx=spec.settings.docx)
        return report
