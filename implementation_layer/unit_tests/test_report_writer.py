"""Offline tests of the ReportWriter module.

The stage components and the LLM client are replaced in the ``report_writer`` module
namespace with fakes that record their constructor arguments and calls. Pandoc is faked
by copying the Markdown, except in the one test that needs the real binary.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import gaik.software_modules.report_writer.report_writer as rw
import pypandoc
import pytest
from gaik.software_components.draft_reviewer.models import Edit, ReviewResult
from gaik.software_components.knowledge_curator.models import SectionKnowledge
from gaik.software_components.llm import ChatResponse
from gaik.software_components.llm.base import UsageCounter
from gaik.software_components.report_synthesizer.models import ReportSection, ReviewEntry
from gaik.software_components.source_normalizer.models import NormalizedSource
from gaik.software_modules.report_writer import (
    DEFAULT_PROOFREAD_INSTRUCTIONS,
    KnowledgeBase,
    ModelSettings,
    NormalizedSources,
    Report,
    ReportSpec,
    ReportWriter,
    RunSettings,
    SectionSpec,
    SourcePathError,
    StepOptions,
)

CONFIG = {"provider": "openai", "model": "base-model"}
SAMPLE_TEXT = "# Sample\n\nSample from sample.docx."
SINGLE_CALL_ANSWER = (
    "# Condition assessment\n\n## Roof\n\nThe roof is old.\n\n### Attic\n\nDry.\n\n"
    "## Summary\n\nFine overall.\n"
)


def make_spec(tmp_path: Path, *, sample_report: bool = True) -> ReportSpec:
    return ReportSpec(
        title="Condition assessment",
        language="Finnish",
        sections=[
            SectionSpec(
                id="roof", title="Roof", instructions="Describe the roof.", required_items=["age"]
            ),
            SectionSpec(id="summary", title="Summary", depends_on=["roof"]),
        ],
        instructions="Site notes outrank documents.",
        sources={
            "primary": [tmp_path / "inputs" / "notes.txt"],
            "secondary": [tmp_path / "inputs" / "old_report.pdf"],
        },
        sample_report=tmp_path / "sample.docx" if sample_report else None,
        models=ModelSettings(
            vision="vision-m",
            transcription="stt-m",
            curator="cur-m",
            writer="wr-m",
            reviewer="rev-m",
        ),
    )


def fake_pandoc(source, to, outputfile, **kwargs):
    shutil.copyfile(source, outputfile)


@pytest.fixture
def rec(monkeypatch):
    """Replace the components, the LLM client and Pandoc with recording fakes."""
    rec = SimpleNamespace(calls=[], answer=SINGLE_CALL_ANSWER)
    rec.names = lambda: [name for name, _ in rec.calls]
    rec.args = lambda name: next(args for n, args in rec.calls if n == name)

    def log(name, **kwargs):
        rec.calls.append((name, kwargs))

    class FakeNormalizer:
        def __init__(self, config, **kwargs):
            log("SourceNormalizer", config=config, **kwargs)
            self.usage = UsageCounter()

        def normalize(self, sources, *, progress_callback=None):
            log("normalize", sources=sources)
            self.usage.add({"prompt_tokens": 3})
            items = [(c, Path(p)) for c, paths in sources.items() for p in paths]
            return NormalizedSources(
                sources=[
                    NormalizedSource(
                        id=f"{i:02d}_{p.stem}",
                        file=p.name,
                        source_class=c,
                        source_type="text",
                        tool="fake",
                        text=f"Text of {p.name}.",
                    )
                    for i, (c, p) in enumerate(items, start=1)
                ]
            )

        def to_markdown(self, path):
            log("to_markdown", path=path)
            self.usage.add({"prompt_tokens": 2})
            return SAMPLE_TEXT

    class FakeCurator:
        def __init__(self, config, model=None, **kwargs):
            log("KnowledgeCurator", config=config, model=model, **kwargs)

        def curate(
            self,
            sources,
            sections,
            *,
            instructions="",
            source_precedence=None,
            progress_callback=None,
        ):
            log(
                "curate",
                sources=sources,
                sections=sections,
                instructions=instructions,
                source_precedence=source_precedence,
            )
            return KnowledgeBase(
                sections=[
                    SectionKnowledge(
                        section_id=s.id, units=[], missing=s.required_items, conflicts=[]
                    )
                    for s in sections
                    if not s.derived
                ]
            )

    class FakeSynthesizer:
        def __init__(self, config, model=None, **kwargs):
            log("ReportSynthesizer", config=config, model=model, **kwargs)

        def synthesize(self, knowledge, sections, **kwargs):
            log("synthesize", knowledge=knowledge, sections=sections, **kwargs)
            return Report(
                title=kwargs["title"],
                sections=[
                    ReportSection(id=s.id, title=s.title, text=f"Body of {s.id}.") for s in sections
                ],
                review_log=[],
                usage={"total_tokens": 7},
            )

    class FakeClient:
        def __init__(self, config):
            log("create_llm_client", config=config)

        def chat(self, messages, **kwargs):
            log("chat", messages=messages, **kwargs)
            return ChatResponse(
                text=rec.answer, model="fake", provider="fake", usage={"total_tokens": 5}
            )

    class FakeDraftReviewer:
        def __init__(self, config, model=None, **kwargs):
            log("DraftReviewer", config=config, model=model, **kwargs)
            self.client = SimpleNamespace(usage=UsageCounter())

        def review(self, draft, *, reference, instructions=""):
            log("proofread_review", draft=draft, reference=reference, instructions=instructions)
            self.client.usage.add({"total_tokens": 11})
            if rec.proofread_result is not None:
                return rec.proofread_result
            return ReviewResult(
                text=draft.replace("Body of roof.", "Polished body of roof."),
                applied=[
                    Edit(
                        search="Body of roof.",
                        replace="Polished body of roof.",
                        reason="Fix phrasing.",
                    )
                ],
                unresolved=[],
            )

    rec.proofread_result = None
    monkeypatch.setattr(rw, "SourceNormalizer", FakeNormalizer)
    monkeypatch.setattr(rw, "KnowledgeCurator", FakeCurator)
    monkeypatch.setattr(rw, "ReportSynthesizer", FakeSynthesizer)
    monkeypatch.setattr(rw, "DraftReviewer", FakeDraftReviewer)
    monkeypatch.setattr(rw, "create_llm_client", FakeClient)
    monkeypatch.setattr(pypandoc, "convert_file", fake_pandoc)
    return rec


# ---------------------------------------------------------------------------
# Spec
# ---------------------------------------------------------------------------


def test_spec_round_trip(tmp_path):
    spec = make_spec(tmp_path)
    path = spec.save(tmp_path / "report_spec.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["sources"] == {
        "primary": ["inputs/notes.txt"],
        "secondary": ["inputs/old_report.pdf"],
    }
    assert data["sample_report"] == "sample.docx"

    loaded = ReportSpec.load(path)
    root = tmp_path.resolve()
    assert loaded.sources == {
        "primary": [root / "inputs" / "notes.txt"],
        "secondary": [root / "inputs" / "old_report.pdf"],
    }
    assert loaded.sample_report == root / "sample.docx"
    assert loaded.sections == spec.sections
    assert loaded.models == spec.models

    data["models"]["api_key"] = "secret"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="api_key"):
        ReportSpec.load(path)


def _write_spec(folder: Path, sources: list[str], sample: str | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    data = json.loads(make_spec(folder).model_dump_json())
    data["sources"] = {"primary": sources}
    data["sample_report"] = sample
    path = folder / "report_spec.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_spec_load_reads_sources_in_nested_folders(tmp_path):
    path = _write_spec(tmp_path, ["inputs/site/day1/notes.txt"], "templates/old/sample.docx")

    spec = ReportSpec.load(path)

    root = tmp_path.resolve()
    assert spec.sources == {"primary": [root / "inputs" / "site" / "day1" / "notes.txt"]}
    assert spec.sample_report == root / "templates" / "old" / "sample.docx"


@pytest.mark.parametrize(
    ("sources", "sample", "message"),
    [
        (["/etc/hosts"], None, "absolute path"),
        (["inputs/notes.txt"], "/etc/hosts", "absolute path"),
        (["../secret.txt"], None, "outside the folder"),
        (["inputs/../../secret.txt"], None, "outside the folder"),
        (["inputs/notes.txt"], "../secret.docx", "outside the folder"),
    ],
)
def test_spec_load_refuses_a_path_outside_the_spec_folder(tmp_path, sources, sample, message):
    path = _write_spec(tmp_path / "project", sources, sample)

    with pytest.raises(SourcePathError, match=message):
        ReportSpec.load(path)


def test_spec_load_refuses_a_source_linked_out_of_the_spec_folder(tmp_path, symlink):
    (tmp_path / "secret.txt").write_text("Outside the folder.", encoding="utf-8")
    path = _write_spec(tmp_path / "project", ["inputs/notes.txt"])
    (tmp_path / "project" / "inputs").mkdir()
    symlink(tmp_path / "project" / "inputs" / "notes.txt", tmp_path / "secret.txt")

    with pytest.raises(SourcePathError, match="outside the folder"):
        ReportSpec.load(path)


def test_spec_load_with_a_wider_root_reads_files_beside_the_spec_folder(tmp_path):
    path = _write_spec(tmp_path / "runs" / "one", ["../../inputs/notes.txt"])

    with pytest.raises(SourcePathError):
        ReportSpec.load(path)
    spec = ReportSpec.load(path, root=tmp_path)

    assert spec.sources["primary"][0].resolve() == (tmp_path / "inputs" / "notes.txt").resolve()
    with pytest.raises(SourcePathError):
        ReportSpec.load(path, root=tmp_path / "runs")


def test_spec_save_keeps_a_linked_source_by_its_own_name(tmp_path, symlink):
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "budget.csv").write_text("a,b\n", encoding="utf-8")
    path = _write_spec(tmp_path / "project", ["inputs/budget.csv"])
    (tmp_path / "project" / "inputs").mkdir()
    symlink(tmp_path / "project" / "inputs" / "budget.csv", tmp_path / "shared" / "budget.csv")

    spec = ReportSpec.load(path, root=tmp_path)
    spec.save(path)

    assert json.loads(path.read_text(encoding="utf-8"))["sources"] == {
        "primary": ["inputs/budget.csv"]
    }


def test_spec_without_sources_raises(tmp_path):
    data = make_spec(tmp_path).model_dump()
    data["sources"] = {"primary": []}
    with pytest.raises(ValueError, match="no sources"):
        ReportSpec.model_validate(data)


# ---------------------------------------------------------------------------
# Stages
# ---------------------------------------------------------------------------


def test_normalize(tmp_path, rec):
    spec = make_spec(tmp_path)
    workspace = tmp_path / "workspace"
    (workspace / "normalized").mkdir(parents=True)
    (workspace / "normalized" / "stale.md").write_text("old", encoding="utf-8")

    sources = ReportWriter(CONFIG).normalize(spec, workspace)

    assert rec.args("SourceNormalizer") == {
        "config": CONFIG,
        "vision_model": "vision-m",
        "transcription_model": "stt-m",
        "language": "auto",
        "limits": None,  # the normalizer's own defaults
    }
    assert sources.usage == {"prompt_tokens": 5}  # the sources and the sample report
    assert rec.args("normalize")["sources"] == spec.sources
    assert rec.args("to_markdown")["path"] == spec.sample_report
    assert sorted(p.name for p in (workspace / "normalized").iterdir()) == [
        "01_notes.md",
        "02_old_report.md",
        "sources.json",
    ]
    assert NormalizedSources.load(workspace / "normalized") == sources.model_copy(
        update={"usage": {}}
    )
    assert (workspace / "sample_report.md").read_text(encoding="utf-8") == SAMPLE_TEXT

    ReportWriter(CONFIG).normalize(make_spec(tmp_path, sample_report=False), workspace)
    assert not (workspace / "sample_report.md").exists()


def test_curate(tmp_path, rec):
    spec = make_spec(tmp_path)
    workspace = tmp_path / "workspace"
    writer = ReportWriter(CONFIG)
    writer.normalize(spec, workspace)
    (workspace / "knowledge").mkdir()
    (workspace / "knowledge" / "removed_section.json").write_text("{}", encoding="utf-8")

    knowledge = writer.curate(spec, workspace)

    assert rec.args("KnowledgeCurator") == {
        "config": CONFIG,
        "model": "cur-m",
        "max_workers": 4,
        "chat_options": {},
    }
    args = rec.args("curate")
    assert args["sources"] == NormalizedSources.load(workspace / "normalized")
    assert args["sections"] == spec.sections
    assert args["instructions"] == "Site notes outrank documents."
    assert args["source_precedence"] == []
    assert [p.name for p in (workspace / "knowledge").iterdir()] == ["roof.json"]
    assert KnowledgeBase.load(workspace / "knowledge") == knowledge


def test_synthesize(tmp_path, rec):
    spec = make_spec(tmp_path)
    spec.settings = RunSettings(
        strict_review=True,
        review_attempts=2,
        writer=StepOptions(reasoning_effort="high"),
        reviewer=StepOptions(temperature=0.2),
    )
    workspace = tmp_path / "workspace"
    writer = ReportWriter(CONFIG)
    writer.normalize(spec, workspace)
    writer.curate(spec, workspace)

    report = writer.synthesize(spec, workspace, progress_callback=print)

    assert rec.args("ReportSynthesizer") == {
        "config": CONFIG,
        "model": "wr-m",
        "reviewer_model": "rev-m",
        "strict_review": True,
        "review_attempts": 2,
        "writer_options": {"reasoning_effort": "high"},
        "reviewer_options": {"temperature": 0.2},
        "citations": True,
    }
    assert rec.args("synthesize") == {
        "knowledge": KnowledgeBase.load(workspace / "knowledge"),
        "sections": spec.sections,
        "title": "Condition assessment",
        "language": "Finnish",
        "instructions": "Site notes outrank documents.",
        "sample_report": SAMPLE_TEXT,
        "progress_callback": print,
    }
    assert report.usage == {"total_tokens": 7}
    assert (workspace / "report" / "report.md").read_text(encoding="utf-8") == report.markdown
    assert (workspace / "report" / "report.docx").is_file()
    assert Report.load(workspace / "report").sections == report.sections


def test_synthesize_resumes_from_edited_knowledge(tmp_path, rec):
    spec = make_spec(tmp_path)
    workspace = tmp_path / "workspace"
    ReportWriter(CONFIG).normalize(spec, workspace)
    ReportWriter(CONFIG).curate(spec, workspace)
    path = workspace / "knowledge" / "roof.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["missing"] = ["edited by hand"]
    path.write_text(json.dumps(data), encoding="utf-8")
    rec.calls.clear()

    ReportWriter(CONFIG).synthesize(spec, workspace)

    assert rec.names() == ["ReportSynthesizer", "synthesize"]
    assert rec.args("synthesize")["knowledge"].get("roof").missing == ["edited by hand"]


def test_synthesize_needs_the_normalized_sample_report(tmp_path, rec):
    spec = make_spec(tmp_path)
    workspace = tmp_path / "workspace"
    writer = ReportWriter(CONFIG)
    writer.normalize(spec, workspace)
    writer.curate(spec, workspace)
    (workspace / "sample_report.md").unlink()

    with pytest.raises(FileNotFoundError, match="sample_report.md"):
        writer.synthesize(spec, workspace)


def test_missing_stage_input_raises(tmp_path, rec):
    spec = make_spec(tmp_path)
    with pytest.raises(FileNotFoundError, match="sources.json"):
        ReportWriter(CONFIG).curate(spec, tmp_path / "empty")
    with pytest.raises(FileNotFoundError, match="knowledge"):
        ReportWriter(CONFIG).synthesize(spec, tmp_path / "empty")


def _save_and_edit_report(workspace: Path) -> None:
    Report(
        title="Condition assessment",
        sections=[ReportSection(id="roof", title="Roof", text="Old text.")],
        review_log=[],
    ).save(workspace / "report")
    section = workspace / "report" / "sections" / "01_roof.md"
    section.write_text(section.read_text(encoding="utf-8").replace("Old", "Edited"), "utf-8")


def test_rebuild(tmp_path, rec):
    workspace = tmp_path / "workspace"
    _save_and_edit_report(workspace)

    report = ReportWriter(CONFIG).rebuild(make_spec(tmp_path), workspace)

    assert report.sections[0].text == "Edited text."
    assert "Edited text." in (workspace / "report" / "report.md").read_text(encoding="utf-8")
    assert "Edited text." in (workspace / "report" / "report.docx").read_text(encoding="utf-8")
    assert rec.calls == []


def test_rebuild_without_docx_removes_the_old_docx(tmp_path, rec):
    workspace = tmp_path / "workspace"
    _save_and_edit_report(workspace)
    spec = make_spec(tmp_path)
    spec.settings.docx = False

    ReportWriter(CONFIG).rebuild(spec, workspace)

    assert "Edited text." in (workspace / "report" / "report.md").read_text(encoding="utf-8")
    assert not (workspace / "report" / "report.docx").exists()


@pytest.mark.skipif(shutil.which("pandoc") is None, reason="needs the Pandoc binary")
def test_rebuild_writes_docx_with_pandoc(tmp_path):
    workspace = tmp_path / "workspace"
    _save_and_edit_report(workspace)

    ReportWriter(CONFIG).rebuild(make_spec(tmp_path), workspace)

    docx_text = pypandoc.convert_file(str(workspace / "report" / "report.docx"), "plain")
    assert "Edited text." in docx_text
    assert "Old text." not in docx_text


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------


def test_run_curact(tmp_path, rec):
    report = ReportWriter(CONFIG).run(make_spec(tmp_path), tmp_path / "workspace")

    assert rec.names() == [
        "SourceNormalizer",
        "normalize",
        "to_markdown",
        "KnowledgeCurator",
        "curate",
        "ReportSynthesizer",
        "synthesize",
    ]
    assert Report.load(tmp_path / "workspace" / "report").sections == report.sections


def test_run_single_call(tmp_path, rec):
    spec = make_spec(tmp_path)
    spec.settings.writer = StepOptions(reasoning_effort="low")
    workspace = tmp_path / "workspace"

    report = ReportWriter(CONFIG).run(spec, workspace, mode="single_call")

    assert rec.names() == [
        "SourceNormalizer",
        "normalize",
        "to_markdown",
        "create_llm_client",
        "chat",
    ]
    assert rec.args("create_llm_client")["config"] == {**CONFIG, "model": "wr-m"}
    assert rec.args("chat")["reasoning_effort"] == "low"
    user = rec.args("chat")["messages"][1]["content"]
    # One JSON object per source before its block: the name cannot add a class of its own.
    assert re.search(
        r'\{"label": "notes\.txt", "class": "primary", "type": "text"\}\n'
        r'<source_material id="\w+" label="notes\.txt">\n'
        r'Text of notes\.txt\.\n</source_material id="\w+">',
        user,
    )
    assert re.search(
        r'\{"label": "old_report\.pdf", "class": "secondary", "type": "text"\}\n'
        r'<source_material id="\w+" label="old_report\.pdf">\nText of old_report\.pdf\.\n',
        user,
    )
    assert "Source notes.txt (class:" not in user
    for part in (
        SAMPLE_TEXT,
        "1. Heading: Roof\n   Content to cover: Describe the roof.\n   Required items:\n   - age",
        "Site notes outrank documents.",
        "Write the report in: Finnish",
    ):
        assert part in user
    assert [(s.id, s.title, s.text) for s in report.sections] == [
        ("roof", "Roof", "The roof is old.\n\n### Attic\n\nDry."),
        ("summary", "Summary", "Fine overall."),
    ]
    assert report.title == "Condition assessment"
    assert report.review_log == []
    assert report.usage == {"total_tokens": 5}
    saved = Report.load(workspace / "single_call")
    assert saved.sections == report.sections
    assert (workspace / "single_call" / "review_log.json").read_text(encoding="utf-8") == "[]"


@pytest.mark.parametrize(
    "answer",
    [
        "# Condition assessment\n\n## Roof\n\nA.\n",
        "# Condition assessment\n\n## Roof\n\nA.\n\n## Summary\n\nB.\n\n## Extra\n\nC.\n",
        "# Condition assessment\n\n## Summary\n\nB.\n\n## Roof\n\nA.\n",
        "# Condition assessment\n\n## Roof\n\nA.\n\n## Roof\n\nA.\n\n## Summary\n\nB.\n",
        "# Another title\n\n## Roof\n\nA.\n\n## Summary\n\nB.\n",
        "# Condition assessment\n\nIntro.\n\n## Roof\n\nA.\n\n## Summary\n\nB.\n",
        "# Condition assessment\n\n## Roof\n\n## Summary\n\nB.\n",
    ],
    ids=["missing", "extra", "reordered", "duplicated", "title", "intro", "empty"],
)
def test_run_single_call_rejects_a_malformed_answer(tmp_path, rec, answer):
    rec.answer = answer
    with pytest.raises(ValueError, match="single-call answer"):
        ReportWriter(CONFIG).run(make_spec(tmp_path), tmp_path / "workspace", mode="single_call")
    assert not (tmp_path / "workspace" / "single_call").exists()


def test_run_single_call_lists_expected_and_found_headings(tmp_path, rec):
    rec.answer = "# Condition assessment\n\n## Summary\n\nB.\n\n## Roof\n\nA.\n"
    with pytest.raises(
        ValueError, match=r"Expected \['Roof', 'Summary'\], found \['Summary', 'Roof'\]"
    ):
        ReportWriter(CONFIG).run(make_spec(tmp_path), tmp_path / "workspace", mode="single_call")


def test_run_unknown_mode_raises(tmp_path, rec):
    with pytest.raises(ValueError, match="Unknown mode 'fast'"):
        ReportWriter(CONFIG).run(make_spec(tmp_path), tmp_path / "workspace", mode="fast")
    assert rec.calls == []


def test_synthesize_passes_the_citations_setting(tmp_path, rec):
    spec = make_spec(tmp_path)
    spec.settings = RunSettings(citations=False)
    workspace = tmp_path / "workspace"
    writer = ReportWriter(CONFIG)
    writer.normalize(spec, workspace)
    writer.curate(spec, workspace)

    writer.synthesize(spec, workspace)

    assert rec.args("ReportSynthesizer")["citations"] is False


def test_citations_default_on_and_are_saved_in_the_spec(tmp_path):
    spec = make_spec(tmp_path)
    assert spec.settings.citations is True
    assert (
        ReportSpec.model_validate_json(
            '{"title": "T", "sections": [], "sources": {}}'.replace(
                '"sources": {}', '"sources": {"primary": ["a.txt"]}'
            )
        ).settings.citations
        is True
    )
    assert (
        ReportSpec.model_validate(
            {**spec.model_dump(mode="json"), "settings": {"citations": False}}
        ).settings.citations
        is False
    )


def test_single_call_prompt_follows_the_citations_setting(tmp_path, rec):
    for citations in (True, False):
        rec.calls.clear()
        spec = make_spec(tmp_path)
        spec.settings = RunSettings(citations=citations)

        ReportWriter(CONFIG).run(spec, tmp_path / f"workspace_{citations}", mode="single_call")

        system = rec.args("chat")["messages"][0]["content"]
        assert ("cite the file and the place" in system) is citations
        assert ("do not cite sources" in system) is (not citations)


def test_the_spec_passes_its_source_precedence_to_the_curator(tmp_path, rec):
    spec = make_spec(tmp_path).model_copy(update={"source_precedence": ["primary", "secondary"]})
    workspace = tmp_path / "workspace"
    writer = ReportWriter(CONFIG)
    writer.normalize(spec, workspace)

    writer.curate(spec, workspace)

    assert rec.args("curate")["source_precedence"] == ["primary", "secondary"]


def test_the_single_call_writer_gets_the_source_precedence(tmp_path, rec):
    spec = make_spec(tmp_path).model_copy(update={"source_precedence": ["primary", "secondary"]})

    ReportWriter(CONFIG).run(spec, tmp_path / "workspace", mode="single_call")

    system, user = (m["content"] for m in rec.args("chat")["messages"])
    assert "<source_precedence>\nprimary > secondary\n</source_precedence>" in user
    assert "follow the source whose class ranks highest" in user
    assert "follow the side the source precedence gives" in " ".join(system.split())


def test_the_single_call_prompt_has_no_precedence_block_without_one(tmp_path, rec):
    ReportWriter(CONFIG).run(make_spec(tmp_path), tmp_path / "workspace", mode="single_call")

    assert "<source_precedence>" not in rec.args("chat")["messages"][1]["content"]


@pytest.mark.parametrize(
    ("precedence", "message"),
    [(["primary", "notes"], "cannot have: \\['notes'\\]"), (["primary"] * 2, "more than once")],
)
def test_the_spec_refuses_a_source_precedence_it_cannot_use(tmp_path, precedence, message):
    data = make_spec(tmp_path).model_dump()
    data["source_precedence"] = precedence

    with pytest.raises(ValueError, match=message):
        ReportSpec.model_validate(data)


def test_the_docs_name_gaik_0_12_0_for_source_precedence():
    """gaik 0.11.1 is released without source_precedence and refuses it: a text that says
    "newer than 0.11.0" sends an agent on 0.11.1 into a ValidationError or TypeError."""
    root = Path(__file__).resolve().parents[1]
    cards = json.loads(
        (root / "solution_wizard" / "registries" / "component_reference_cards.json").read_text(
            encoding="utf-8"
        )
    )
    reference = (
        root
        / "no-code-assets/agent-skills/skills/generate-structured-reports/references/report-spec.md"
    ).read_text(encoding="utf-8")
    texts = [reference] + [
        json.dumps(cards[name], ensure_ascii=False) for name in ("ReportWriter", "KnowledgeCurator")
    ]

    for text in texts:
        assert "source_precedence" in text
        assert "newer than 0.11.0" not in text and "on 0.11.0 leave" not in text
        assert "gaik 0.12.0 or later" in text and "a release after 0.11.1" not in text


def test_run_settings_review_strictly_by_default():
    assert RunSettings().strict_review is True
    assert RunSettings(strict_review=False).strict_review is False


# ---------------------------------------------------------------------------
# Proofread (Stage 4)
# ---------------------------------------------------------------------------


def _seed_report(workspace: Path, *, sample: str | None = SAMPLE_TEXT) -> None:
    report = Report(
        title="Condition assessment",
        sections=[
            ReportSection(id="roof", title="Roof", text="Body of roof."),
            ReportSection(id="summary", title="Summary", text="Body of summary."),
        ],
        review_log=[
            ReviewEntry(
                section_id="roof",
                applied=[Edit(search="a", replace="b", reason="Stage 3 edit.")],
                unresolved=[],
            )
        ],
    )
    report.save(workspace / "report")
    if sample is not None:
        (workspace / "sample_report.md").write_text(sample, encoding="utf-8")


def test_proofread_updates_sections_report_docx_and_writes_log(tmp_path, rec):
    spec = make_spec(tmp_path)
    spec.settings = RunSettings(
        review_attempts=3,
        reviewer=StepOptions(reasoning_effort="low", temperature=0.1),
    )
    workspace = tmp_path / "workspace"
    _seed_report(workspace)
    messages: list[str] = []

    updated = ReportWriter(CONFIG).proofread(spec, workspace, progress_callback=messages.append)

    assert rec.args("DraftReviewer") == {
        "config": CONFIG,
        "model": "rev-m",
        "max_attempts": 3,
        "chat_options": {"reasoning_effort": "low", "temperature": 0.1},
    }
    review_args = rec.args("proofread_review")
    assert "## Roof\n\nBody of roof." in review_args["draft"]
    assert set(review_args["reference"]) == {"report_rules", "format_reference"}
    assert SAMPLE_TEXT in review_args["reference"]["format_reference"]
    assert DEFAULT_PROOFREAD_INSTRUCTIONS in review_args["instructions"]
    assert "Surgical edits only" in review_args["instructions"]
    assert "Document language: Finnish." in review_args["instructions"]
    assert "proofreading and coherence check" not in review_args["instructions"]

    assert [s.text for s in updated.sections] == ["Polished body of roof.", "Body of summary."]
    assert updated.usage == {"total_tokens": 11}
    assert "Polished body of roof." in (workspace / "report" / "report.md").read_text("utf-8")
    assert "Polished body of roof." in (workspace / "report" / "sections" / "01_roof.md").read_text(
        "utf-8"
    )
    assert (workspace / "report" / "report.docx").is_file()
    # Stage 3 review_log stays intact; proofread writes its own proofread_log.json.
    assert len(Report.load(workspace / "report").review_log) == 1
    log_data = json.loads((workspace / "report" / "proofread_log.json").read_text("utf-8"))
    assert log_data == {
        "applied": [
            {
                "search": "Body of roof.",
                "replace": "Polished body of roof.",
                "reason": "Fix phrasing.",
            }
        ],
        "unresolved": [],
    }
    assert messages == [
        "Proofreading full report",
        "Finished proofreading: 1 edits applied, 0 unresolved",
    ]


def test_proofread_uses_custom_instructions_and_respects_citations_off(tmp_path, rec):
    spec = make_spec(tmp_path, sample_report=False)
    spec.settings = RunSettings(citations=False)
    workspace = tmp_path / "workspace"
    _seed_report(workspace, sample=None)

    ReportWriter(CONFIG).proofread(spec, workspace, instructions="Fix only punctuation and typos.")

    review_args = rec.args("proofread_review")
    assert set(review_args["reference"]) == {"report_rules"}
    assert "Fix only punctuation and typos." in review_args["instructions"]
    assert DEFAULT_PROOFREAD_INSTRUCTIONS not in review_args["instructions"]
    assert "no inline source citations" in review_args["instructions"]
    assert "Surgical edits only" in review_args["instructions"]


def test_proofread_rejects_altered_top_level_headings_without_corrupting_files(tmp_path, rec):
    spec = make_spec(tmp_path)
    workspace = tmp_path / "workspace"
    _seed_report(workspace)
    rec.proofread_result = ReviewResult(
        text="# Condition assessment\n\n## Renamed Roof\n\nBody.\n\n## Summary\n\nBody.\n",
        applied=[],
        unresolved=[],
    )

    with pytest.raises(RuntimeError, match="altered top-level report structure"):
        ReportWriter(CONFIG).proofread(spec, workspace)

    # Original files on disk remain untouched.
    assert "Body of roof." in (workspace / "report" / "report.md").read_text("utf-8")
    assert not (workspace / "report" / "proofread_log.json").exists()


def test_proofread_missing_report_raises(tmp_path, rec):
    with pytest.raises(FileNotFoundError):
        ReportWriter(CONFIG).proofread(make_spec(tmp_path), tmp_path / "empty")


def test_proofread_refuses_a_level_2_line_in_section_text_before_the_model_call(tmp_path, rec):
    """The edited report is split back on its '## ' lines, so a section text with its own
    one would fail only after a paid call, under a misleading 'altered structure' error."""
    workspace = tmp_path / "workspace"
    _seed_report(workspace)
    section = workspace / "report" / "sections" / "01_roof.md"
    section.write_text("## Roof\n\nBody of roof.\n\n## Findings\n\nA crack.\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"Section 'roof' \('Roof'\).*'### ' subheading"):
        ReportWriter(CONFIG).proofread(make_spec(tmp_path), workspace)

    assert "proofread_review" not in rec.names()
    assert not (workspace / "report" / "proofread_log.json").exists()


def test_proofread_with_real_draft_reviewer_applies_surgical_edits(tmp_path, monkeypatch):
    """Exercise the real DraftReviewer search-and-replace loop on a multi-section report."""
    from gaik.software_components.draft_reviewer import draft_reviewer as dr_mod
    from gaik.software_components.draft_reviewer.draft_reviewer import EditList

    monkeypatch.setattr(pypandoc, "convert_file", fake_pandoc)

    class FakeParsedClient:
        def __init__(self, _config):
            self.usage = UsageCounter()

        def chat_parsed(self, messages, *, response_format, **kwargs):
            self.usage.add({"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120})
            return EditList(
                edits=[
                    Edit(
                        search="The roof has a typoo in 2012.",
                        replace="The roof has a typo in 2012.",
                        reason="Fix spelling error.",
                    ),
                    Edit(
                        search="Summary mentions Roof-Section.",
                        replace="Summary mentions Roof.",
                        reason="Align section naming across the report.",
                    ),
                ]
            )

    monkeypatch.setattr(dr_mod, "create_llm_client", FakeParsedClient)
    workspace = tmp_path / "workspace"
    Report(
        title="Condition assessment",
        sections=[
            ReportSection(id="roof", title="Roof", text="The roof has a typoo in 2012."),
            ReportSection(id="summary", title="Summary", text="Summary mentions Roof-Section."),
        ],
        review_log=[],
    ).save(workspace / "report")

    updated = ReportWriter(CONFIG).proofread(make_spec(tmp_path, sample_report=False), workspace)

    assert [s.text for s in updated.sections] == [
        "The roof has a typo in 2012.",
        "Summary mentions Roof.",
    ]
    assert updated.usage == {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    log_data = json.loads((workspace / "report" / "proofread_log.json").read_text("utf-8"))
    assert len(log_data["applied"]) == 2
    assert log_data["unresolved"] == []


def test_synthesize_clears_stale_proofread_log(tmp_path, rec):
    spec = make_spec(tmp_path)
    workspace = tmp_path / "workspace"
    writer = ReportWriter(CONFIG)
    writer.normalize(spec, workspace)
    writer.curate(spec, workspace)
    writer.synthesize(spec, workspace)
    writer.proofread(spec, workspace)
    assert (workspace / "report" / "proofread_log.json").is_file()

    writer.synthesize(spec, workspace)
    assert not (workspace / "report" / "proofread_log.json").exists()


def test_run_curact_with_proofread_flag(tmp_path, rec):
    report = ReportWriter(CONFIG).run(make_spec(tmp_path), tmp_path / "workspace", proofread=True)

    assert rec.names() == [
        "SourceNormalizer",
        "normalize",
        "to_markdown",
        "KnowledgeCurator",
        "curate",
        "ReportSynthesizer",
        "synthesize",
        "DraftReviewer",
        "proofread_review",
    ]
    assert report.sections[0].text == "Polished body of roof."
    assert report.usage == {"total_tokens": 18}


@pytest.mark.parametrize("kwargs", [{"proofread": True}, {"proofread_instructions": "Fix typos."}])
def test_run_single_call_refuses_proofread_options(tmp_path, rec, kwargs):
    with pytest.raises(ValueError, match="mode='curact' only"):
        ReportWriter(CONFIG).run(
            make_spec(tmp_path), tmp_path / "workspace", mode="single_call", **kwargs
        )
    assert rec.names() == []  # refused before any stage ran
