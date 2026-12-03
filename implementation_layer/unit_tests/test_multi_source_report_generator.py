"""Unit tests for the multi_source_report_generator module.

All tests run without external API calls: the LLM client is faked by
monkeypatching ``pipeline.create_llm_client``.
"""

from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path

import pytest
from gaik.software_modules.multi_source_report_generator import (
    MultiSourceReportGenerator,
    ReportSectionSpec,
)
from gaik.software_modules.multi_source_report_generator import pipeline as msrg

from ._xlsx_files import rewrite_sheet1

# ---------------------------------------------------------------------------
# Fake LLM
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, text: str):
        self.text = text
        self.model = "fake"
        self.provider = "fake"
        self.usage = {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3}


class _FakeClient:
    def __init__(self):
        self.calls: list[tuple] = []

    def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        # The whole report is written in ONE call. Reconstruct a full report from
        # the requested title + sections so tests can assert structure/splitting.
        user = messages[-1]["content"]
        title = "Report"
        titles: list[str] = []
        for line in user.splitlines():
            if line.startswith("Report title:"):
                title = line.split(":", 1)[1].strip()
            elif line.strip().startswith("1. Heading:") or ". Heading:" in line:
                titles.append(line.split("Heading:", 1)[1].strip())
        parts = [f"# {title}"]
        for t in titles:
            parts.append(f"## {t}")
            parts.append(f"Body for {t}.")
        return _FakeResponse("\n\n".join(parts))


@pytest.fixture
def fake_llm(monkeypatch):
    client = _FakeClient()
    monkeypatch.setattr(msrg, "create_llm_client", lambda config: client)
    return client


def _gen() -> MultiSourceReportGenerator:
    # Explicit api_config avoids loading real credentials.
    return MultiSourceReportGenerator(api_config={"use_azure": False, "api_key": "x", "model": "m"})


# ---------------------------------------------------------------------------
# Public API shape
# ---------------------------------------------------------------------------


def test_constructor_follows_gaik_convention():
    params = inspect.signature(MultiSourceReportGenerator.__init__).parameters
    assert set(params) - {"self"} == {"api_config", "use_azure", "limits"}
    assert all(
        params[name].kind is inspect.Parameter.KEYWORD_ONLY for name in set(params) - {"self"}
    )


def test_run_is_public_method_without_input_sources():
    params = inspect.signature(MultiSourceReportGenerator.run).parameters
    assert "input_paths" in params
    assert "input_sources" not in params  # not part of V1 API


# ---------------------------------------------------------------------------
# Section normalization
# ---------------------------------------------------------------------------


def test_sections_normalize_from_dicts_and_dataclasses():
    specs = msrg._normalize_sections(
        [{"title": "A", "instructions": "do A"}, ReportSectionSpec("B", "do B")]
    )
    assert [s.title for s in specs] == ["A", "B"]
    assert all(isinstance(s, ReportSectionSpec) for s in specs)


def test_empty_sections_raise():
    with pytest.raises(ValueError):
        msrg._normalize_sections([])


def test_section_missing_title_raises():
    with pytest.raises(ValueError):
        msrg._normalize_sections([{"instructions": "no title"}])


# ---------------------------------------------------------------------------
# Input collection / routing
# ---------------------------------------------------------------------------


def test_folder_input_expands_recursively_and_filters(tmp_path):
    (tmp_path / "a.txt").write_text("alpha", encoding="utf-8")
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "b.md").write_text("# beta", encoding="utf-8")
    (tmp_path / "ignore.xyz").write_text("nope", encoding="utf-8")

    files = msrg._collect_input_files([tmp_path])
    names = {f.name for f in files}
    assert names == {"a.txt", "b.md"}  # .xyz filtered out


def test_empty_input_paths_raise():
    with pytest.raises(ValueError):
        msrg._collect_input_files([])


def test_missing_input_path_raises():
    with pytest.raises(FileNotFoundError):
        msrg._collect_input_files(["does/not/exist.txt"])


# ---------------------------------------------------------------------------
# Evidence building
# ---------------------------------------------------------------------------


