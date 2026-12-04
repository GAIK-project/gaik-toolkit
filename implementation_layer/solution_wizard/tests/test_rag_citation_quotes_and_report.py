"""The RAG PoC's citations quote the part of a passage the answer rests on, and its
PDF report shows them in full.

A citation's quote was the first 300 characters of the retrieved passage, which can
leave out the sentence the answer rests on. In the PDF report the citations sat in
a table wider than its cell, so quotes ran past the page's edge; six citations made
one table row taller than a page and no PDF was written; and an answer that cites
nothing, such as a correct refusal, was listed as "Not found in the source, left
empty: Citations".

The scaffolded entrypoint runs as a subprocess against a stub ``gaik``, so no model
is called.
"""

import base64
import importlib.util
import json
import os
import re
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from solution_wizard.blueprint import Blueprint
from solution_wizard.scaffolder import scaffold_poc

EXAMPLES = Path(__file__).parent.parent / "examples"
PDF_TEMPLATE = Path(__file__).parent.parent / "templates" / "poc" / "_common" / "pdf_report.py.tmpl"

#: A passage whose sentence about the fee comes after its first 300 characters.
PASSAGE = (
    "The enrolment period runs from August to September each year and is open to every "
    "admitted student. Students enrol through the student portal with their university "
    "account. The portal shows the courses that are open for the coming term, with their "
    "teaching times and the number of places that are still free. Questions about the "
    "portal go to the study office, which answers within two working days. "
    "A late enrolment costs a fee of 50 euros."
)
LABEL = "[guide.pdf, page 2]"
#: The answer that cites PASSAGE: its second sentence rests on the passage's last one.
ANSWER = "You enrol through the portal. A late enrolment costs 50 euros " + LABEL + "."

_STUBS = {
    "gaik/__init__.py": "",
    "gaik/software_components/__init__.py": "",
    "gaik/software_components/llm/__init__.py": (
        "def get_llm_config(provider, **settings):\n"
        "    config = {'provider': provider, **settings}\n"
        "    config.setdefault('embedding_model', 'stub-embedding')\n"
        "    return config\n"
        "\n"
        "\n"
        "class ContentBlockedError(RuntimeError):\n"
        "    def __init__(self, provider, model, reason, detail='', refusal_text=''):\n"
        "        self.reason = reason\n"
        "        super().__init__(f'{provider} model {model}: blocked')\n"
    ),
    "gaik/software_components/llm/providers.py": "def resolve_provider(name):\n    return name\n",
    "gaik/software_modules/__init__.py": "",
    # STUB_CITATIONS is how many passages the answer cites; 0 is a refusal.
    "gaik/software_modules/RAG_workflow.py": (
        "import os\n"
        "\n"
        f"PASSAGE = {PASSAGE!r}\n"
        f"LABEL = {LABEL!r}\n"
        f"ANSWER = {ANSWER!r}\n"
        "\n"
        "\n"
        "class _Chunk:\n"
        "    page_content = PASSAGE\n"
        "\n"
        "\n"
        "class _Citation:\n"
        "    def __init__(self, n):\n"
        "        self.reference = n\n"
        "        self.document_name = 'guide.pdf'\n"
        "        self.page_number = 2\n"
        "        self.label = LABEL\n"
        "        self.document = _Chunk()\n"
        "\n"
        "\n"
        "class _Result:\n"
        "    def __init__(self, cited):\n"
        "        self.documents = []\n"
        "        self.citations = [_Citation(n) for n in range(1, cited + 1)]\n"
        "        if cited:\n"
        "            self.answer = ANSWER\n"
        "        else:\n"
        "            self.answer = 'The documents do not say.'\n"
        "\n"
        "\n"
        "class RAGWorkflow:\n"
        "    def __init__(self, **settings):\n"
        "        pass\n"
        "\n"
        "    def index_documents(self, documents):\n"
        "        pass\n"
        "\n"
        "    def ask(self, query, stream=False):\n"
        "        if os.environ.get('STUB_BLOCKED'):\n"
        "            from gaik.software_components.llm import ContentBlockedError\n"
        "\n"
        "            raise ContentBlockedError('stub', 'stub-model', os.environ['STUB_BLOCKED'])\n"
        "        return _Result(int(os.environ.get('STUB_CITATIONS', '1')))\n"
    ),
}


