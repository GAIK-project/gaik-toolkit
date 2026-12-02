"""Tests for the PoC PDF report renderer (templates/poc/_common/pdf_report.py.tmpl)
and the scaffolder's opt-in PDF wiring.

The renderer template has no ${...} variables, so it is imported directly from a
copy of the template. ReportLab runs fully offline — no API, no network.
"""

import ast
import base64
import importlib.util
import re
import sys
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from solution_wizard.blueprint import Blueprint
from solution_wizard.scaffolder import _build_variables, _read_template, _fill, _wants_pdf

reportlab = pytest.importorskip("reportlab")  # skip if reportlab not installed

TEMPLATE = Path(__file__).parent.parent / "templates" / "poc" / "_common" / "pdf_report.py.tmpl"


def _renderer_module(tmp_path: Path):
    """Copy the template to a .py file and import it."""
    mod_path = tmp_path / "pdf_report.py"
    mod_path.write_text(TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("pdf_report_under_test", mod_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_renderer(tmp_path: Path):
    return _renderer_module(tmp_path).write_pdf_report


def _is_pdf(path: Path) -> bool:
    data = path.read_bytes()
    return len(data) > 0 and data[:5] == b"%PDF-"


# ---------------------------------------------------------------------------
# Renderer
# ---------------------------------------------------------------------------


def test_template_is_valid_python():
    ast.parse(TEMPLATE.read_text(encoding="utf-8"))


def test_structured_dict_with_nesting(tmp_path):
    write = _load_renderer(tmp_path)
    data = {
        "full_name": "Jane Doe",
        "age": 41,
        "allergies": None,  # blank -> em dash
        "medications": [
            {"name": "Aspirin", "dose": "100mg", "frequency": "daily"},
            {"name": "Metformin", "dose": "500mg"},
        ],
        "notes": ["stable", "review in 2 weeks"],
    }
    out = tmp_path / "struct.pdf"
    write(
        data, out, title="Clinical Record", subtitle="Schema", metadata={"Source file": "note.wav"}
    )
    assert _is_pdf(out)


def test_list_of_records(tmp_path):
    write = _load_renderer(tmp_path)
    data = [{"po_number": "PO-1", "total": 1200}, {"po_number": "PO-2", "total": None}]
    out = tmp_path / "records.pdf"
    write(data, out, title="Purchase Orders")
    assert _is_pdf(out)


def test_a_deeply_nested_record_still_produces_a_pdf(tmp_path):
    # Each nesting level narrows its table; eight levels must not leave a negative width.
    write = _load_renderer(tmp_path)
    data: object = "value"
    for level in reversed(range(8)):
        data = {f"level_{level}": data}
    out = tmp_path / "deep.pdf"
    write(data, out, title="Deep record")
    assert _is_pdf(out)


def _page_text(path: Path) -> str:
    """The text of the PDF's content streams, decoded where ReportLab encoded them."""
    texts = []
    for stream in re.findall(rb"stream\r?\n(.*?)endstream", path.read_bytes(), re.S):
        try:
            texts.append(zlib.decompress(base64.a85decode(stream.strip(), adobe=True)))
        except (ValueError, zlib.error):
            texts.append(stream)
    return b"\n".join(texts).decode("latin-1")


def _tokens(name: str, count: int) -> str:
    return " ".join(f"{name}{i}x" for i in range(count))


def _leaves(value) -> list[str]:
    if isinstance(value, dict):
        return [t for v in value.values() for t in _leaves(v)]
    if isinstance(value, list):
        return [t for v in value for t in _leaves(v)]
    return str(value).split()


TALL = _tokens("w", 1600)


@pytest.mark.parametrize(
    "data",
    [
        {"id": "ID1x", "order": {f"field_{i}": _tokens(f"v{i}n", 12) for i in range(20)}},
        {"meeting": {"title": "T1x", "summary": _tokens("w", 900)}},
        {"query": "Q1x", "answer": TALL, "citations": [{"quote": f"Z{i}x"} for i in range(6)]},
        {"notes": [_tokens(f"n{i}k", 20) for i in range(60)]},
        {"notes": ["First1x", _tokens("w", 1275), "Last1x"]},
        {"orders": [{"id": "O1x", "lines": [{"text": _tokens(f"l{i}k", 8)} for i in range(40)]}]},
        {"a": {"b": {"c": {f"d{i}": _tokens(f"k{i}n", 30) for i in range(12)}}}},
        [{"answer": TALL}, {"answer": "Second1x"}],
        {"key " * 400: "Value1x"},
    ],
    ids=[
        "object",
        "nested-text",
        "answer",
        "bullets",
        "long-bullet",
        "nested-list",
        "deep",
        "records",
        "key",
    ],
)
def test_a_value_taller_than_a_page_is_in_the_pdf_once_and_in_order(tmp_path, data):
    write = _load_renderer(tmp_path)
    out = tmp_path / "tall.pdf"
    write(data, out, title="Tall")
    leaves = _leaves(data)
    written = [t for t in re.findall(r"\w+", _page_text(out)) if t in set(leaves)]
    assert written == leaves


def _headings(story: list) -> list[str]:
    return [f.getPlainText() for f in story if getattr(f, "style", None) and "H3" in f.style.name]


@pytest.mark.parametrize(
    ("data", "headings"),
    [
        (
            {"supplier": {"name": "A", "notes": TALL}, "notes": TALL},
            ["Supplier", "Supplier.Notes", "Notes"],
        ),
        (
            {
                "invoices": [
                    {"number": "INV-1", "lines": [{"text": _tokens("l", 12)}] * 40},
                    {"number": "INV-2", "lines": [{"text": "one"}]},
                ],
                "payments": [{"sum": 1}, {"sum": 2}],
            },
            ["Invoices", "Invoices 1", "Invoices 1: Lines", "Invoices 2", "Payments"],
        ),
    ],
    ids=["object", "list"],
)
def test_a_heading_says_whose_value_follows(tmp_path, data, headings):
    assert _headings(_renderer_module(tmp_path)._render_structured(data)) == headings


def test_a_short_nested_object_stays_in_the_records_table(tmp_path):
    module = _renderer_module(tmp_path)
    story = module._render_structured({"id": 1, "supplier": {"name": "A", "city": "B"}})
    assert len(story) == 1
    nested = story[0]._cellvalues[1][1]
    assert [cell.getPlainText() for row in nested._cellvalues for cell in row] == [
        "Name",
        "A",
        "City",
        "B",
    ]


def test_a_value_moves_out_of_the_table_only_when_a_page_cannot_hold_its_row(tmp_path):
    module = _renderer_module(tmp_path)
    moved = []
    for count in range(45, 60):
        data = {"id": 1, "notes": [f"note {i}" for i in range(count)]}
        # Each one builds: no row is taller than the page.
        module.write_pdf_report(data, tmp_path / "limit.pdf", title="Limit")
        moved.append(len(module._render_structured(data)) > 1)
    # A page has room for 51 one-line notes in a row.
    assert moved == [count > 51 for count in range(45, 60)]
    moved = []
    for count in range(28, 40):
        data = {"order": {f"f{i}": "x" for i in range(count)}}
        module.write_pdf_report(data, tmp_path / "limit.pdf", title="Limit")
        moved.append(len(module._render_structured(data)) > 1)
    # And for a nested object of 32 one-line fields: 33 fit the page, but not its padding.
    assert moved == [count > 32 for count in range(28, 40)]


def test_markup_characters_outside_the_table_are_text(tmp_path):
    module = _renderer_module(tmp_path)
    data = {"a <b> & c": ["limit <b>5 & 6"] * 60, "lines & <i>": [{"x": TALL}, {"x": 1}]}
    module.write_pdf_report(data, tmp_path / "markup.pdf", title="Markup")
    texts = [
        f.getPlainText() for f in module._render_structured(data) if hasattr(f, "getPlainText")
    ]
    assert texts.count("limit <b>5 & 6") == 60
    assert {"A <b> & c", "Lines & <i>", "Lines & <i> 1", "Lines & <i> 2"} <= set(texts)


def test_unstructured_text_with_headings(tmp_path):
    write = _load_renderer(tmp_path)
    text = (
        "# Summary\nA leak occurred.\n\n## Details\nLocation: pump room.\n\n## Action\nDispatched."
    )
    out = tmp_path / "text.pdf"
    write(text, out, title="Incident Report")
    assert _is_pdf(out)


def test_empty_and_unicode(tmp_path):
    write = _load_renderer(tmp_path)
    out = tmp_path / "uni.pdf"
    write({"kuvaus": "Sähkövika työmaalla", "arvo": ""}, out, title="Raportti")
    assert _is_pdf(out)


def test_creates_parent_dir(tmp_path):
    write = _load_renderer(tmp_path)
    out = tmp_path / "nested" / "deep" / "r.pdf"
    write({"a": 1}, out, title="T")
    assert out.exists() and _is_pdf(out)


# ---------------------------------------------------------------------------
# Scaffolder opt-in wiring
# ---------------------------------------------------------------------------


def _blueprint(output_types) -> Blueprint:
    return Blueprint.model_validate(
        {
            "blueprint_version": "1.0",
            "use_case": {"id": "uc", "name": "My Use Case", "description": "x", "domain": "test"},
            "technical_spec": {
                "input_types": ["audio"],
                "output_types": output_types,
                "language": "en",
            },
            "target_output_spec": {"schema_name": "MyOut", "fields": ["a", "b"]},
            "components": {
                "selected_modules": [],
                "selected_building_blocks": ["Transcriber", "Extractor", "LLMJudge"],
                "custom_components": [],
            },
            "artifacts": {
                "src": {"type": "audio", "source": "user_upload", "optional": False},
                "out": {
                    "type": "structured_json",
                    "source": "generated",
                    "optional": False,
                    "final_output": True,
                    "produced_by": "e",
                },
            },
            "workflow": {
                "steps": [
                    {
                        "id": "e",
                        "name": "E",
                        "type": "automated_task",
                        "component": "Extractor",
                        "inputs": ["src"],
                        "outputs": ["out"],
                    },
                ]
            },
        }
    )


def test_wants_pdf_detection():
    assert _wants_pdf(_blueprint(["structured_json", "pdf"])) is True
    assert _wants_pdf(_blueprint(["report"])) is True
    assert _wants_pdf(_blueprint(["structured_json"])) is False
    assert _wants_pdf(_blueprint([])) is False


@pytest.mark.parametrize(
    "pattern", ["audio_to_structured", "document_to_structured", "rag", "_generic"]
)
def test_pdf_block_present_only_when_requested(pattern):
    for wants, output_types in [(True, ["structured_json", "pdf"]), (False, ["structured_json"])]:
        variables = _build_variables(_blueprint(output_types), pattern)
        filled = _fill(_read_template(pattern, "run_poc.py.tmpl"), variables)
        ast.parse(filled)  # must always be valid Python
        assert ("write_pdf_report" in filled) is wants


def test_scaffold_writes_pdf_helper_and_requirement(tmp_path):
    from solution_wizard.scaffolder import scaffold_poc

    info = scaffold_poc(_blueprint(["structured_json", "pdf"]), tmp_path)
    poc = info["poc_dir"]
    assert (poc / "pdf_report.py").exists()
    assert "reportlab" in (poc / "requirements.txt").read_text()
    run_poc = (poc / "run_poc.py").read_text()
    assert "write_pdf_report" in run_poc
    ast.parse(run_poc)


def test_scaffold_no_pdf_when_not_requested(tmp_path):
    from solution_wizard.scaffolder import scaffold_poc

    info = scaffold_poc(_blueprint(["structured_json"]), tmp_path)
    poc = info["poc_dir"]
    assert not (poc / "pdf_report.py").exists()
    assert "reportlab" not in (poc / "requirements.txt").read_text()


# ---------------------------------------------------------------------------
# AI notice and the "Not verified" section
# ---------------------------------------------------------------------------


def _load_module(tmp_path: Path):
    mod_path = tmp_path / "pdf_report_mod.py"
    mod_path.write_text(TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("pdf_report_notice", mod_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _texts(flowables) -> list[str]:
    """The plain text of every paragraph, list items included."""
    out: list[str] = []
    for f in flowables:
        if hasattr(f, "getPlainText"):
            out.append(f.getPlainText())
        for child in getattr(f, "_flowables", None) or []:
            out.extend(_texts([child]))
        for child in getattr(f, "_content", None) or []:
            out.extend(_texts([child]))
    return out


def test_the_report_says_under_its_title_that_an_ai_system_produced_it(tmp_path):
    mod = _load_module(tmp_path)
    texts = _texts(mod._header("Invoices", "Schema", None))
    assert mod.AI_NOTICE in texts
    assert "AI system" in mod.AI_NOTICE and "check" in mod.AI_NOTICE


def test_every_page_footer_carries_the_ai_notice(tmp_path):
    mod = _load_module(tmp_path)
    drawn: list[str] = []

    canvas = SimpleNamespace(
        saveState=lambda: None,
        restoreState=lambda: None,
        setFont=lambda *a: None,
        setFillColor=lambda *a: None,
        drawString=lambda x, y, text: drawn.append(text),
        drawRightString=lambda x, y, text: drawn.append(text),
    )
    mod._page_footer(canvas, SimpleNamespace(page=3))
    assert any(t.startswith("AI-generated") for t in drawn)
    assert "Page 3" in drawn


def test_the_pdf_names_itself_ai_generated_in_its_document_information(tmp_path):
    write = _load_renderer(tmp_path)
    out = tmp_path / "info.pdf"
    write({"total": 10}, out, title="Invoices")
    assert b"AI-generated" in out.read_bytes()  # the Creator field, not compressed


def test_not_verified_lists_the_empty_fields_the_callers_flags_and_the_missing_review(tmp_path):
    mod = _load_module(tmp_path)
    data = {
        "invoice_number": "INV-1",
        "due_date": None,
        "supplier": {"name": "Acme", "vat_id": ""},
        "lines": [],
    }
    texts = _texts(mod._unverified_section(data, ["Citation [3] matches no source passage"]))
    assert texts[0] == "Not verified"
    assert "Citation [3] matches no source passage" in texts
    empty = next(t for t in texts if t.startswith("Not found in the source"))
    assert "Due date" in empty and "Supplier.Vat id" in empty and "Lines" in empty
    assert "Invoice number" not in empty
    assert any("Nobody has checked" in t for t in texts)


def test_not_verified_is_there_for_free_text_too(tmp_path):
    mod = _load_module(tmp_path)
    texts = _texts(mod._unverified_section("# Summary\nAll fine.", None))
    assert texts[0] == "Not verified"
    assert not any(t.startswith("Not found in the source") for t in texts)
    assert any("Nobody has checked" in t for t in texts)


def test_a_report_with_flags_still_renders(tmp_path):
    write = _load_renderer(tmp_path)
    out = tmp_path / "flags.pdf"
    write(
        [{"po": "PO-1", "total": None}],
        out,
        title="Orders",
        unverified=["Two sources disagree on the total of PO-1"],
    )
    assert _is_pdf(out)