def test_text_and_markdown_become_evidence_items(tmp_path):
    (tmp_path / "a.txt").write_text("alpha content", encoding="utf-8")
    (tmp_path / "b.md").write_text("# Beta", encoding="utf-8")
    gen = _gen()
    files = msrg._collect_input_files([tmp_path])
    items = [
        gen._build_evidence_item(
            f,
            index=i,
            parser_choice="auto",
            parser_options={},
            transcriber_options={},
            image_options={},
        )
        for i, f in enumerate(files, start=1)
    ]
    types = {it.source_type for it in items}
    assert types == {"text", "markdown"}
    assert any("alpha content" in it.content_markdown for it in items)


def test_evidence_pack_includes_source_metadata(tmp_path):
    (tmp_path / "doc.txt").write_text("hello", encoding="utf-8")
    gen = _gen()
    files = msrg._collect_input_files([tmp_path])
    items = [
        gen._build_evidence_item(
            files[0],
            index=1,
            parser_choice="auto",
            parser_options={},
            transcriber_options={},
            image_options={},
        )
    ]
    pack = gen._assemble_evidence_pack(items, max_evidence_chars=None)
    assert "Source 1: doc.txt (text)" in pack
    assert "hello" in pack
    # The pack names a source by its file name; the path stays in evidence_index.json.
    assert str(tmp_path) not in pack


def test_evidence_truncation_respects_max_chars(tmp_path):
    (tmp_path / "big.txt").write_text("x" * 5000, encoding="utf-8")
    gen = _gen()
    files = msrg._collect_input_files([tmp_path])
    items = [
        gen._build_evidence_item(
            files[0],
            index=1,
            parser_choice="auto",
            parser_options={},
            transcriber_options={},
            image_options={},
        )
    ]
    pack = gen._assemble_evidence_pack(items, max_evidence_chars=200)
    assert len(pack) <= 200 + len("\n\n[... evidence truncated ...]")
    assert "evidence truncated" in pack


# ---------------------------------------------------------------------------
# Excel / CSV helpers
# ---------------------------------------------------------------------------


def test_csv_to_markdown_no_optional_deps(tmp_path):
    csv_path = tmp_path / "t.csv"
    csv_path.write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    md = msrg._csv_to_markdown(csv_path)
    assert "| a | b |" in md
    assert "| 1 | 2 |" in md
    assert "| --- | --- |" in md


def test_xlsx_helper_skips_or_parses(tmp_path):
    xlsx_path = tmp_path / "t.xlsx"
    try:
        from openpyxl import Workbook
    except ImportError:
        xlsx_path.write_bytes(b"not a real xlsx")
        md = msrg._xlsx_to_markdown(xlsx_path)
        assert "openpyxl not installed" in md
        return
    wb = Workbook()
    ws = wb.active
    ws.append(["h1", "h2"])
    ws.append([1, 2])
    wb.save(str(xlsx_path))
    md = msrg._xlsx_to_markdown(xlsx_path)
    assert "| h1 | h2 |" in md


def test_xlsx_helper_reads_rows_past_a_stale_stated_size(tmp_path):
    from zipfile import ZIP_DEFLATED, ZipFile

    openpyxl = pytest.importorskip("openpyxl")

    source = tmp_path / "source.xlsx"
    wb = openpyxl.Workbook()
    for row in [["Item", "Cost"], *[[f"Item {n}", n] for n in range(1, 6)]]:
        wb.active.append(row)
    wb.save(str(source))
    # The sheet states its size as "A1" (<dimension ref>), as some writers leave it.
    path = tmp_path / "stale.xlsx"
    with ZipFile(source) as src, ZipFile(path, "w", ZIP_DEFLATED) as dst:
        for item in src.infolist():
            contents = src.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                text = contents.decode("utf-8")
                start = text.index('<dimension ref="') + len('<dimension ref="')
                contents = (text[:start] + "A1" + text[text.index('"', start) :]).encode()
            dst.writestr(item, contents)

    md = msrg._xlsx_to_markdown(path)

    assert "| Item | Cost |" in md
    assert all(f"| Item {n} | {n} |" in md for n in range(1, 6))


