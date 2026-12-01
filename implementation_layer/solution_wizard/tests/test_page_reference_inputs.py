"""Declared lookup data reaches the page's run beside its primary document/audio."""

import json

import pytest
from solution_wizard.blueprint import Artifact, Blueprint
from test_package_test_page import EXAMPLES, Page, _scaffold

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
def test_uploaded_csv_is_read_by_the_run_beside_its_primary_input(tmp_path, example, primary):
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
