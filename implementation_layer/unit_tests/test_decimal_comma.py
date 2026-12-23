"""A decimal written with a decimal comma keeps its value.

A model copies an amount as the document writes it. On a Finnish invoice that is
"150,00" or "551,57 EUR"; the Decimal cleaner used to turn every such string into
None, so invoice line prices came back null from the extractor and the vision
extractor alike (found by the component-check skill).
"""

from decimal import Decimal

import pytest
from gaik.software_components.extractor.schema import (
    DECIMAL_PERSISTED_HELPER_SOURCE,
    ChildRequirements,
    ExtractionRequirements,
    FieldSpec,
    _clean_decimal_string,
    _create_parent_with_nested_list_model,
    create_extraction_model,
)
from gaik.software_components.vision_extractor.vision_extractor import (
    _wrap_model_for_verification,
)

COMMA_DECIMALS = [
    ("150,00", "150.00"),
    ("18,9", "18.9"),
    ("551,57 EUR", "551.57"),
    ("€ 45,00", "45.00"),
    ("1 234,56 EUR", "1234.56"),
    ("1\u00a0234,56", "1234.56"),  # no-break space, as locale formatting writes it
    ("1\u202f234,56", "1234.56"),  # narrow no-break space
    ("1.234,56", "1234.56"),
    ("12 345 678,90", "12345678.90"),
    ("-1 234,50", "-1234.50"),
]
# One comma or dot before exactly three digits keeps the reading it had before.
UNCHANGED = [("1,234", "1234"), ("12,345", "12345"), ("1.234", "1.234"), ("1,234.56", "1234.56")]
REJECTED = [
    "1 234",  # space grouping without a fraction could be two numbers
    "1.234.567",
    "1 234.567,89",  # mixed group separators
    "1 23,45",  # a group that is not three digits
    "12 3456,7",
    "1,234,56",
    "1,",
    ",5",
    "1 234,56 7",
]
# A currency marker between digits separates two amounts. Stripping it first would
# join them: "2€ 550,00" into "2 550,00", read as 2550.00.
CURRENCY_BETWEEN_DIGITS = ["2€ 550,00", "2 EUR 550,00", "2€550", "12,40 € 3,50", "5 $ 1.20"]
# A model asked for a price may answer with the currency as the text writes it.
CURRENCY_WORDS = [
    ("45,60 euroa", "45.60"),
    ("1 245,60 euroa", "1245.60"),
    ("Euro 1.245,60", "1245.60"),
    ("1,245.60 dollars", "1245.60"),
    ("250 KRONOR", "250"),
    ("99,50 kruunua", "99.50"),
]
# Without the word the number left would be wrong or stand for something else.
OTHER_WORDS = [
    "1,2 miljoonaa euroa",
    "3 million dollars",
    "80 senttiä",
    "30 min",
    "12,5 kg",
    "5 pounds",  # a weight as well as a currency
    "5 puntaa",
    "5 euroa/h",
    "noin 45 euroa",
    "45,60 europaa",
    "2 euroa 50 senttiä",
    "2 euroa 550,00",
]


@pytest.mark.parametrize(("raw", "expected"), CURRENCY_WORDS)
def test_a_currency_word_is_read_like_its_code(raw, expected):
    assert _clean_decimal_string(raw) == expected


@pytest.mark.parametrize("raw", OTHER_WORDS)
def test_no_other_word_is_dropped_from_a_number(raw):
    assert _clean_decimal_string(raw) is None


@pytest.mark.parametrize(("raw", "expected"), COMMA_DECIMALS)
def test_comma_decimal_is_read(raw, expected):
    assert _clean_decimal_string(raw) == expected


@pytest.mark.parametrize(("raw", "expected"), UNCHANGED)
def test_dot_notation_readings_stay(raw, expected):
    assert _clean_decimal_string(raw) == expected


@pytest.mark.parametrize("raw", REJECTED)
def test_malformed_or_ambiguous_is_still_rejected(raw):
    assert _clean_decimal_string(raw) is None


@pytest.mark.parametrize("raw", CURRENCY_BETWEEN_DIGITS)
def test_currency_marker_between_digits_is_rejected(raw):
    assert _clean_decimal_string(raw) is None


