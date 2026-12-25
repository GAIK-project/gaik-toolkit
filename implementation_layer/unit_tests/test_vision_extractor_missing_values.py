"""A required value the files lack leaves an empty field, not a failed run (offline).

Each case runs on the built-in providers and on a shared client, with and without
verification, since the answer takes another way through the extractor in each.
"""

import json
import logging
from datetime import date
from decimal import Decimal

import pytest
from gaik.software_components.extractor import (
    ChildRequirements,
    CompositeExtractionRequirements,
    ExtractionRequirements,
    FieldSpec,
    create_extraction_model,
)
from gaik.software_components.llm import ProviderClient
from gaik.software_components.llm.base import UsageCounter
from gaik.software_components.source_tracing import SourceTracing
from gaik.software_components.vision_extractor import VisionExtractor
from PIL import Image
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    create_model,
    field_validator,
)


class _Model(ProviderClient):
    """A shared client that validates a prepared answer, as the real adapters do."""

    provider = "openai_compatible"

    def __init__(self, answer):
        self.model = "test-model"
        self.usage = UsageCounter()
        self.raw = None
        self.answer = answer
        self.formats = []

    def chat_parsed(self, messages, response_format, **kwargs):
        self.formats.append(response_format)
        return response_format.model_validate_json(json.dumps(self.answer))

    def close(self):
        pass

    def _unused(self, *args, **kwargs):
        raise AssertionError("not used")

    chat = chat_stream = chat_with_tools = embed = _unused


_Model.__abstractmethods__ = frozenset()


def _wrapped(data):
    """``data`` as a model answers it with verification: an envelope for each value but a list."""
    return {
        name: [_wrapped(row) for row in value]
        if isinstance(value, list) and value and isinstance(value[0], dict)
        else value
        if name in ("items", "lines", "tags", "field_sources")
        else {"value": value, "confidence_score": 0.9, "confidence_reason": "read"}
        for name, value in data.items()
    }


class _Route:
    """One way through the extractor; ``run`` gives the result for a model's answer."""

    def __init__(self, monkeypatch, tmp_path, shared, verified):
        self.monkeypatch, self.shared, self.verified = monkeypatch, shared, verified
        self.file = tmp_path / "scan.png"
        Image.new("RGB", (2, 2)).save(self.file)
        self.formats = []

    def run(self, answer, requirements, model=None, *, strict=False):
        answer = _wrapped(answer) if self.verified else answer
        options = {"include_verification": self.verified, "strict": strict}
        if self.shared:
            client = _Model(answer)
            self.formats = client.formats
            self.monkeypatch.setattr(
                "gaik.software_components.llm.create_llm_client", lambda config: client
            )
            config = {"provider": "openai_compatible", "model": "m", "api_key": "k"}
            extractor = VisionExtractor(api_config=config, **options)
        else:

            def answered(paths, model, instructions):
                self.formats.append(model)
                return json.loads(json.dumps(answer)), None

            config = {"api_key": "k", "model": "m", "use_azure": False}
            extractor = VisionExtractor(api_config=config, **options)
            self.monkeypatch.setattr(extractor, "_extract", answered)
        return extractor.extract(
            file_paths=[self.file],
            user_requirements="Extract the fields",
            extraction_model=model or create_extraction_model(requirements),
            requirements=requirements,
        )


@pytest.fixture(
    params=[(False, False), (False, True), (True, False), (True, True)],
    ids=["built-in", "built-in-verified", "shared", "shared-verified"],
)
def route(request, monkeypatch, tmp_path) -> _Route:
    return _Route(monkeypatch, tmp_path, *request.param)


def _values(data):
    """The values of a result, without their envelopes."""
    if isinstance(data, list):
        return [_values(item) for item in data]
    if isinstance(data, dict):
        if "confidence_score" in data:
            return data["value"]
        return {name: _values(value) for name, value in data.items()}
    return data


def _field(name, field_type="str", **options) -> FieldSpec:
    return FieldSpec(field_name=name, field_type=field_type, description=name, **options)


def _fields(*fields) -> ExtractionRequirements:
    return ExtractionRequirements(use_case_name="order", fields=list(fields))


_ROW_FIELDS = _fields(_field("item"), _field("price", "decimal"))
_Row = create_extraction_model(_ROW_FIELDS)
_Rows = create_model("Rows", items=(list[_Row], ...))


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
def test_a_missing_required_value_is_left_empty_and_named(route, answer, spec, empty):
    result = route.run(answer, _fields(_field("name"), spec))
    assert _values(result.data) == {"name": "A", "x": empty}
    assert result.missing_required == ["x"]
    assert len(route.formats) == 1  # the files are not sent again