@pytest.mark.parametrize("ref", [None, "A1"], ids=["stated-size-right", "stated-size-stale"])
def test_xlsx_helper_reads_a_row_whose_cells_are_stored_out_of_column_order(tmp_path, ref):
    openpyxl = pytest.importorskip("openpyxl")

    source = tmp_path / "source.xlsx"
    wb = openpyxl.Workbook()
    for row in [["Item", "Cost"], ["Item 1", 1], ["Item 2", 2]]:
        wb.active.append(row)
    wb.save(str(source))
    path = tmp_path / "out_of_order.xlsx"
    rewrite_sheet1(source, path, ref=ref, reverse_row=2)  # B2 is stored before A2

    md = msrg._xlsx_to_markdown(path)

    assert md.splitlines()[2:] == [
        "| Item | Cost |",
        "| --- | --- |",
        "| Item 1 | 1 |",
        "| Item 2 | 2 |",
    ]


def test_xlsx_helper_closes_the_workbook_when_a_sheet_fails(monkeypatch, tmp_path):
    openpyxl = pytest.importorskip("openpyxl")

    path = tmp_path / "book.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append(["Item", "Cost"])
    wb.save(str(path))
    opened = []
    real_load = openpyxl.load_workbook

    def recording_load(*args, **kwargs):
        workbook = real_load(*args, **kwargs)
        opened.append(workbook)
        return workbook

    def failing_rows(*args, **kwargs):
        raise RuntimeError("sheet cannot be read")

    monkeypatch.setattr(openpyxl, "load_workbook", recording_load)
    monkeypatch.setattr(msrg, "sheet_rows", failing_rows)

    with pytest.raises(RuntimeError, match="sheet cannot be read"):
        msrg._xlsx_to_markdown(path)

    assert len(opened) == 1 and opened[0]._archive.fp is None
    path.unlink()  # The caller's cleanup works, on Windows too.


def _record_pdf_opens(monkeypatch, tmp_path):
    fitz = pytest.importorskip("fitz")
    path = tmp_path / "sample.pdf"
    with fitz.open() as document:
        document.new_page().insert_text((20, 20), "Sample report")
        document.save(path)
    opened = []
    real_open = fitz.open

    def recording_open(*args, **kwargs):
        document = real_open(*args, **kwargs)
        opened.append(document)
        return document

    monkeypatch.setattr(fitz, "open", recording_open)
    return fitz, path, opened


def test_sample_pdf_is_read_and_closed(monkeypatch, tmp_path):
    pytest.importorskip("pymupdf4llm")
    _, path, opened = _record_pdf_opens(monkeypatch, tmp_path)

    assert "Sample report" in msrg._extract_sample_pdf(path)
    assert len(opened) == 1 and opened[0].is_closed


@pytest.mark.parametrize("with_pymupdf4llm", [True, False])
def test_sample_pdf_is_closed_when_a_page_fails(monkeypatch, tmp_path, with_pymupdf4llm):
    fitz, path, opened = _record_pdf_opens(monkeypatch, tmp_path)

    def failing_page(*args, **kwargs):
        raise RuntimeError("page cannot be read")

    if with_pymupdf4llm:
        pymupdf4llm = pytest.importorskip("pymupdf4llm")
        monkeypatch.setattr(pymupdf4llm, "to_markdown", failing_page)
    else:
        monkeypatch.setitem(sys.modules, "pymupdf4llm", None)  # import raises ImportError
        monkeypatch.setattr(fitz.Page, "get_text", failing_page)

    with pytest.raises(RuntimeError, match="page cannot be read"):
        msrg._extract_sample_pdf(path)

    assert len(opened) == 1 and opened[0].is_closed
    path.unlink()  # The caller's cleanup works, on Windows too.


def test_sample_pdf_falls_back_to_plain_text_when_pymupdf4llm_lacks_a_backend(
    monkeypatch, tmp_path
):
    pymupdf4llm = pytest.importorskip("pymupdf4llm")
    _, path, opened = _record_pdf_opens(monkeypatch, tmp_path)

    def missing_backend(*args, **kwargs):
        raise ImportError("an optional layout backend is not installed")

    monkeypatch.setattr(pymupdf4llm, "to_markdown", missing_backend)

    assert msrg._extract_sample_pdf(path) == "Sample report"
    assert len(opened) == 1 and opened[0].is_closed