def _scaffold(tmp_path: Path, output_types: list[str]) -> Path:
    data = json.loads((EXAMPLES / "rag_workflow_blueprint.json").read_text(encoding="utf-8"))
    data["technical_spec"]["output_types"] = output_types
    scaffold_poc(Blueprint.model_validate(data), tmp_path)
    for name, source in _STUBS.items():
        path = tmp_path / "stubs" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    poc_dir = tmp_path / "poc"
    (poc_dir / "sample_input").mkdir(exist_ok=True)
    (poc_dir / "sample_input" / "guide.pdf").write_bytes(b"%PDF-1.4\n")
    (poc_dir / "sample_input" / "questions.txt").write_text(
        "How much does a late enrolment cost?\n", encoding="utf-8"
    )
    return poc_dir


def _run(poc_dir: Path, cited: int) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "PYTHONPATH": str(poc_dir.parent / "stubs"),
        "PYTHONIOENCODING": "utf-8",
        "STUB_CITATIONS": str(cited),
    }
    return subprocess.run(
        [sys.executable, "run_poc.py"],
        cwd=poc_dir,
        env=env,
        input="",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )


def _citations(poc_dir: Path) -> list[dict]:
    results = json.loads((poc_dir / "output" / "session_results.json").read_text(encoding="utf-8"))
    return results[0]["citations"]


def test_a_citation_quotes_the_sentence_the_answer_rests_on_not_the_passage_start(tmp_path):
    poc = _scaffold(tmp_path, ["answer"])

    done = _run(poc, cited=1)

    assert done.returncode == 0, done.stderr
    quote = _citations(poc)[0]["quote"]
    assert "A late enrolment costs a fee of 50 euros." in quote
    assert not quote.startswith("The enrolment period runs")
    assert len(quote) <= 400


def test_a_citation_quote_is_the_passage_start_when_nothing_in_it_matches_the_answer(tmp_path):
    poc = _scaffold(tmp_path, ["answer"])
    stub = tmp_path / "stubs" / "gaik" / "software_modules" / "RAG_workflow.py"
    stub.write_text(
        stub.read_text(encoding="utf-8").replace(
            "self.answer = ANSWER", "self.answer = 'Kyllä ' + LABEL"
        ),
        encoding="utf-8",
    )

    done = _run(poc, cited=1)

    assert done.returncode == 0, done.stderr
    quote = _citations(poc)[0]["quote"]
    assert quote.startswith("The enrolment period runs from August")
    assert len(quote) <= 400


OTHER = "[prices.pdf, page 1]"
PORTAL = "The portal shows the courses that are open for the coming term, with teaching times."


@pytest.mark.parametrize(
    ("answer", "label"),
    [
        (f"A late enrolment costs 50 euros. {OTHER} {LABEL}", LABEL),
        (f"A late enrolment costs 50 euros. {OTHER}, {LABEL}", LABEL),
        # A document's name may hold brackets of its own.
        ("A late enrolment costs 50 euros. [guide [v2], page 2]", "[guide [v2], page 2]"),
        # A label that opens a list item or a heading cites what follows it only.
        (f"* {OTHER} {PORTAL}\n* {LABEL} Late enrolment: 50 euros.", LABEL),
        (f"{PORTAL}\n\n**{LABEL}** Late enrolment: 50 euros.", LABEL),
    ],
)
def test_a_label_after_the_full_stop_cites_the_sentence_before_it(tmp_path, answer, label):
    poc = _scaffold(tmp_path, ["answer"])
    stub = tmp_path / "stubs" / "gaik" / "software_modules" / "RAG_workflow.py"
    source = stub.read_text(encoding="utf-8")
    source = source.replace(f"ANSWER = {ANSWER!r}", f"ANSWER = {answer!r}")
    stub.write_text(source.replace(f"LABEL = {LABEL!r}", f"LABEL = {label!r}"), encoding="utf-8")

    done = _run(poc, cited=1)

    assert done.returncode == 0, done.stderr
    assert _citations(poc)[0]["quote"] == "A late enrolment costs a fee of 50 euros."