def test_a_null_list_is_an_empty_list_and_named_but_an_empty_list_is_an_answer(route):
    requirements = _fields(_field("name"), _field("tags", "list[str]"))
    result = route.run({"name": "A", "tags": None}, requirements)
    assert _values(result.data) == {"name": "A", "tags": []}
    assert result.missing_required == ["tags"]
    result = route.run({"name": "A", "tags": []}, requirements)
    assert _values(result.data) == {"name": "A", "tags": []}
    assert result.missing_required == []


def test_a_complete_answer_names_nothing(route, caplog):
    with caplog.at_level(logging.WARNING):
        result = route.run({"items": [{"item": "bolt", "price": "1.50"}]}, _ROW_FIELDS, _Rows)
    assert _values(result.data) == {"items": [{"item": "bolt", "price": Decimal("1.50")}]}
    assert result.missing_required == []
    assert "required" not in caplog.text


def test_a_stated_default_is_used_and_not_named(route):
    requirements = _fields(_field("x", default="N/A", has_explicit_default=True))
    result = route.run({"x": None}, requirements)
    assert (_values(result.data), result.missing_required) == ({"x": "N/A"}, [])


def test_a_field_that_may_be_null_is_not_named(route):
    result = route.run({"x": None}, _fields(_field("x", nullable=True)))
    assert (_values(result.data), result.missing_required) == ({"x": None}, [])


def test_a_missing_value_in_a_row_keeps_the_other_rows(route):
    rows = [{"item": "bolt", "price": "1"}, {"item": None, "price": "2"}, {"item": "nut"}]
    result = route.run({"items": rows}, _ROW_FIELDS, _Rows)
    assert _values(result.data)["items"] == [
        {"item": "bolt", "price": Decimal("1")},
        {"item": "", "price": Decimal("2")},
        {"item": "nut", "price": None},
    ]
    assert result.missing_required == ["items[1].item", "items[2].price"]


def test_a_schema_with_a_long_name_keeps_the_rest_as_well(route):
    # The name is cut to what the providers take, in a copy of the model.
    model = create_model("Order" * 20, __base__=_Visit)
    result = route.run({"number": "", "amount": "5"}, _VISIT_FIELDS, model)
    assert result.missing_required == ["number"]


@pytest.mark.parametrize("answer", [{"items": None}, {}])
def test_a_missing_row_list_is_an_empty_list(route, answer):
    result = route.run(answer, _ROW_FIELDS, _Rows)
    assert (result.data, result.missing_required) == ({"items": []}, ["items"])


@pytest.mark.parametrize("answer", [{"number": "7", "lines": None}, {"number": "7"}])
def test_missing_order_lines_keep_the_order(route, answer):
    parent = _fields(_field("number"))
    lines = ChildRequirements(
        container_name="lines", container_description="lines", requirements=_ROW_FIELDS
    )
    requirements = CompositeExtractionRequirements(parent_requirements=parent, children=[lines])
    base = create_extraction_model(parent)
    order = create_model("Order", __base__=base, lines=(list[_Row], ...))
    result = route.run(answer, requirements, order)
    assert _values(result.data) == {"number": "7", "lines": []}
    assert result.missing_required == ["lines"]


class _Visit(BaseModel):
    """A model written by hand that refuses an empty text."""

    number: str = Field(min_length=1)
    amount: Decimal


_VISIT_FIELDS = _fields(_field("number"), _field("amount", "decimal"))


def test_a_model_that_refuses_an_empty_text_keeps_the_rest(route):
    result = route.run({"number": "", "amount": "5"}, _VISIT_FIELDS, _Visit)
    assert _values(result.data) == {"number": "", "amount": Decimal("5")}
    assert result.missing_required == ["number"]


def test_the_warning_names_fields_and_not_values(route, caplog):
    with caplog.at_level(logging.WARNING):
        route.run({"number": "SECRET-7", "amount": None}, _VISIT_FIELDS, _Visit)
    assert "amount" in caplog.text
    assert "SECRET-7" not in caplog.text


def test_strict_raises_for_a_missing_value(route):
    with pytest.raises(ValidationError):
        route.run({"number": "", "amount": "5"}, _VISIT_FIELDS, _Visit, strict=True)


def test_strict_accepts_a_complete_answer(route):
    result = route.run({"number": "7", "amount": "5"}, _VISIT_FIELDS, _Visit, strict=True)
    assert _values(result.data) == {"number": "7", "amount": Decimal("5")}