# ---------------------------------------------------------------------------
# Image structured-extraction serialization
# ---------------------------------------------------------------------------


def test_dict_to_markdown_serializes_vision_extractor_output():
    md = msrg._dict_to_markdown({"observer_name": "Jane", "details": {"area": "roof"}})
    assert "**Observer Name:** Jane" in md
    assert "**Details:**" in md
    assert "```json" in md


# ---------------------------------------------------------------------------
# End-to-end with a fake LLM (no API)
# ---------------------------------------------------------------------------


def test_run_writes_report_and_sections(tmp_path, fake_llm):
    (tmp_path / "src.txt").write_text("Important fact: the sky is blue.", encoding="utf-8")
    out = tmp_path / "out"
    gen = _gen()
    result = gen.run(
        input_paths=[tmp_path / "src.txt"],
        sections=[
            {"title": "Background", "instructions": "Describe context."},
            {"title": "Findings", "instructions": "List findings."},
        ],
        report_title="My Report",
        output_dir=out,
    )

    # the whole report is written in a SINGLE call
    assert len(fake_llm.calls) == 1
    # result + files
    assert result.markdown_path == out / "report.md"
    assert (out / "report.md").exists()
    assert (out / "sections" / "01_background.md").exists()
    assert (out / "sections" / "02_findings.md").exists()
    assert (out / "evidence_index.json").exists()
    assert (out / "evidence" / "normalized_sources.md").exists()
    # content
    assert "# My Report" in result.markdown
    assert "## Background" in result.markdown
    assert "Body for Background." in result.markdown
    # per-section breakdown derived from the single report
    assert [s.title for s in result.sections] == ["Background", "Findings"]
    # usage from the single call
    assert result.usage.get("total_tokens") == 3


def test_sample_report_is_passed_as_format_template(tmp_path, fake_llm):
    (tmp_path / "src.txt").write_text("Fact: revenue rose 10%.", encoding="utf-8")
    sample = tmp_path / "sample.md"
    sample.write_text(
        "# Example\n## Overview\nShort intro.\n## Details\nBullet points.", encoding="utf-8"
    )

    _gen().run(
        input_paths=[tmp_path / "src.txt"],
        sections=[{"title": "Overview", "instructions": "Write the overview."}],
        sample_report_path=sample,
    )

    # the sample content reaches the LLM prompt as a style example
    assert len(fake_llm.calls) == 1
    user_prompt = fake_llm.calls[0][0][-1]["content"]
    assert "FORMAT REFERENCE" in user_prompt
    assert "## Details" in user_prompt
    assert "Bullet points." in user_prompt


def test_sample_report_unsupported_type_raises(tmp_path, fake_llm):
    (tmp_path / "src.txt").write_text("x", encoding="utf-8")
    bad_sample = tmp_path / "sample.xlsx"
    bad_sample.write_bytes(b"not supported as a sample")
    with pytest.raises(ValueError):
        _gen().run(
            input_paths=[tmp_path / "src.txt"],
            sections=[{"title": "A", "instructions": "a"}],
            sample_report_path=bad_sample,
        )


