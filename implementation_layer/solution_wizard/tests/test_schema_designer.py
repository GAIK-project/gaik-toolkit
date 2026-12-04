"""Tests for SchemaDesigner (WP-2)."""

import ast
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from solution_wizard.schema_designer import (
    build_pydantic_model,
    build_requirements_json,
    build_requirements_text,
    write_extraction_requirements,
    write_schema_files,
)

SPEC_FULL = {
    "schema_name": "MaintenanceTicket",
    "fields": ["fault_description", "location", "urgency_level", "technician_name", "timestamp"],
    "field_types": {
        "fault_description": "string",
        "location": "string",
        "urgency_level": "string",
        "technician_name": "string",
        "timestamp": "datetime",
    },
    "required_fields": ["fault_description", "location", "urgency_level"],
    "optional_fields": ["technician_name", "timestamp"],
    "field_descriptions": {
        "fault_description": "Description of the fault observed",
        "urgency_level": "How urgent the fault is",
    },
    "allowed_values": {"urgency_level": ["low", "medium", "high", "critical"]},
    "missing_value_policy": 'Return an empty string ("") if the field is not present.',
}

SPEC_MINIMAL = {
    "schema_name": "SimpleOutput",
    "fields": ["name", "value"],
    "required_fields": ["name"],
}


# ---------------------------------------------------------------------------
# requirements text
# ---------------------------------------------------------------------------


def test_requirements_text_contains_all_fields():
    text = build_requirements_text(SPEC_FULL)
    for field in SPEC_FULL["fields"]:
        assert field in text


def test_requirements_text_marks_required_optional():
    text = build_requirements_text(SPEC_FULL)
    assert "REQUIRED" in text
    assert "OPTIONAL" in text


def test_requirements_text_includes_allowed_values():
    text = build_requirements_text(SPEC_FULL)
    assert "low" in text
    assert "critical" in text


def test_requirements_text_minimal():
    text = build_requirements_text(SPEC_MINIMAL)
    assert "name" in text
    assert "value" in text


# ---------------------------------------------------------------------------
# Pydantic model generation
# ---------------------------------------------------------------------------


def test_pydantic_model_parses():
    src = build_pydantic_model(SPEC_FULL, "MaintenanceTicket")
    ast.parse(src)  # should not raise


def test_pydantic_model_required_fields_not_optional():
    src = build_pydantic_model(SPEC_FULL, "MaintenanceTicket")
    # Required fields should not have Optional wrapper
    assert "fault_description:" in src
    assert "location:" in src
    assert "urgency_level:" in src
    assert "Optional[str]" not in src.split("fault_description:")[1].split("\n")[0]


def test_pydantic_model_optional_fields_wrapped():
    src = build_pydantic_model(SPEC_FULL, "MaintenanceTicket")
    assert "Optional" in src
    assert "technician_name: Optional[str]" in src


def test_pydantic_model_enum_generated_for_allowed_values():
    src = build_pydantic_model(SPEC_FULL, "MaintenanceTicket")
    assert "Enum" in src
    assert "LOW" in src


def test_pydantic_model_field_descriptions_in_json_schema():
    """Field(description=...) must propagate into the JSON Schema properties."""
    src = build_pydantic_model(SPEC_FULL, "MaintenanceTicket")
    assert "Field(description=" in src or 'description="' in src


def test_safe_enum_member_names():
    """Enum member names for values with digits/special chars must be valid identifiers."""
    spec = {
        "schema_name": "Test",
        "fields": ["status"],
        "required_fields": ["status"],
        "allowed_values": {"status": ["1-open", "2-closed", "in progress", "N/A"]},
    }
    src = build_pydantic_model(spec, "Test")
    # Must parse without error
    ast.parse(src)
    # Digit-starting values must be prefixed so identifier is valid
    assert "V_1_OPEN" in src  # "1-open" -> "V_1_OPEN"
    assert "V_2_CLOSED" in src  # "2-closed" -> "V_2_CLOSED"
    assert "IN_PROGRESS" in src  # "in progress" -> "IN_PROGRESS"
    assert "N_A" in src  # "N/A" -> "N_A"


def test_pydantic_model_class_name():
    src = build_pydantic_model(SPEC_FULL, "MaintenanceTicket")
    assert "class MaintenanceTicket(BaseModel):" in src


def test_pydantic_model_minimal():
    src = build_pydantic_model(SPEC_MINIMAL, "SimpleOutput")
    ast.parse(src)
    assert "class SimpleOutput(BaseModel):" in src