def test_a_wrong_value_still_raises(route):
    with pytest.raises(ValidationError):
        route.run({"number": None, "amount": "a lot"}, _VISIT_FIELDS, _Visit)


def test_the_model_is_sent_the_same_schema(route):
    route.run({"number": None, "amount": "5"}, _VISIT_FIELDS, _Visit)
    route_formats = list(route.formats)
    route.run({"number": "7", "amount": "5"}, _VISIT_FIELDS, _Visit, strict=True)
    assert route_formats[0].model_json_schema() == route.formats[-1].model_json_schema()


class _StrictVisit(BaseModel):
    model_config = ConfigDict(strict=True)

    name: str
    day: date
    amount: Decimal


@pytest.mark.parametrize(("name", "missing"), [("A", []), (None, ["name"])])
def test_a_pydantic_strict_model_reads_dates_and_decimals(route, name, missing):
    requirements = _fields(_field("name"), _field("day", "date"), _field("amount", "decimal"))
    answer = {"name": name, "day": "2026-01-02", "amount": "5.10"}
    result = route.run(answer, requirements, _StrictVisit)
    assert _values(result.data) == {
        "name": name or "",
        "day": date(2026, 1, 2),
        "amount": Decimal("5.10"),
    }
    assert result.missing_required == missing


def test_a_key_the_schema_lacks_is_still_refused(route):
    with pytest.raises(ValidationError):
        route.run({"x": "a", "other": ""}, _fields(_field("x")))


class _Invoice(BaseModel):
    """A model that ignores keys it does not have."""

    invoice_number: str
    total: str


_INVOICE_FIELDS = _fields(_field("invoice_number"), _field("total"))


@pytest.mark.parametrize("strict", [False, True])
def test_a_value_under_another_key_is_not_dropped(route, strict):
    answer = {"invoiceNumber": "INV-1", "total": "5"}
    with pytest.raises(ValidationError):
        route.run(answer, _INVOICE_FIELDS, _Invoice, strict=strict)


def test_rows_under_another_key_are_not_dropped(route):
    rows = create_model("InvoiceRows", items=(list[_Invoice], ...))
    answer = {"rows": [{"invoice_number": "INV-1", "total": "5"}]}
    with pytest.raises(ValidationError):
        route.run(answer, _INVOICE_FIELDS, rows)


@pytest.mark.parametrize("shared", [False, True])
def test_a_field_left_out_gets_an_envelope_with_the_lowest_score(monkeypatch, tmp_path, shared):
    route = _Route(monkeypatch, tmp_path, shared, verified=True)
    result = route.run({"name": "A"}, _fields(_field("name"), _field("x")))
    assert result.data["x"].keys() == result.data["name"].keys()
    assert result.data["x"]["value"] == ""
    assert result.data["x"]["confidence_score"] == 0.01
    assert result.data["name"]["confidence_score"] == 0.9


@pytest.mark.parametrize("answer", [{"number": None, "total": "5"}, {"total": "5"}])
def test_strict_raises_for_a_generated_schema_as_well(route, answer):
    # The field policies would make the null an empty text, which passes.
    with pytest.raises(ValidationError):
        route.run(answer, _fields(_field("number"), _field("total")), strict=True)


@pytest.mark.parametrize("strict", [False, True])
def test_a_value_under_another_key_beside_a_null_is_not_dropped(route, strict):
    answer = {"invoice_number": None, "invoiceNumber": "INV-1", "total": "5"}
    with pytest.raises(ValidationError):
        route.run(answer, _INVOICE_FIELDS, _Invoice, strict=strict)


def test_a_value_under_another_key_in_a_row_is_not_dropped(route):
    rows = create_model("InvoiceRows", items=(list[_Invoice], ...))
    row = {"invoice_number": None, "invoiceNumber": "INV-1", "total": "5"}
    with pytest.raises(ValidationError):
        route.run({"items": [row]}, _INVOICE_FIELDS, rows)


def test_a_model_that_keeps_unknown_keys_is_not_refused_for_one(monkeypatch, tmp_path):
    route = _Route(monkeypatch, tmp_path, shared=False, verified=False)
    model = type("Open", (_Invoice,), {"model_config": ConfigDict(extra="allow")})
    answer = {"invoice_number": None, "invoiceNumber": "INV-1", "total": "5"}
    result = route.run(answer, _INVOICE_FIELDS, model)
    assert result.missing_required == ["invoice_number"]


class _Order(BaseModel):
    number: str
    amount: Decimal | None = None


_ORDER_FIELDS = _fields(_field("number"), _field("amount", "decimal", required=False))


