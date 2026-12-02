"""Declared lookup data reaches the page's run beside its primary document/audio."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).parent))

from solution_wizard.blueprint import Artifact, Blueprint  # noqa: E402
from test_package_test_page import EXAMPLES, Page, _scaffold  # noqa: E402

PATTERNS = [
    ("document_extraction_blueprint.json", "invoice.pdf"),
    ("incident_reporting_blueprint.json", "report.wav"),
    ("rag_workflow_blueprint.json", "policy.pdf"),
]


def blueprint(example, declaration="input_types", kind="csv"):
    bp = Blueprint.from_file(EXAMPLES / example)
    if declaration == "input_types":
        bp.technical_spec["input_types"] = [*bp.technical_spec["input_types"], kind, kind]
    else:
        bp.artifacts["client_reference"] = Artifact(type=kind, source="user_upload", optional=False)
    return bp


@pytest.mark.parametrize("example,primary", PATTERNS)
@pytest.mark.parametrize("declaration", ["input_types", "artifact"])
@pytest.mark.parametrize("kind,extension", [("csv", ".csv"), ("xlsx", ".xlsx"), ("json", ".json")])
def test_pattern_page_includes_declared_lookup_data(
    tmp_path, example, primary, declaration, kind, extension
):
    poc = _scaffold(tmp_path, blueprint(example, declaration, kind))
    described = json.loads((poc / "ui/solution.json").read_text(encoding="utf-8"))
    references = [i for i in described["inputs"] if extension in i["extensions"]]
    assert len(references) == 1
    assert references[0]["multiple"] is True
    assert primary.rsplit(".", 1)[-1] in {
        ext.lstrip(".") for ext in described["inputs"][0]["extensions"]
    }
    assert all(i["extensions"] for i in described["inputs"])


@pytest.mark.parametrize("example,primary", PATTERNS)
def test_uploaded_csv_reaches_the_run_beside_its_primary_input(tmp_path, example, primary):
    served = Page(_scaffold(tmp_path, blueprint(example)))
    (served.poc / "run_poc.py").write_text(
        "import csv, json\n"
        "from pathlib import Path\n"
        "with Path('sample_input/clients.csv').open() as source:\n"
        "    client = next(csv.DictReader(source))\n"
        f"assert Path('sample_input/{primary}').read_bytes() == b'primary input'\n"
        "Path('output/client_result.json').write_text(json.dumps(client))\n",
        encoding="utf-8",
    )
    try:
        status, answer = served.run(
            files=[(primary, b"primary input"), ("clients.csv", b"id,name\nC17,Example Client\n")],
            question="Find client C17",
        )
        assert status == 200 and answer["ok"], answer
        assert answer["result"] == {"id": "C17", "name": "Example Client"}
        status, refused = served.run(
            files=[(primary, b"primary input"), ("payload.exe", b"refused")]
        )
        assert status == 400 and refused["error"]["code"] == "bad_extension"
    finally:
        served.close()


@pytest.mark.parametrize("example,primary", PATTERNS)
def test_undeclared_lookup_data_remains_refused(tmp_path, example, primary):
    served = Page(_scaffold(tmp_path, Blueprint.from_file(EXAMPLES / example)))
    try:
        status, answer = served.run(files=[(primary, b"primary"), ("clients.csv", b"id,name\n")])
        assert status == 400 and answer["error"]["code"] == "bad_extension"
    finally:
        served.close()


def test_generated_lookup_shaped_outputs_and_unknown_types_do_not_widen_uploads(tmp_path):
    bp = Blueprint.from_file(EXAMPLES / "document_extraction_blueprint.json")
    bp.technical_spec["input_types"].append("custom_unknown_type")
    bp.artifacts["generated_table"] = Artifact(
        type="csv", source="generated", produced_by=bp.workflow.steps[-1].id, optional=False
    )
    described = json.loads(
        (_scaffold(tmp_path, bp) / "ui/solution.json").read_text(encoding="utf-8")
    )
    assert all(i["extensions"] for i in described["inputs"])
    assert ".csv" not in {ext for i in described["inputs"] for ext in i["extensions"]}


@pytest.mark.parametrize("example,primary", PATTERNS)
def test_a_lookup_file_alone_is_refused(tmp_path, example, primary):
    served = Page(_scaffold(tmp_path, blueprint(example)))
    try:
        status, refused = served.run(
            files=[("clients.csv", b"id,name\n")], question="Find client C17"
        )
        assert status == 400 and refused["error"]["code"] == "no_primary", refused
    finally:
        served.close()


def test_an_example_lookup_is_no_document_to_ask_of(tmp_path):
    poc = _scaffold(tmp_path, blueprint("rag_workflow_blueprint.json"))
    (poc / "sample_input").mkdir(exist_ok=True)
    for path in (poc / "sample_input").iterdir():
        path.unlink()
    (poc / "sample_input" / "clients.csv").write_text("id,name\n", encoding="utf-8")
    served = Page(poc)
    try:
        status, refused = served.run(question="Find client C17")
        assert status == 400 and refused["error"]["code"] == "no_documents", refused
    finally:
        served.close()


@pytest.mark.parametrize("example,primary", PATTERNS[:2])
def test_a_second_main_file_is_refused_where_the_run_reads_one(tmp_path, example, primary):
    served = Page(_scaffold(tmp_path, blueprint(example)))
    try:
        second = f"b_{primary}"
        status, refused = served.run(
            files=[(primary, b"first"), (second, b"second"), ("clients.csv", b"id\n")]
        )
        assert status == 400 and refused["error"]["code"] == "one_file", refused
        assert primary in refused["error"]["message"] and second in refused["error"]["message"]
        # Several lookups beside one main file are taken.
        status, answer = served.run(
            files=[(primary, b"first"), ("a.csv", b"id\n"), ("b.csv", b"id\n")]
        )
        assert status == 200, answer
    finally:
        served.close()


def test_an_input_that_takes_any_file_takes_a_second_one_too(tmp_path):
    poc = _scaffold(tmp_path, blueprint("document_extraction_blueprint.json"))
    path = poc / "ui/solution.json"
    described = json.loads(path.read_text(encoding="utf-8"))
    described["inputs"].append({"kind": "file", "label": "Any", "extensions": [], "multiple": True})
    path.write_text(json.dumps(described), encoding="utf-8")
    served = Page(poc)
    try:
        # The page keeps both, as two inputs take a .pdf: the server takes both too.
        status, answer = served.run(files=[("a.pdf", b"one"), ("b.pdf", b"two")])
        assert status == 200, answer
    finally:
        served.close()


def test_an_input_of_any_file_that_takes_one_refuses_a_second(tmp_path):
    poc = _scaffold(tmp_path, blueprint("document_extraction_blueprint.json"))
    path = poc / "ui/solution.json"
    described = json.loads(path.read_text(encoding="utf-8"))
    described["inputs"] = [{"kind": "file", "label": "Any", "extensions": [], "multiple": False}]
    path.write_text(json.dumps(described), encoding="utf-8")
    served = Page(poc)
    try:
        # The page keeps the last one: the server refuses two.
        status, refused = served.run(files=[("a.pdf", b"one"), ("b.txt", b"two")])
        assert status == 400 and refused["error"]["code"] == "one_file", refused
    finally:
        served.close()


def test_a_search_still_takes_several_documents(tmp_path):
    served = Page(_scaffold(tmp_path, blueprint("rag_workflow_blueprint.json")))
    try:
        status, answer = served.run(
            files=[("a.pdf", b"%PDF"), ("b.pdf", b"%PDF"), ("clients.csv", b"id\n")],
            question="Find client C17",
        )
        assert status == 200, answer
        assert {"a.pdf", "b.pdf", "clients.csv"} <= set(answer["result"]["seen"])
    finally:
        served.close()


def test_the_original_is_shown_also_with_a_lookup_beside_it(tmp_path):
    served = Page(_scaffold(tmp_path, blueprint("document_extraction_blueprint.json")))
    try:
        status, answer = served.run(files=[("invoice.pdf", b"%PDF"), ("clients.csv", b"id,name\n")])
        assert status == 200, answer
        assert [i["name"] for i in answer["inputs"]] == ["invoice.pdf"]
    finally:
        served.close()


def _generic(input_types):
    from test_hybrid_generic import _hybrid_blueprint

    bp = _hybrid_blueprint()
    bp.technical_spec["input_types"] = input_types
    bp.technical_spec["ui"] = {"include": True}
    bp.artifacts["client_reference"] = Artifact(type="csv", source="user_upload", optional=False)
    return bp


def test_a_lookup_artifact_does_not_narrow_a_generic_package_to_lookup_files(tmp_path):
    poc = _scaffold(tmp_path, _generic([]))
    described = json.loads((poc / "ui/solution.json").read_text(encoding="utf-8"))
    # No input type is declared: any file, so the package's own document is taken.
    assert [i["extensions"] for i in described["inputs"]] == [[]]


def test_a_generic_package_takes_its_tables_alone(tmp_path):
    poc = _scaffold(tmp_path, _generic(["pdf"]))
    described = json.loads((poc / "ui/solution.json").read_text(encoding="utf-8"))
    assert {i["kind"] for i in described["inputs"]} == {"document", "table"}
    # A pipeline the agent wires decides itself what it needs: nothing is a mere lookup.
    served = Page(poc)
    try:
        status, answer = served.run(files=[("clients.csv", b"id,name")])
        assert status == 200, answer
    finally:
        served.close()


def test_a_generic_package_of_tables_only_still_says_so(tmp_path):
    bp = _generic([])
    bp.artifacts = {"client_reference": bp.artifacts["client_reference"]}
    described = json.loads(
        (_scaffold(tmp_path, bp) / "ui/solution.json").read_text(encoding="utf-8")
    )
    assert [i["extensions"] for i in described["inputs"]] == [[".csv", ".xlsx"]]


def test_typed_text_goes_with_a_lookup_file(tmp_path):
    poc = _scaffold(tmp_path, _generic(["text"]))
    path = poc / "ui/solution.json"
    described = json.loads(path.read_text(encoding="utf-8"))
    for item in described["inputs"]:
        item["reference"] = item["kind"] == "table"
    path.write_text(json.dumps(described), encoding="utf-8")
    served = Page(poc)
    try:
        status, answer = served.run(files=[("clients.csv", b"id,name")], text="Client C17")
        assert status == 200, answer
        status, refused = served.run(files=[("clients.csv", b"id,name")])
        assert status == 400 and refused["error"]["code"] == "no_primary", refused
    finally:
        served.close()