def test_pydantic_model_runtime_instantiable():
    src = build_pydantic_model(SPEC_FULL, "MaintenanceTicket")
    ns = {}
    exec(compile(src, "<test>", "exec"), ns)
    cls = ns["MaintenanceTicket"]
    instance = cls(
        fault_description="pump broken",
        location="hall A",
        urgency_level="low",
    )
    assert instance.fault_description == "pump broken"
    assert instance.technician_name is None


# ---------------------------------------------------------------------------
# requirements.json
# ---------------------------------------------------------------------------


def test_requirements_json_structure():
    data = build_requirements_json(SPEC_FULL, "test_uc", "MaintenanceTicket")
    assert data["model_name"] == "MaintenanceTicket"
    assert "requirements" in data
    req = data["requirements"]
    assert req["use_case_name"] == "test_uc"
    names = [f["field_name"] for f in req["fields"]]
    assert "fault_description" in names
    assert "technician_name" in names


def test_requirements_json_required_flag():
    data = build_requirements_json(SPEC_FULL, "test_uc", "MaintenanceTicket")
    by_name = {f["field_name"]: f for f in data["requirements"]["fields"]}
    assert by_name["fault_description"]["required_in_output"] is True
    assert by_name["technician_name"]["required_in_output"] is False


# ---------------------------------------------------------------------------
# File writing
# ---------------------------------------------------------------------------


def test_write_schema_files_correct_filenames(tmp_path):
    """load_schema(schema_dir, 'output_schema') expects output_schema_requirements.json."""
    write_schema_files(SPEC_FULL, "MaintenanceTicket", tmp_path, "test_uc")
    assert (tmp_path / "schemas" / "output_schema.py").exists()
    assert (tmp_path / "schemas" / "output_schema_requirements.json").exists()


def test_write_schema_files_requirements_payload(tmp_path):
    """Payload must match load_schema() contract."""
    write_schema_files(SPEC_FULL, "MaintenanceTicket", tmp_path, "test_uc")
    data = json.loads((tmp_path / "schemas" / "output_schema_requirements.json").read_text())
    assert data["model_name"] == "MaintenanceTicket"
    req = data["requirements"]
    assert "use_case_name" in req
    assert "fields" in req
    for f in req["fields"]:
        for key in ("field_name", "field_type", "required_in_output", "nullable"):
            assert key in f, f"Missing key '{key}' in field spec"


def test_write_schema_files_allowed_types(tmp_path):
    """field_type must be one of AllowedTypes accepted by FieldSpec."""
    allowed = {"str", "int", "float", "bool", "list[str]", "date", "decimal", "list[dict]"}
    write_schema_files(SPEC_FULL, "MaintenanceTicket", tmp_path, "test_uc")
    data = json.loads((tmp_path / "schemas" / "output_schema_requirements.json").read_text())
    for f in data["requirements"]["fields"]:
        assert f["field_type"] in allowed, f"Unexpected field_type: {f['field_type']}"


def test_write_schema_files_output_schema_json(tmp_path):
    write_schema_files(SPEC_FULL, "MaintenanceTicket", tmp_path, "test_uc")
    json_path = tmp_path / "schemas" / "output_schema.json"
    if json_path.exists():
        schema = json.loads(json_path.read_text())
        assert "properties" in schema or "title" in schema


def test_designed_schema_loads_as_data_without_running_its_python_file(tmp_path):
    pytest.importorskip("fitz")
    pytest.importorskip("gaik.software_components.extractor.saved_schema")
    from gaik.software_modules.documents_to_structured_data.pipeline import (
        DocumentsToStructuredData,
    )

    write_schema_files(SPEC_FULL, "MaintenanceTicket", tmp_path, "test_uc")
    schemas = tmp_path / "schemas"
    assert (schemas / "output_schema_model.json").exists()
    expected = json.loads((schemas / "output_schema.json").read_text())
    marker = tmp_path / "marker.txt"
    (schemas / "output_schema.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n"
    )

    pipeline = object.__new__(DocumentsToStructuredData)
    model, _ = pipeline.load_schema(schemas, "output_schema")

    assert not marker.exists()
    assert model.__name__ == "MaintenanceTicket"
    assert model.model_json_schema() == expected