def _not_plain_shared(route):
    # There the client's own validation decides, before the extractor sees the answer.
    if route.shared and not route.verified:
        pytest.skip("the shared client refuses this answer itself")


def test_a_blank_optional_number_beside_an_unknown_key_is_empty(route):
    _not_plain_shared(route)
    answer = {"number": "7", "amount": "", "comment": "hi"}
    result = route.run(answer, _ORDER_FIELDS, _Order)
    assert _values(result.data) == {"number": "7", "amount": None}
    assert result.missing_required == []


class _Stripped(BaseModel):
    number: str
    total: str

    @field_validator("number", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip()


def test_a_callers_validator_is_not_given_a_null(route):
    _not_plain_shared(route)
    requirements = _fields(_field("number"), _field("total"))
    result = route.run({"number": None, "total": "5"}, requirements, _Stripped)
    assert _values(result.data) == {"number": "", "total": "5"}
    assert result.missing_required == ["number"]


def test_strict_raises_a_validation_error_when_a_callers_validator_fails(monkeypatch, tmp_path):
    route = _Route(monkeypatch, tmp_path, shared=False, verified=False)
    requirements = _fields(_field("number"), _field("total"))
    with pytest.raises(ValidationError) as raised:
        route.run({"number": None, "total": "SECRET"}, requirements, _Stripped, strict=True)
    assert "number" in str(raised.value)
    assert "SECRET" not in str(raised.value)


_Source = create_model("Source", field=(str, ...), page=(int, ...))


@pytest.mark.parametrize(("total", "missing"), [("5", []), ("", ["total"]), (None, ["total"])])
def test_only_requested_fields_are_named_beside_an_extra_list(route, total, missing):
    model = create_model("Cited", __base__=_Invoice, field_sources=(list[_Source], ...))
    sources = [{"field": "total", "page": 1}]
    answer = {"invoice_number": "7", "total": total, "field_sources": sources}
    result = route.run(answer, _INVOICE_FIELDS, model)
    assert result.missing_required == missing


@pytest.mark.parametrize("extra", [{}, {"field_sources": [{"field": "total", "page": 1}]}])
@pytest.mark.parametrize(
    ("first", "index"), [([], 0), ([{"invoice_number": "7", "total": "5", "row_id": 1}], 1)]
)
def test_a_blank_row_that_has_other_fields_is_named(route, first, index, extra):
    row = create_model("Row", __base__=_Invoice, row_id=(int, ...))
    lists = {"items": (list[row], ...)}
    if extra:
        lists["field_sources"] = (list[_Source], ...)
    blank = {"invoice_number": "", "total": "", "row_id": 2}
    answer = {"items": [*first, blank], **extra}
    result = route.run(answer, _INVOICE_FIELDS, create_model("Listed", **lists))
    assert result.missing_required == [f"items[{index}].invoice_number", f"items[{index}].total"]


_QUOTED_FIELDS = _fields(_field("name"), _field("quote"))


def _citation(quote):
    return {"field": "name", "document": 1, "page": 1, "quote": quote}


@pytest.mark.parametrize("evidence", ["", None])
@pytest.mark.parametrize(("quote", "missing"), [("Well said", []), ("", ["quote"])])
def test_a_citation_is_not_a_requested_field(route, evidence, quote, missing):
    # A citation has a "quote" of its own; source tracing checks that one.
    model = create_extraction_model(_QUOTED_FIELDS)
    task = SourceTracing().augment(model, "Extract the fields", source="files")
    citations = [_citation("Anna"), _citation(evidence)]
    answer = {"name": "Anna", "quote": quote, "field_sources": citations}
    result = route.run(answer, _QUOTED_FIELDS, task.model)
    assert result.missing_required == missing
    assert len(result.data["field_sources"]) == 2


def test_a_citation_is_not_a_requested_field_of_the_rows(route):
    rows = create_model("Quotes", items=(list[create_extraction_model(_QUOTED_FIELDS)], ...))
    task = SourceTracing().augment(rows, "Extract the fields", source="files")
    answer = {"items": [{"name": "Anna", "quote": ""}], "field_sources": [_citation("")]}
    result = route.run(answer, _QUOTED_FIELDS, task.model)
    assert result.missing_required == ["items[0].quote"]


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
def test_a_requested_list_with_the_name_of_the_citations_is_checked(route, rows, missing):
    # The requirements of a repeated item name the fields of a row, not the list.
    requirements = _fields(_field("name"))
    row = create_extraction_model(requirements)
    model = create_model("People", field_sources=(list[row], ...))
    result = route.run({"field_sources": rows}, requirements, model)
    assert result.missing_required == missing