def test_run_empty_sections_raises(tmp_path, fake_llm):
    (tmp_path / "src.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError):
        _gen().run(input_paths=[tmp_path / "src.txt"], sections=[])


def test_run_no_supported_files_raises(tmp_path, fake_llm):
    (tmp_path / "x.unsupported").write_text("x", encoding="utf-8")
    with pytest.raises((ValueError, FileNotFoundError)):
        _gen().run(
            input_paths=[tmp_path / "x.unsupported"],
            sections=[{"title": "A", "instructions": "a"}],
        )


# ---------------------------------------------------------------------------
# VisionParser.convert_image (additive method)
# ---------------------------------------------------------------------------


def test_visionparser_convert_image(tmp_path, monkeypatch):
    pytest.importorskip("fitz")  # PyMuPDF, required to import vision.py
    pytest.importorskip("openai")
    from gaik.software_components.parsers.vision import VisionParser

    parser = VisionParser({"model": "gpt-4.1", "use_azure": False, "api_key": "x"})

    captured = {}

    def fake_parse_image(image_bytes, *, page, previous_context, mime_type):
        captured["bytes"] = image_bytes
        captured["page"] = page
        captured["previous_context"] = previous_context
        captured["mime_type"] = mime_type
        return "IMAGE-MARKDOWN"

    monkeypatch.setattr(parser, "_parse_image", fake_parse_image)

    img = tmp_path / "x.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    out = parser.convert_image(str(img))

    assert out == "IMAGE-MARKDOWN"
    assert captured["bytes"] == b"\x89PNG\r\n\x1a\n"
    assert captured["page"] == 1
    assert captured["previous_context"] is None
    assert captured["mime_type"] == "image/png"
    # existing public API is unchanged
    assert hasattr(parser, "convert_pdf")


def test_a_saved_config_loads_the_paths_it_was_given(tmp_path, monkeypatch):
    # Paths relative to the working directory, saved into a config in another folder.
    work = tmp_path / "work"
    (work / "materials").mkdir(parents=True)
    monkeypatch.chdir(work)
    config_path = tmp_path / "configs" / "report.json"

    arguments = dict(
        input_paths=["materials", config_path.parent / "inside.txt"],
        sections=[{"title": "Summary", "instructions": "Summarize."}],
        output_dir="out",
        sample_report_path="materials/sample.md",
    )
    # The working-directory paths lie beside the config's folder: a plain load would
    # refuse them, so a plain save does too, and writes nothing.
    with pytest.raises(msrg.SourcePathError, match="outside the folder"):
        msrg.save_report_config(config_path, **arguments)
    assert not config_path.exists()
    # Saved with a root that holds both, the config loads with that root.
    msrg.save_report_config(config_path, root=tmp_path, **arguments)
    with pytest.raises(msrg.SourcePathError, match="outside the folder"):
        msrg.load_report_config(config_path)
    loaded = msrg.load_report_config(config_path, root=tmp_path)

    assert loaded["input_paths"] == [
        (work / "materials").resolve(),
        (config_path.parent / "inside.txt").resolve(),
    ]
    assert loaded["output_dir"] == (work / "out").resolve()
    assert loaded["sample_report_path"] == (work / "materials" / "sample.md").resolve()
    # Every path is stored relative to the config's folder, so the folders can move.
    saved = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved["input_paths"] == ["../work/materials", "inside.txt"]
    assert saved["output_dir"] == "../work/out"
    assert str(tmp_path) not in config_path.read_text(encoding="utf-8")


def test_a_config_saved_without_a_root_loads_without_one(tmp_path):
    project = tmp_path / "project"
    (project / "inputs").mkdir(parents=True)
    (project / "inputs" / "notes.txt").write_text("alpha", encoding="utf-8")
    config_path = msrg.save_report_config(
        project / "report.json",
        input_paths=[project / "inputs"],
        sections=[{"title": "Summary"}],
        output_dir=project / "out",
    )
    loaded = msrg.load_report_config(config_path)
    assert loaded["input_paths"] == [(project / "inputs").resolve()]


def test_save_report_config_keeps_a_links_name_and_refuses_what_load_refuses(tmp_path, symlink):
    project = tmp_path / "project"
    real = project / "real_inputs"
    real.mkdir(parents=True)
    (real / "a.txt").write_text("alpha", encoding="utf-8")
    symlink(project / "inputs", real)
    config_path = msrg.save_report_config(
        project / "report.json", input_paths=[project / "inputs"], sections=[{"title": "S"}]
    )
    # Stored under the link's own name, as ReportSpec.save stores a linked source.
    assert json.loads(config_path.read_text(encoding="utf-8"))["input_paths"] == ["inputs"]
    assert msrg.load_report_config(config_path)["input_paths"] == [real.resolve()]

    # A link that leads out of the folder, or a file in an input folder that does.
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "secret.txt").write_text("Outside.", encoding="utf-8")
    symlink(project / "away", tmp_path / "elsewhere")
    symlink(real / "notes.txt", tmp_path / "secret.txt")
    for inputs, match in (([project / "away"], "outside the folder"), ([real], "notes.txt")):
        with pytest.raises(msrg.SourcePathError, match=match):
            msrg.save_report_config(
                project / "other.json", input_paths=inputs, sections=[{"title": "S"}]
            )
    assert not (project / "other.json").exists()