def test_an_allowed_value_that_becomes_an_underscore_name_is_saved_as_data(tmp_path):
    pytest.importorskip("gaik.software_components.extractor.saved_schema")
    from gaik.software_components.extractor.saved_schema import read_model_file

    spec = {
        "schema_name": "Test",
        "fields": ["status"],
        "required_fields": ["status"],
        "allowed_values": {"status": ["-", "_x", "-x-", "open"]},
    }
    write_schema_files(spec, "Test", tmp_path, "test_uc")

    src = (tmp_path / "schemas" / "output_schema.py").read_text()
    ast.parse(src)
    model = read_model_file(tmp_path / "schemas" / "output_schema_model.json")
    enum_cls = model.model_fields["status"].annotation
    assert [m.value for m in enum_cls] == ["-", "_x", "-x-", "open"]
    assert not any(m.name.startswith("_") for m in enum_cls)


def test_allowed_values_that_give_the_same_member_name_are_all_kept(tmp_path):
    pytest.importorskip("gaik.software_components.extractor.saved_schema")
    from gaik.software_components.extractor.saved_schema import read_model_file

    spec = {
        "schema_name": "Test",
        "fields": ["status"],
        "required_fields": ["status"],
        "allowed_values": {"status": ["a b", "a-b", "a_b", "a b"]},
    }
    write_schema_files(spec, "Test", tmp_path, "test_uc")

    schemas = tmp_path / "schemas"
    model = read_model_file(schemas / "output_schema_model.json")
    saved = [(m.name, m.value) for m in model.model_fields["status"].annotation]
    assert saved == [("A_B", "a b"), ("A_B_2", "a-b"), ("A_B_3", "a_b")]
    namespace: dict = {}
    exec(compile((schemas / "output_schema.py").read_text(), "output_schema.py", "exec"), namespace)
    assert [(m.name, m.value) for m in namespace["StatusEnum"]] == saved


def test_fields_that_give_the_same_enum_name_keep_their_own_members(tmp_path):
    pytest.importorskip("gaik.software_components.extractor.saved_schema")
    from gaik.software_components.extractor.saved_schema import read_model_file

    spec = {
        "schema_name": "Test",
        "fields": ["a1_b", "a1b"],
        "required_fields": ["a1_b", "a1b"],
        "allowed_values": {"a1_b": ["x"], "a1b": ["y"]},
    }
    write_schema_files(spec, "Test", tmp_path, "test_uc")

    schemas = tmp_path / "schemas"
    model = read_model_file(schemas / "output_schema_model.json")
    first = model.model_fields["a1_b"].annotation
    second = model.model_fields["a1b"].annotation
    assert (first.__name__, [m.value for m in first]) == ("A1BEnum", ["x"])
    assert (second.__name__, [m.value for m in second]) == ("A1B2Enum", ["y"])
    src = (schemas / "output_schema.py").read_text()
    assert "class A1BEnum(str, Enum):" in src and "class A1B2Enum(str, Enum):" in src


def test_without_the_saved_format_an_earlier_model_file_is_removed(tmp_path, monkeypatch):
    pytest.importorskip("gaik.software_components.extractor.saved_schema")
    write_schema_files(SPEC_MINIMAL, "SimpleOutput", tmp_path, "test_uc")
    model_path = tmp_path / "schemas" / "output_schema_model.json"
    assert model_path.exists()

    # An older gaik has no saved_schema module: importing it fails.
    monkeypatch.setitem(sys.modules, "gaik.software_components.extractor.saved_schema", None)
    written = write_schema_files(SPEC_FULL, "MaintenanceTicket", tmp_path, "test_uc")

    assert not model_path.exists()
    assert "output_schema_model.json" not in written


def test_a_designed_schema_the_saved_format_refuses_leaves_the_folder_as_it_was(
    tmp_path, monkeypatch
):
    saved_schema = pytest.importorskip("gaik.software_components.extractor.saved_schema")
    write_schema_files(SPEC_MINIMAL, "SimpleOutput", tmp_path, "test_uc")
    schemas = tmp_path / "schemas"
    before = {p.name: p.read_bytes() for p in schemas.iterdir()}

    def refuse(model):
        raise saved_schema.SavedSchemaError("refused for the test")

    monkeypatch.setattr(saved_schema, "describe_model", refuse)
    with pytest.raises(saved_schema.SavedSchemaError):
        write_schema_files(SPEC_FULL, "MaintenanceTicket", tmp_path, "test_uc")

    assert {p.name: p.read_bytes() for p in schemas.iterdir()} == before


def test_write_extraction_requirements(tmp_path):
    path = write_extraction_requirements(SPEC_FULL, tmp_path)
    assert path.exists()
    content = path.read_text()
    assert "fault_description" in content