# ---------------------------------------------------------------------------
# PDF report
# ---------------------------------------------------------------------------


def _report(poc_dir: Path) -> bytes:
    """The report's page text: its content streams, decoded where ReportLab encoded them."""
    data = (poc_dir / "output" / "result_report.pdf").read_bytes()
    assert data.startswith(b"%PDF-")
    texts = []
    for stream in re.findall(rb"stream\r?\n(.*?)endstream", data, re.S):
        try:
            texts.append(zlib.decompress(base64.a85decode(stream.strip(), adobe=True)))
        except (ValueError, zlib.error):
            texts.append(stream)
    return b"\n".join(texts)


def test_six_citations_still_produce_a_pdf_report(tmp_path):
    pytest.importorskip("reportlab")
    poc = _scaffold(tmp_path, ["answer", "pdf"])

    done = _run(poc, cited=6)

    assert done.returncode == 0, done.stderr
    assert "PDF report generation failed" not in done.stdout
    assert _report(poc).count(b"(guide.pdf) Tj") == 6


def test_a_refusal_without_citations_is_not_listed_as_missing_source_data(tmp_path):
    pytest.importorskip("reportlab")
    poc = _scaffold(tmp_path, ["answer", "pdf"])

    done = _run(poc, cited=0)

    assert done.returncode == 0, done.stderr
    assert _citations(poc) == []
    report = _report(poc)
    assert b"Not found in the source" not in report
    assert b"cites no passage" in report


def test_a_reply_the_provider_declined_is_in_the_pdf_report_as_no_answer(tmp_path, monkeypatch):
    """gaik 0.13 raises ContentBlockedError for a declined reply; the report says so."""
    pytest.importorskip("reportlab")
    poc = _scaffold(tmp_path, ["answer", "pdf"])
    monkeypatch.setenv("STUB_BLOCKED", "refusal")

    done = _run(poc, cited=0)

    assert done.returncode == 0, done.stderr
    assert "PDF report generation failed" not in done.stdout
    assert b"No answer: the model declined to answer." in _report(poc)


def _load_pdf_report(tmp_path: Path):
    path = tmp_path / "pdf_report_widths.py"
    path.write_text(PDF_TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("pdf_report_widths", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _overflows(table, room: float) -> list[str]:
    """Every table, nested ones too, that is wider than the room it is drawn in."""
    found = (
        [f"{sum(table._colWidths):.0f} > {room:.0f}"] if sum(table._colWidths) > room + 0.5 else []
    )
    for row in table._cellvalues:
        for column, cell in enumerate(row):
            padding = table._cellStyles[0][column]
            inner = table._colWidths[column] - padding.leftPadding - padding.rightPadding
            for content in cell if isinstance(cell, (list, tuple)) else [cell]:
                if hasattr(content, "_colWidths"):
                    found += _overflows(content, inner)
    return found


def test_citation_quotes_in_the_pdf_fit_the_page_width(tmp_path):
    pytest.importorskip("reportlab")
    from reportlab.lib.units import mm

    module = _load_pdf_report(tmp_path)
    citation = {"document": "guide.pdf", "page": 2, "quote": PASSAGE[:400]}
    record = {"query": "Q?", "answer": "A.", "citations": [citation], "extra": {"note": [citation]}}
    frame = (210 - 36) * mm  # A4 less the report's margins

    story = module._render_structured([record])

    tables = [f for f in story if hasattr(f, "_colWidths")]
    assert tables
    assert [o for t in tables for o in _overflows(t, frame)] == []