def _config(folder: Path, **paths) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    data = {"input_paths": ["inputs"], "sections": [{"title": "Summary"}], **paths}
    path = folder / "report.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_load_report_config_reads_nested_relative_paths(tmp_path):
    path = _config(
        tmp_path,
        input_paths=["inputs/site/day1", "inputs/notes.txt"],
        sample_report_path="templates/old/sample.md",
        output_dir="out/report",
    )

    loaded = msrg.load_report_config(path)

    root = tmp_path.resolve()
    assert loaded["input_paths"] == [root / "inputs/site/day1", root / "inputs/notes.txt"]
    assert loaded["sample_report_path"] == root / "templates/old/sample.md"
    assert loaded["output_dir"] == root / "out/report"


def test_a_config_without_strict_review_loads_with_strict_review_on(tmp_path):
    loaded = msrg.load_report_config(_config(tmp_path))
    assert loaded["strict_review"] is True
    assert msrg.load_report_config(_config(tmp_path, strict_review=False))["strict_review"] is False


@pytest.mark.parametrize(
    "paths",
    [
        {"input_paths": ["/etc"]},
        {"input_paths": ["inputs", "../secret.txt"]},
        {"sample_report_path": "/etc/hosts"},
        {"sample_report_path": "templates/../../secret.md"},
        {"output_dir": "/tmp/elsewhere"},
        {"output_dir": "../elsewhere"},
    ],
)
def test_load_report_config_refuses_a_path_outside_the_config_folder(tmp_path, paths):
    path = _config(tmp_path / "project", **paths)

    with pytest.raises(msrg.SourcePathError):
        msrg.load_report_config(path)


def test_load_report_config_refuses_an_input_linked_out_of_the_config_folder(tmp_path, symlink):
    (tmp_path / "elsewhere").mkdir()
    path = _config(tmp_path / "project")
    symlink(tmp_path / "project" / "inputs", tmp_path / "elsewhere")

    with pytest.raises(msrg.SourcePathError, match="outside the folder"):
        msrg.load_report_config(path)


def test_load_report_config_refuses_a_file_linked_out_of_an_input_folder(tmp_path, symlink):
    (tmp_path / "secret.txt").write_text("Outside the folder.", encoding="utf-8")
    path = _config(tmp_path / "project")
    (tmp_path / "project" / "inputs").mkdir()
    (tmp_path / "project" / "inputs" / "a.txt").write_text("alpha", encoding="utf-8")
    symlink(tmp_path / "project" / "inputs" / "notes.txt", tmp_path / "secret.txt")

    with pytest.raises(msrg.SourcePathError, match="notes.txt"):
        msrg.load_report_config(path)


def test_load_report_config_keeps_links_inside_the_folder_and_ignores_other_files(
    tmp_path, symlink
):
    path = _config(tmp_path / "project")
    inputs = tmp_path / "project" / "inputs"
    inputs.mkdir()
    (inputs / "a.txt").write_text("alpha", encoding="utf-8")
    symlink(inputs / "b.txt", inputs / "a.txt")
    symlink(inputs / "skipped.xyz", tmp_path)  # not a source file, so not checked

    assert msrg.load_report_config(path)["input_paths"] == [inputs.resolve()]


def test_load_report_config_with_root_takes_an_absolute_path_inside_it(tmp_path):
    inside = (tmp_path / "shared" / "notes.txt").resolve()
    path = _config(tmp_path / "project", input_paths=[str(inside)])

    with pytest.raises(msrg.SourcePathError, match="absolute path"):
        msrg.load_report_config(path)
    assert msrg.load_report_config(path, root=tmp_path)["input_paths"] == [inside]
    with pytest.raises(msrg.SourcePathError, match="outside the folder"):
        msrg.load_report_config(path, root=tmp_path / "project")
