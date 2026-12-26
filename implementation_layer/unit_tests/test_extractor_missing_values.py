"""A required value the document lacks leaves an empty field, not a failed run (offline)."""

import json
import logging
from datetime import date
from decimal import Decimal

import pytest
from gaik.software_components.extractor import (
    ChildRequirements,
    CompositeExtractionRequirements,
    DataExtractor,
    ExtractionRequirements,
    FieldSpec,
    create_extraction_model,
)
from gaik.software_components.extractor.missing_values import accept_missing_values
from gaik.software_components.llm import ProviderClient
from gaik.software_components.llm.base import UsageCounter
from gaik.software_components.source_tracing import SourceTracing
from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model, field_validator


class _Model(ProviderClient):
    """A provider that validates prepared answers, as the real adapters do."""

    provider = "openai_compatible"

    def __init__(self, *answers):
        self.model = "test-model"
        self.usage = UsageCounter()
        self.answers = list(answers)
        self.formats = []

    def chat_parsed(self, messages, response_format, **kwargs):
        self.formats.append(response_format)
        self.usage.add({"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return response_format.model_validate_json(json.dumps(answer))

    def _unused(self, *args, **kwargs):
        raise AssertionError("not used")

    chat = chat_stream = chat_with_tools = embed = _unused


_Model.__abstractmethods__ = frozenset()


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)


def _extractor(*answers, strict=False) -> DataExtractor:
    extractor = DataExtractor.__new__(DataExtractor)
    extractor.config, extractor.model = {"model": "test-model"}, "test-model"
    extractor.temperature, extractor.reasoning_effort = 0.0, None
    extractor.strict = strict
    extractor.client = _Model(*answers)
    return extractor


def _field(name, field_type="str", **options) -> FieldSpec:
    return FieldSpec(field_name=name, field_type=field_type, description=name, **options)


def _fields(*fields) -> ExtractionRequirements:
    return ExtractionRequirements(use_case_name="visit", fields=list(fields))


def _run(extractor, requirements, model=None, documents=("doc",)):
    return extractor.extract_with_usage(
        extraction_model=model or create_extraction_model(requirements),
        requirements=requirements,
        user_requirements="Extract the fields",
        documents=list(documents),
    )


@pytest.mark.parametrize("answer", [{"name": "A", "x": None}, {"name": "A"}])
@pytest.mark.parametrize(
    ("spec", "empty"),
    [
        (_field("x"), ""),
        (_field("x", "date"), ""),
        (_field("x", enum=["low", "high"]), ""),
        (_field("x", "decimal"), None),
        (_field("x", "bool"), None),
    ],
)
def test_a_missing_required_value_is_left_empty_and_named(answer, spec, empty):
    result = _run(_extractor(answer, answer), _fields(_field("name"), spec))
    assert result.data == [{"name": "A", "x": empty}]
    assert result.missing_required == [["x"]]


def test_an_empty_text_is_named_as_well():
    result = _run(_extractor({"x": ""}), _fields(_field("x")))
    assert (result.data, result.missing_required) == ([{"x": ""}], [["x"]])


def test_a_null_list_is_an_empty_list_and_named_but_an_empty_list_is_an_answer():
    requirements = _fields(_field("name"), _field("x", "list[str]"))
    null = {"name": "A", "x": None}
    result = _run(_extractor(null, null), requirements)
    assert (result.data, result.missing_required) == ([{"name": "A", "x": []}], [["x"]])
    result = _run(_extractor({"name": "A", "x": []}), requirements)
    assert result.missing_required == [[]]


def test_a_stated_default_is_used_and_not_named():
    requirements = _fields(_field("x", default="N/A", has_explicit_default=True))
    result = _run(_extractor({"x": None}, {"x": None}), requirements)
    assert (result.data, result.missing_required) == ([{"x": "N/A"}], [[]])


def test_a_field_that_may_be_null_is_not_named():
    result = _run(_extractor({"x": None}), _fields(_field("x", nullable=True)))
    assert (result.data, result.missing_required) == ([{"x": None}], [[]])


def test_the_other_documents_are_still_extracted():
    extractor = _extractor({"x": "a"}, {"x": None}, {"x": None}, {"x": "c"})
    result = _run(extractor, _fields(_field("x")), documents=("1", "2", "3"))
    assert result.data == [{"x": "a"}, {"x": ""}, {"x": "c"}]
    assert result.missing_required == [[], ["x"], []]


def test_the_model_is_asked_once_more_and_both_calls_are_counted():
    extractor = _extractor({"x": None}, {"x": "found"})
    result = _run(extractor, _fields(_field("x")))
    assert (result.data, result.missing_required) == ([{"x": "found"}], [[]])
    assert result.usage.total_tokens == 30


def test_the_more_complete_of_two_answers_is_used():
    requirements = _fields(_field("x"), _field("y"))
    extractor = _extractor({"x": "a", "y": None}, {"x": None, "y": None})
    assert _run(extractor, requirements).data == [{"x": "a", "y": ""}]
    # A second answer that is wrong in another way does not lose the first one.
    wrong = {"x": "a", "y": ["no text"]}
    extractor = _extractor({"x": "a", "y": None}, wrong, wrong)
    assert _run(extractor, requirements).data == [{"x": "a", "y": ""}]


def test_a_failed_second_call_does_not_lose_the_first_answer():
    extractor = _extractor({"x": "a", "y": None}, RuntimeError("the service is busy"))
    result = _run(extractor, _fields(_field("x"), _field("y")))
    assert (result.data, result.missing_required) == ([{"x": "a", "y": ""}], [["y"]])


def test_a_row_of_a_nested_list_keeps_its_other_values():
    requirements = _fields(_field("item"), _field("price", "decimal"))
    row = create_extraction_model(requirements)
    model = create_model("Rows", items=(list[row], ...))
    answer = {"items": [{"item": "bolt", "price": "2.50"}, {"item": None, "price": "3"}]}
    result = _run(_extractor(answer, answer), requirements, model)
    assert result.data == [
        {
            "items": [
                {"item": "bolt", "price": Decimal("2.50")},
                {"item": "", "price": Decimal("3")},
            ]
        }
    ]
    assert result.missing_required == [["items[1].item"]]


def test_a_parent_with_rows_names_the_fields_of_both():
    parent, rows = _fields(_field("number")), _fields(_field("item"))
    requirements = CompositeExtractionRequirements(
        parent_requirements=parent,
        children=[
            ChildRequirements(container_name="lines", container_description="l", requirements=rows)
        ],
    )
    model = create_model(
        "Order",
        __base__=create_extraction_model(parent),
        lines=(list[create_extraction_model(rows)], ...),
    )
    answer = {"number": None, "lines": [{"item": "bolt"}, {}]}
    result = _run(_extractor(answer, answer), requirements, model)
    assert result.data == [{"number": "", "lines": [{"item": "bolt"}, {"item": ""}]}]
    assert result.missing_required == [["number", "lines[1].item"]]


class _Visit(BaseModel):
    """A handwritten model with its own rules."""

    model_config = ConfigDict(extra="forbid")

    number: str = Field(min_length=1)
    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    amount: Decimal
    note: str | None = None

    @field_validator("number")
    @classmethod
    def _upper(cls, value: str) -> str:
        return value.upper()


_VISIT_FIELDS = _fields(_field("number"), _field("day", "date"))


def test_a_handwritten_model_that_refuses_an_empty_text():
    answer = {"number": "", "day": "2026-01-02", "amount": "5"}
    result = _run(_extractor(answer, answer), _VISIT_FIELDS, _Visit)
    # The rules and types of the other fields still hold.
    assert result.data == [
        {"number": "", "day": "2026-01-02", "amount": Decimal("5"), "note": None}
    ]
    assert result.missing_required == [["number"]]


def test_a_required_field_without_a_field_spec_is_named_too():
    answer = {"number": "a1", "day": "2026-01-02", "amount": None}
    result = _run(_extractor(answer, answer), _VISIT_FIELDS, _Visit)
    assert result.data[0]["number"] == "A1"
    assert result.data[0]["amount"] is None
    assert result.missing_required == [["amount"]]


@pytest.mark.parametrize(
    "answer",
    [
        {"number": "a1", "day": "next week", "amount": "5"},
        {"number": "", "day": "2026-01-02", "amount": "a lot"},
        {"number": "", "day": "2026-01-02", "amount": "5", "unknown": "key"},
    ],
)
def test_an_answer_that_is_wrong_in_another_way_still_raises(answer):
    with pytest.raises(ValidationError):
        _run(_extractor(answer, answer), _VISIT_FIELDS, _Visit)


class _StrictVisit(BaseModel):
    model_config = ConfigDict(strict=True)

    name: str
    day: date
    amount: Decimal


_STRICT_FIELDS = _fields(_field("name"), _field("day", "date"), _field("amount", "decimal"))


def test_a_model_in_pydantic_strict_mode_reads_dates_and_decimals_from_json():
    complete = {"name": "A", "day": "2026-01-02", "amount": "5.10"}
    extractor = _extractor(complete)
    result = _run(extractor, _STRICT_FIELDS, _StrictVisit)
    assert result.data[0]["amount"] == Decimal("5.10")
    assert str(result.data[0]["day"]) == "2026-01-02"
    assert len(extractor.client.formats) == 1  # accepted the first time

    lacking = {**complete, "name": None}
    result = _run(_extractor(lacking, lacking), _STRICT_FIELDS, _StrictVisit)
    assert result.data[0]["name"] == ""
    assert result.data[0]["amount"] == Decimal("5.10")
    assert result.missing_required == [["name"]]


@pytest.mark.parametrize("answer", [{"items": None}, {}])
def test_a_missing_list_of_rows_is_an_empty_list(answer):
    requirements = _fields(_field("item"), _field("price", "decimal"))
    model = create_model("Rows", items=(list[create_extraction_model(requirements)], ...))
    result = _run(_extractor(answer, answer), requirements, model)
    assert (result.data, result.missing_required) == ([{"items": []}], [["items"]])


@pytest.mark.parametrize("value", ["", None])
def test_an_unknown_key_without_a_value_is_refused_too(value):
    answer = {"x": "a", "other": value}
    with pytest.raises(ValidationError):
        _run(_extractor(answer, answer), _fields(_field("x")))


class _Invoice(BaseModel):
    """Pydantic's default: extra keys are ignored."""

    invoice_number: str
    total: str


_INVOICE_FIELDS = _fields(_field("invoice_number"), _field("total"))


@pytest.mark.parametrize(
    "answer",
    [
        {"invoiceNumber": "INV-1", "total": "5"},
        {"invoice_number": None, "invoiceNumber": "INV-1", "total": "5"},
    ],
)
def test_a_value_under_another_key_is_not_dropped_unseen(answer):
    with pytest.raises(ValidationError):
        _run(_extractor(answer, answer), _INVOICE_FIELDS, _Invoice)

    rows = create_model("Rows", items=(list[_Invoice], ...))
    answer = {"items": [{"invoice_number": "INV-0", "total": "1"}, answer]}
    with pytest.raises(ValidationError):
        _run(_extractor(answer, answer), _INVOICE_FIELDS, rows)


def test_an_empty_extra_key_does_not_matter_to_a_model_that_ignores_it():
    answer = {"total": "5", "note": ""}
    result = _run(_extractor(answer, answer), _INVOICE_FIELDS, _Invoice)
    assert result.data == [{"invoice_number": "", "total": "5"}]


def test_a_model_that_keeps_extra_keys_keeps_the_other_value():
    model = create_model("Open", __config__=ConfigDict(extra="allow"), invoice_number=(str, ...))
    answer = {"invoiceNumber": "INV-1"}
    result = _run(_extractor(answer, answer), _fields(_field("invoice_number")), model)
    assert result.data == [{"invoice_number": "", "invoiceNumber": "INV-1"}]
    assert result.missing_required == [["invoice_number"]]


def test_an_alias_is_a_known_key():
    model = create_model(
        "Aliased", invoice_number=(str, Field(alias="invoiceNumber")), total=(str, ...)
    )
    answer = {"invoiceNumber": "INV-1", "total": None}
    result = _run(_extractor(answer, answer), _INVOICE_FIELDS, model)
    assert result.data == [{"invoice_number": "INV-1", "total": ""}]
    assert result.missing_required == [["total"]]


def test_strict_raises_for_a_missing_value():
    extractor = _extractor({"x": None}, {"x": None}, strict=True)
    with pytest.raises(ValidationError):
        _run(extractor, _fields(_field("x")))
    assert len(extractor.client.formats) == 2


def test_strict_is_a_constructor_option_and_off_by_default():
    config = {"use_azure": False, "api_key": "test", "model": "test-model"}
    assert DataExtractor(config).strict is False
    assert DataExtractor(config, strict=True).strict is True


def test_the_warning_names_fields_and_never_values(caplog):
    answer = {"name": "Secret Person", "x": None}
    with caplog.at_level(logging.WARNING):
        _run(_extractor(answer, answer), _fields(_field("name"), _field("x")))
    assert "left empty: x" in caplog.text
    assert "Secret" not in caplog.text


@pytest.mark.parametrize(
    "model", [_Visit, create_extraction_model(_fields(_field("x"), _field("y", "decimal")))]
)
def test_the_model_gets_the_same_schema(model):
    from openai.lib._parsing._completions import type_to_response_format_param

    accepting, _ = accept_missing_values(model)
    assert accepting is not model
    assert type_to_response_format_param(accepting) == type_to_response_format_param(model)


_Source = create_model("Source", field=(str, ...), page=(int, ...))
_SOURCES = [{"field": "x", "page": 1}]


@pytest.mark.parametrize(("x", "missing"), [("b", []), ("", ["x"]), (None, ["x"])])
def test_only_requested_fields_are_named_beside_an_extra_list(x, missing):
    model = create_model("Cited", name=(str, ...), x=(str, ...), field_sources=(list[_Source], ...))
    answer = {"name": "A", "x": x, "field_sources": _SOURCES}
    result = _run(_extractor(answer, answer), _fields(_field("name"), _field("x")), model)
    assert result.missing_required == [missing]


def test_only_requested_rows_are_named_beside_an_extra_list():
    row = create_model("Row", name=(str, ...), x=(str, ...))
    model = create_model("Cited", items=(list[row], ...), field_sources=(list[_Source], ...))
    answer = {"items": [{"name": "A", "x": ""}], "field_sources": _SOURCES}
    result = _run(_extractor(answer), _fields(_field("name"), _field("x")), model)
    assert result.missing_required == [["items[0].x"]]


_BLANK = {"name": "", "x": "", "row_id": 1}


@pytest.mark.parametrize("extra", [{}, {"field_sources": _SOURCES}])
@pytest.mark.parametrize(
    ("rows", "missing"),
    [
        ([_BLANK], ["items[0].name", "items[0].x"]),
        ([{"name": "A", "x": "b", "row_id": 1}, _BLANK], ["items[1].name", "items[1].x"]),
        ([{"name": None, "row_id": 1}], ["items[0].name", "items[0].x"]),
    ],
)
def test_a_blank_row_that_has_other_fields_is_named(rows, missing, extra):
    row = create_model("Row", name=(str, ...), x=(str, ...), row_id=(int, ...))
    lists = {"items": (list[row], ...)}
    if extra:
        lists["field_sources"] = (list[_Source], ...)
    answer = {"items": rows, **extra}
    requirements = _fields(_field("name"), _field("x"))
    result = _run(_extractor(answer, answer), requirements, create_model("Listed", **lists))
    assert result.missing_required == [missing]


def test_blank_rows_of_plain_dicts_are_named():
    model = create_model("Loose", items=(list[dict], ...))
    result = _run(_extractor({"items": [_BLANK]}), _fields(_field("name"), _field("x")), model)
    assert result.missing_required == [["items[0].name", "items[0].x"]]


def test_an_empty_row_list_names_nothing():
    row = create_model("Row", x=(str, ...))
    model = create_model("Rows", items=(list[row], ...))
    result = _run(_extractor({"items": []}), _fields(_field("x")), model)
    assert result.missing_required == [[]]


def test_a_field_beside_the_rows_is_named_once():
    row = create_model("Row", x=(str, ...))
    model = create_model("Order", customer=(str, ...), items=(list[row], ...))
    answer = {"customer": "", "items": [{"x": "a"}, {"x": ""}]}
    result = _run(_extractor(answer), _fields(_field("customer"), _field("x")), model)
    assert result.missing_required == [["customer", "items[1].x"]]


@pytest.mark.parametrize("evidence", ["", None])
def test_a_citation_is_not_a_requested_field(evidence):
    requirements = _fields(_field("name"), _field("quote"))
    model = create_extraction_model(requirements)
    task = SourceTracing().augment(model, "Extract the fields", source="text")
    citation = {"field": "name", "document": 1, "page": 1, "quote": evidence}
    answer = {"name": "Anna", "quote": "", "field_sources": {"items": [citation]}}
    result = _run(_extractor(answer, answer), requirements, task.model)
    assert result.missing_required == [["quote"]]


def test_a_requested_field_with_the_name_of_the_citations_is_named():
    answer = {"name": "Anna", "field_sources": ""}
    result = _run(_extractor(answer), _fields(_field("name"), _field("field_sources")))
    assert result.missing_required == [["field_sources"]]


def test_a_blank_field_in_the_rows_is_named_when_the_record_has_that_field_too():
    row = create_model("Row", name=(str, ...), x=(str, ...))
    model = create_model("Order", name=(str, ...), items=(list[row], ...))
    answer = {"name": "A", "items": [{"name": "", "x": "a"}]}
    result = _run(_extractor(answer), _fields(_field("name"), _field("x")), model)
    assert result.missing_required == [["items[0].name"]]


@pytest.mark.parametrize(
    ("rows", "missing"),
    [
        ([{"name": "Anna"}], []),
        ([{"name": ""}], ["field_sources[0].name"]),
        ([{"name": None}], ["field_sources[0].name"]),
        ([], []),
        (None, ["field_sources"]),
    ],
)
def test_a_requested_list_with_the_name_of_the_citations_is_checked(rows, missing):
    # The requirements of a repeated item name the fields of a row, not the list.
    requirements = _fields(_field("name"))
    row = create_extraction_model(requirements)
    model = create_model("People", field_sources=(list[row], ...))
    answer = {"field_sources": rows}
    result = _run(_extractor(answer, answer), requirements, model)
    assert result.missing_required == [missing]