def test_saved_schema_helper_reads_the_same_values():
    # A saved schema.py carries its own copy of the cleaner; it must agree.
    namespace: dict = {}
    exec(compile(DECIMAL_PERSISTED_HELPER_SOURCE, "<schema.py>", "exec"), namespace)  # noqa: S102
    saved = namespace["_clean_decimal_string"]

    read = [r for r, _ in COMMA_DECIMALS + UNCHANGED + CURRENCY_WORDS]
    for raw in read + REJECTED + CURRENCY_BETWEEN_DIGITS + OTHER_WORDS:
        assert saved(raw) == _clean_decimal_string(raw), raw


def _invoice_model():
    parent = ExtractionRequirements(
        use_case_name="Invoice",
        fields=[
            FieldSpec(field_name="invoice_number", field_type="str", description="Number"),
            FieldSpec(field_name="total_amount", field_type="decimal", description="Total"),
        ],
    )
    rows = ExtractionRequirements(
        use_case_name="Invoice row",
        fields=[
            FieldSpec(field_name="description", field_type="str", description="Row"),
            FieldSpec(field_name="quantity", field_type="int", description="Quantity"),
            FieldSpec(field_name="unit_price", field_type="decimal", description="Unit price"),
            FieldSpec(field_name="line_total", field_type="decimal", description="Row total"),
        ],
    )
    child = ChildRequirements(
        container_name="line_items", container_description="Invoice rows", requirements=rows
    )
    return _create_parent_with_nested_list_model(parent_requirements=parent, children=[child])


# The shape of the raw answers Azure gpt-6-luna gave for the component-check invoice.
RAW_ANSWER = {
    "invoice_number": "INV-2026-0042",
    "total_amount": "551,57 EUR",
    "line_items": [
        {
            "description": "Pumpun huolto",
            "quantity": 2,
            "unit_price": "150,00",
            "line_total": "300,00",
        },
        {
            "description": "Tiivistesarja",
            "quantity": 5,
            "unit_price": "18,90",
            "line_total": "94,50",
        },
    ],
}


HINT = "Give the number alone, without a currency or a unit."


def test_a_decimal_field_asks_for_the_number_alone():
    requirements = ExtractionRequirements(
        use_case_name="Visit",
        fields=[
            FieldSpec(field_name="weight", field_type="decimal", description="Weight of the part"),
            FieldSpec(field_name="price", field_type="decimal", description="Is it paid?"),
            FieldSpec(field_name="hours", field_type="float", description="Hours"),
            FieldSpec(
                field_name="risk", field_type="decimal", description="Risk", enum=["low", "high"]
            ),
        ],
    )

    fields = create_extraction_model(requirements).model_json_schema()["properties"]

    # The labels of "risk" are not numbers, and a float is sent as a number already.
    assert {name: field["description"] for name, field in fields.items()} == {
        "weight": f"Weight of the part. {HINT}",
        "price": f"Is it paid? {HINT}",
        "hours": "Hours",
        "risk": "Risk",
    }
    assert requirements.fields[0].description == "Weight of the part"


def test_nested_rows_ask_for_the_number_alone():
    rows = _invoice_model().model_json_schema()["$defs"]
    [row] = [d for d in rows.values() if "unit_price" in d["properties"]]

    assert row["properties"]["unit_price"]["description"] == f"Unit price. {HINT}"
    assert row["properties"]["quantity"]["description"] == "Quantity"


def test_nested_line_item_decimals_survive_validation():
    data = _invoice_model().model_validate(RAW_ANSWER)

    assert data.total_amount == Decimal("551.57")
    assert [(r.unit_price, r.line_total) for r in data.line_items] == [
        (Decimal("150.00"), Decimal("300.00")),
        (Decimal("18.90"), Decimal("94.50")),
    ]


def test_verification_wrapped_rows_read_comma_decimal():
    # VisionExtractor(include_verification=True) validates this wrapped model first.
    def wrap(value):
        return {"value": value, "confidence_score": 0.9, "confidence_reason": "on the page"}

    raw = {
        "invoice_number": wrap("INV-2026-0042"),
        "total_amount": wrap("551,57"),
        "line_items": [
            {key: wrap(value) for key, value in row.items()} for row in RAW_ANSWER["line_items"]
        ],
    }
    data = _wrap_model_for_verification(_invoice_model()).model_validate(raw)

    assert data.total_amount.value == Decimal("551.57")
    assert data.line_items[0].unit_price.value == Decimal("150.00")
    assert data.line_items[1].line_total.value == Decimal("94.50")
