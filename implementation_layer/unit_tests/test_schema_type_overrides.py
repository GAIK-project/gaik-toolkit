"""Deterministic guards for LLM-generated field metadata."""

import time

import pytest
from gaik.software_components.extractor.schema import (
    ExtractionRequirements,
    FieldSpec,
    _apply_type_overrides,
    normalize_extracted_data,
)


def _requirements(*fields: FieldSpec) -> ExtractionRequirements:
    return ExtractionRequirements(use_case_name="test", fields=list(fields))


def test_invalid_llm_date_format_is_cleared_and_normalizes_to_iso():
    requirements = _requirements(
        FieldSpec(
            field_name="order_date",
            field_type="date",
            description="Order Date",
            format="date",
        )
    )

    _apply_type_overrides(requirements, original_text="- Order Date")

    assert requirements.fields[0].format is None
    assert normalize_extracted_data({"order_date": "October 12, 2025"}, requirements) == {
        "order_date": "2025-10-12"
    }


def test_normalizer_rejects_invalid_format_even_without_schema_cleanup():
    requirements = _requirements(
        FieldSpec(
            field_name="delivery_date",
            field_type="date",
            description="Delivery Date",
            format="lowercase_with_underscores",
        )
    )

    assert normalize_extracted_data({"delivery_date": "December 01, 2025"}, requirements) == {
        "delivery_date": "2025-12-01"
    }


def test_date_format_is_scoped_to_its_own_field():
    requirements = _requirements(
        FieldSpec(
            field_name="order_date",
            field_type="date",
            description="Order Date",
            format="date",
        ),
        FieldSpec(
            field_name="delivery_date",
            field_type="date",
            description="Delivery Date",
            format="lowercase_with_underscores",
        ),
    )
    task = """
    - Order Date
    - Delivery Date (Format: DD/MM/YYYY).
    """

    _apply_type_overrides(requirements, original_text=task)

    by_name = {field.field_name: field for field in requirements.fields}
    assert by_name["order_date"].format is None
    assert by_name["delivery_date"].format == "%d/%m/%Y"


def test_explicit_global_date_format_applies_to_every_date():
    requirements = _requirements(
        FieldSpec(field_name="order_date", field_type="date", description="Order Date"),
        FieldSpec(field_name="delivery_date", field_type="date", description="Delivery Date"),
    )
    task = """
    Use DD.MM.YYYY for all dates.
    - Order Date
    - Delivery Date
    """

    _apply_type_overrides(requirements, original_text=task)

    assert [field.format for field in requirements.fields] == ["%d.%m.%Y", "%d.%m.%Y"]


@pytest.mark.parametrize(
    ("task_line", "value", "expected"),
    [
        # Issue #141 item 1: 7 March written month first stays as written.
        ("- Invoice date (MM/DD/YYYY)", "03/07/2024", "03/07/2024"),
        ("- Invoice date (MM/DD/YYYY)", "3/7/2024", "03/07/2024"),
        ("- Invoice date (MM-DD-YYYY)", "03-07-2024", "03-07-2024"),
        # A day above 12 was already read month first; it still is.
        ("- Invoice date (MM/DD/YYYY)", "03/25/2024", "03/25/2024"),
        # A value written day first is still converted to the field's format.
        ("- Invoice date (MM/DD/YYYY)", "25/03/2024", "03/25/2024"),
        ("- Invoice date (MM/DD/YYYY)", "2024-03-07", "03/07/2024"),
        # Day-first fields keep reading a day-first value day first.
        ("- Invoice date (DD/MM/YYYY)", "03/07/2024", "03/07/2024"),
        ("- Invoice date (DD.MM.YYYY)", "2024-07-03", "03.07.2024"),
    ],
)
def test_a_date_already_in_the_fields_own_format_is_read_in_that_format(task_line, value, expected):
    requirements = _requirements(
        FieldSpec(field_name="invoice_date", field_type="date", description="Invoice date")
    )

    _apply_type_overrides(requirements, original_text=task_line)

    assert normalize_extracted_data({"invoice_date": value}, requirements) == {
        "invoice_date": expected
    }


def test_parse_date_tries_the_output_format_first():
    from gaik.software_components.extractor.schema import parse_date

    assert parse_date("03/07/2024", "%m/%d/%Y") == "03/07/2024"
    assert parse_date("03/07/2024", "%d/%m/%Y") == "03/07/2024"
    # Without a format of its own, a slash date is still read day first, as before.
    assert parse_date("03/07/2024") == "2024-07-03"
    assert parse_date("not a date", "%m/%d/%Y") == "not a date"


def test_date_preserve_instruction_keeps_string_representation():
    requirements = _requirements(
        FieldSpec(
            field_name="drawing_date",
            field_type="date",
            description="Drawing Date",
            format="date",
        )
    )

    _apply_type_overrides(
        requirements,
        original_text="- Drawing Date (preserve format in string)",
    )

    field = requirements.fields[0]
    assert field.field_type == "str"
    assert field.format is None
    assert normalize_extracted_data({"drawing_date": "12 OCT 25"}, requirements) == {
        "drawing_date": "12 OCT 25"
    }


def test_plain_quantity_is_repaired_to_integer():
    requirements = _requirements(
        FieldSpec(field_name="quantity", field_type="str", description="Quantity")
    )

    _apply_type_overrides(requirements, original_text="- Quantity")

    assert requirements.fields[0].field_type == "int"


def test_unit_bearing_quantity_remains_string():
    requirements = _requirements(
        FieldSpec(field_name="quantity", field_type="str", description="Quantity")
    )

    _apply_type_overrides(
        requirements,
        original_text="- Quantity (text string including the unit, e.g. '4.200 kg')",
    )

    assert requirements.fields[0].field_type == "str"


def test_unrequested_pattern_and_non_date_format_are_cleared():
    requirements = _requirements(
        FieldSpec(
            field_name="buyer",
            field_type="str",
            description="Buyer",
            pattern="^.*$",
            format="string",
        )
    )

    _apply_type_overrides(requirements, original_text="- Buyer")

    field = requirements.fields[0]
    assert field.pattern is None
    assert field.format is None


def test_format_after_a_comma_in_the_fields_own_bullet_is_kept():
    requirements = _requirements(
        FieldSpec(
            field_name="delivery_date",
            field_type="date",
            description="The delivery date, formatted DD/MM/YYYY (for example 05/03/2027).",
        )
    )
    task = (
        "- `po_number`: the purchase order number as written.\n"
        "- `delivery_date`: the delivery date, formatted `DD/MM/YYYY` (for example "
        "`05/03/2027`). Convert from another written form only when day, month and year "
        "are all stated.\n"
    )

    _apply_type_overrides(requirements, original_text=task)

    assert requirements.fields[0].format == "%d/%m/%Y"
    assert normalize_extracted_data({"delivery_date": "10/08/2026"}, requirements) == {
        "delivery_date": "10/08/2026"
    }


def test_snake_case_heading_and_its_paragraph_carry_the_format():
    requirements = _requirements(
        FieldSpec(
            field_name="observation_date",
            field_type="date",
            description="Date the fault was observed, as DD/MM/YYYY (example: 29/09/2026).",
        )
    )
    task = (
        "### observation_date (optional)\n"
        "Date the fault was observed, as `DD/MM/YYYY` (example: `29/09/2026`).\n"
        "\n"
        "### observation_time (optional)\n"
        "Time the fault was observed, as HH:MM.\n"
    )

    _apply_type_overrides(requirements, original_text=task)

    assert requirements.fields[0].format == "%d/%m/%Y"
    assert normalize_extracted_data({"observation_date": "26/07/2026"}, requirements) == {
        "observation_date": "26/07/2026"
    }


def test_description_format_is_the_fallback_when_the_task_text_has_none():
    requirements = _requirements(
        FieldSpec(
            field_name="invoice_date",
            field_type="date",
            description="Invoice date, written as pp.kk.vvvv.",
        )
    )

    _apply_type_overrides(
        requirements, original_text="Extract the invoice number and the invoice date."
    )

    assert requirements.fields[0].format == "%d.%m.%Y"
    assert normalize_extracted_data({"invoice_date": "2026-08-10"}, requirements) == {
        "invoice_date": "10.08.2026"
    }


def test_prose_line_still_scopes_a_format_to_its_own_field():
    requirements = _requirements(
        FieldSpec(field_name="order_date", field_type="date", description="Order date"),
        FieldSpec(field_name="delivery_date", field_type="date", description="Delivery date"),
    )
    task = "Extract the order date, the delivery date (DD/MM/YYYY) and the total.\n"

    _apply_type_overrides(requirements, original_text=task)

    by_name = {field.field_name: field for field in requirements.fields}
    assert by_name["order_date"].format is None
    assert by_name["delivery_date"].format == "%d/%m/%Y"


@pytest.mark.parametrize(
    "task",
    [
        "Order date, delivery date (DD/MM/YYYY) and the total.\n",
        "- Order date, delivery date (DD/MM/YYYY), total amount\n",
        "1. Order date, delivery date (DD/MM/YYYY)\n",
        "- `order_date`, `delivery_date` (DD/MM/YYYY)\n",
    ],
)
def test_first_field_of_a_line_that_lists_several_does_not_take_a_neighbours_format(task):
    requirements = _requirements(
        FieldSpec(field_name="order_date", field_type="date", description="Order date"),
        FieldSpec(field_name="delivery_date", field_type="date", description="Delivery date"),
    )

    _apply_type_overrides(requirements, original_text=task)

    by_name = {field.field_name: field for field in requirements.fields}
    assert by_name["order_date"].format is None
    assert by_name["delivery_date"].format == "%d/%m/%Y"


@pytest.mark.parametrize(
    "task",
    [
        "- **Delivery date** \u2013 when the goods arrive, written DD/MM/YYYY\n",
        "- `delivery_date` (date): when the goods arrive, written DD/MM/YYYY\n",
        "Delivery date = arrival of the goods, written DD/MM/YYYY\n",
    ],
)
def test_field_that_heads_its_own_line_keeps_the_format_after_a_comma(task):
    requirements = _requirements(
        FieldSpec(field_name="delivery_date", field_type="date", description="Delivery date")
    )

    _apply_type_overrides(requirements, original_text=task)

    assert requirements.fields[0].format == "%d/%m/%Y"


def test_all_dates_format_in_the_task_wins_over_a_format_in_the_description():
    requirements = _requirements(
        FieldSpec(
            field_name="order_date",
            field_type="date",
            description="Order date, printed on the form as DD/MM/YYYY",
        ),
        FieldSpec(field_name="delivery_date", field_type="date", description="Delivery date"),
    )
    task = """
    Use YYYY-MM-DD for all dates.
    - Order Date
    - Delivery Date (DD.MM.YYYY)
    """

    _apply_type_overrides(requirements, original_text=task)

    by_name = {field.field_name: field for field in requirements.fields}
    assert by_name["order_date"].format == "%Y-%m-%d"
    # The field's own line still wins over the all-dates format.
    assert by_name["delivery_date"].format == "%d.%m.%Y"


@pytest.mark.parametrize(
    ("name", "description"),
    [
        ("candidate_name", "Name of the candidate"),
        ("update_notes", "Notes about the change"),
        ("validated_by", "Who checked the entry"),
        ("mandatory", "Whether the item is required"),
        ("metadata", "Free-form key and value pairs"),
        ("database_name", "Name of the system"),
        ("journal", "Name of the publication"),
        ("notes", "Any remarks; keep the candidate's wording"),
        ("journey_id", "Identifier of the trip"),
    ],
)
def test_date_keyword_inside_another_word_does_not_make_a_field_a_date(name, description):
    requirements = _requirements(
        FieldSpec(field_name=name, field_type="str", description=description)
    )

    _apply_type_overrides(requirements, original_text=f"- {name.replace('_', ' ')}")

    assert requirements.fields[0].field_type == "str"
    # A value that happens to parse as a date is left as written.
    assert normalize_extracted_data({name: "10/08/2026"}, requirements) == {name: "10/08/2026"}


@pytest.mark.parametrize(
    ("name", "description"),
    [
        ("order_date", "Order date"),
        ("date", "When it happened"),
        ("paivamaara", "Merkinnän päivä"),
        ("toimituspaivamaara", "Toimitus"),
        ("lieferdatum", "Lieferung"),
        ("fecha_de_entrega", "Entrega"),
        ("data_di_consegna", "Consegna"),
        ("teslim_tarihi", "Teslim"),
        ("issued", "Date of issue"),
        ("laadittu", "Asiakirjan päivämäärä"),
    ],
)
def test_date_keyword_as_a_word_still_makes_a_field_a_date(name, description):
    requirements = _requirements(
        FieldSpec(field_name=name, field_type="str", description=description)
    )

    _apply_type_overrides(requirements, original_text="")

    assert requirements.fields[0].field_type == "date"


def test_field_that_only_looks_like_a_date_keeps_its_parsed_type():
    requirements = _requirements(
        FieldSpec(field_name="mandatory", field_type="bool", description="Whether it is required"),
        FieldSpec(field_name="update_count", field_type="int", description="Number of changes"),
    )

    _apply_type_overrides(requirements, original_text="- Mandatory\n- Update count")

    assert [field.field_type for field in requirements.fields] == ["bool", "int"]


@pytest.mark.parametrize(
    ("name", "task_line", "expected_format"),
    [
        ("deadline", "- Deadline (DD/MM/YYYY)", "%d/%m/%Y"),
        ("valid_until", "- Valid until: the last day of validity, as DD.MM.YYYY", "%d.%m.%Y"),
        ("expiry", "- Expiry (DD/MM/YYYY)", "%d/%m/%Y"),
        ("dob", "Use DD.MM.YYYY for all dates.\n- DOB", "%d.%m.%Y"),
    ],
)
def test_field_the_model_typed_as_a_date_gets_its_format_without_a_date_word_in_its_name(
    name, task_line, expected_format
):
    requirements = _requirements(
        FieldSpec(field_name=name, field_type="date", description="When it applies")
    )

    _apply_type_overrides(requirements, original_text=task_line)

    field = requirements.fields[0]
    assert field.field_type == "date"
    assert field.format == expected_format


def test_field_the_model_typed_as_a_date_follows_a_keep_as_text_instruction():
    requirements = _requirements(
        FieldSpec(field_name="deadline", field_type="date", description="When it is due")
    )

    _apply_type_overrides(requirements, original_text="- Deadline (preserve format in string)")

    field = requirements.fields[0]
    assert field.field_type == "str"
    assert normalize_extracted_data({"deadline": "12 OCT 25"}, requirements) == {
        "deadline": "12 OCT 25"
    }


@pytest.mark.parametrize(
    ("name", "description"),
    [
        ("remarks", "Free text; the data is copied as written"),
        ("key_dates", "Milestones mentioned in the text"),
    ],
)
def test_data_inside_a_description_and_a_plural_do_not_make_a_field_a_date(name, description):
    requirements = _requirements(
        FieldSpec(field_name=name, field_type="str", description=description)
    )

    _apply_type_overrides(requirements, original_text="")

    assert requirements.fields[0].field_type == "str"


@pytest.mark.parametrize(
    ("name", "task_line", "expected_format"),
    [
        # FieldSpec splits a camelCase name (due_date), and the task still names
        # it in camelCase; a name the model ran together stays one word.
        ("dueDate", "- dueDate (DD.MM.YYYY)", "%d.%m.%Y"),
        ("duedate", "- duedate (DD.MM.YYYY)", "%d.%m.%Y"),
        ("invoiceDate", "- invoiceDate", None),
        ("dateOfBirth", "- dateOfBirth", None),
        ("birthdate", "- Birthdate (DD/MM/YYYY)", "%d/%m/%Y"),
        ("leveringsdato", "- Leveringsdato", None),
        ("fechaEntrega", "- fechaEntrega", None),
    ],
)
def test_run_together_date_name_the_model_typed_as_text_is_still_a_date(
    name, task_line, expected_format
):
    requirements = _requirements(
        FieldSpec(field_name=name, field_type="str", description="See the task")
    )

    _apply_type_overrides(requirements, original_text=task_line)

    field = requirements.fields[0]
    assert field.field_type == "date"
    assert field.format == expected_format


@pytest.mark.parametrize(
    ("name", "description"),
    [
        ("consegna", "Data di consegna dell'ordine"),
        ("entrega", "Data de entrega do pedido"),
        ("urodzenie", "Data urodzenia"),
        ("levering", "Dato for levering"),
        ("livraison", "Jour de livraison"),
    ],
)
def test_ambiguous_keyword_that_opens_a_description_makes_a_field_a_date(name, description):
    requirements = _requirements(
        FieldSpec(field_name=name, field_type="str", description=description)
    )

    _apply_type_overrides(requirements, original_text="")

    assert requirements.fields[0].field_type == "date"


# Issue #106: the date keyword fallback replaced types the model got right.
@pytest.mark.parametrize(
    ("name", "parsed_type", "description"),
    [
        ("data_quality", "float", "Score from 0 to 1"),
        ("raw_data", "str", "The raw values"),
        ("date_count", "int", "Number of dates"),
        ("date_entries", "list[dict]", "Rows"),
        ("history", "str", "Tarihsel bilgi"),
        ("invoice_number", "str", "Number printed next to the invoice date"),
        # More of the same kinds.
        ("delivery_dates", "list[str]", "Every delivery date"),
        ("is_dated", "bool", "Whether the letter carries a date"),
        ("master_data", "str", "Customer master data"),
        ("tarihce", "str", "Tarihçe"),
        ("order_id", "str", "Id written beside the order date"),
        ("contract_reference", "str", "Reference shown with the signing date"),
    ],
)
def test_the_keyword_fallback_keeps_a_type_the_model_got_right(name, parsed_type, description):
    requirements = _requirements(
        FieldSpec(field_name=name, field_type=parsed_type, description=description)
    )

    _apply_type_overrides(requirements, original_text=f"- {name.replace('_', ' ')}")

    field = requirements.fields[0]
    assert field.field_type == parsed_type
    assert field.format is None


@pytest.mark.parametrize(
    ("name", "description"),
    [
        ("data_di_consegna", "Consegna"),
        ("teslim_tarihi", "Teslim"),
        ("issued", "Date of issue"),
        ("data", "When it was recorded"),
        ("dogum", "Doğum tarihi"),
        ("tarih", "Belge"),
        # A date word in the name counts whatever else the name holds.
        ("date_code", "Code printed on the label"),
    ],
)
def test_the_keyword_fallback_still_finds_these_dates(name, description):
    requirements = _requirements(
        FieldSpec(field_name=name, field_type="str", description=description)
    )

    _apply_type_overrides(requirements, original_text="")

    assert requirements.fields[0].field_type == "date"


@pytest.mark.parametrize("name", ["date_count", "delivery_date_count", "data_quantity"])
def test_a_count_named_after_dates_typed_as_text_gets_the_count_repair(name):
    # Before, the date keyword won and the integer repair for _count names was skipped.
    requirements = _requirements(
        FieldSpec(field_name=name, field_type="str", description="How many dates")
    )

    _apply_type_overrides(requirements, original_text=f"- {name.replace('_', ' ')}")

    assert requirements.fields[0].field_type == "int"


def test_a_model_typed_date_is_a_date_whatever_its_name():
    requirements = _requirements(
        FieldSpec(field_name="invoice_number", field_type="date", description="Issue date")
    )

    _apply_type_overrides(requirements, original_text="- Invoice number (DD.MM.YYYY)")

    assert requirements.fields[0].field_type == "date"
    assert requirements.fields[0].format == "%d.%m.%Y"


# Guards for #96 and #97: everyday sentences that earlier attempts misread (from
# the reviews of PR #204 and PR #317), and more of the same kinds.
@pytest.mark.parametrize(
    "rule",
    [
        "- Preserve original wording of the notes.",
        "Dates may appear in several formats; keep the amounts unchanged.",
        "Retain the line item descriptions as written.",
        "Keep the original language for free-text fields.",
        "Keep the notes as written and convert dates to ISO.",
        "Do not keep dates as written; use ISO.",
        "Don't preserve the dates.",
        "Keep the notes verbatim, dates in ISO.",
        "Keep the dates in DD.MM.YYYY format.",
        "Keep dates in ISO format.",
        "Never return dates as text.",
        "Leave dates empty if they are missing.",
        "Leave the date fields null when they are missing.",
        "Keep all dates in one consistent format.",
        "Keep dates consistent across records.",
        "There is no need to keep dates as written - convert them to YYYY-MM-DD.",
        "You don't have to keep the dates as written; convert them to DD.MM.YYYY.",
        "Retain dates only if they are explicitly stated.",
        "Keep track of the due dates; they matter.",
        "It is not required to keep dates as written.",
        "You needn't keep the dates unchanged.",
        "Keep dates as written, but convert them to ISO.",
        "Maintain dates in chronological order.",
        "Keep all dates and quote the remarks exactly as written.",
        "Preserve the chronological order of dates.",
        # More of the same kinds.
        "Keep dates exactly in one format across records.",
        "Keep the original order of the dates.",
        "Preserve original wording of the notes, and extract all dates.",
        "Sort the line items by their dates as written in the table.",
        "Do not, under any circumstances, keep dates as written.",
        "Do not convert dates into text.",
        "Keep dates as written but normalize them.",
        "Keep dates as written where possible; otherwise use ISO 8601.",
        "Dates are written as text in the source.",
        "Return dates as shown in the example: 2024-01-31.",
        "Preserve dates.",
        "Keep a record of all dates as written in the log.",
        "Älä säilytä päivämääriä sellaisinaan.",
        "Päivämääriä ei tarvitse säilyttää sellaisinaan.",
        "Muunna päivämäärät muotoon PP.KK.VVVV.",
        "Säilytä päivämäärät ja kirjoita huomautukset sellaisinaan.",
        "Säilytä päivämäärät, mutta muunna ne ISO-muotoon.",
        "Päivämäärät voivat olla eri muodoissa; säilytä summat sellaisinaan.",
        # A rule for the dates inside another field (from the review of PR #398).
        "Keep dates as written in the notes.",
        "Do not reformat dates in the comments.",
        "Dates must remain unchanged in the notes.",
        "Never alter dates in free-text fields.",
        "Preserve the original format of dates in the free-text description.",
        "If the notes mention dates, keep those dates as written.",
        "Säilytä muistiinpanojen päivämäärät sellaisinaan.",
        "Muistiinpanoissa päivämäärät säilytetään sellaisinaan.",
        "Kirjaa päivämäärät sellaisinaan vain huomautuksiin.",
        # A description of the source, and a rule a conversion overrides.
        "Suppliers write dates as text, e.g. 'March 5'.",
        "Older scans give dates as text.",
        "Scanned forms keep dates as written by hand.",
        "Suppliers never reformat dates.",
        "Päivämäärät on kirjoitettu tekstinä.",
        "Lomakkeella päivämäärät on kirjattu sellaisinaan, mutta tarvitsemme ne normaalimuodossa.",
        "Keep dates as written if the day is missing. Otherwise normalize dates to ISO 8601.",
        "Keep dates as written. Return the invoice date in ISO 8601.",
        "Don't normalize dates to a different timezone.",
        "Keep dates as written in the notes and comments.",
        "Säilytä päivämäärät sellaisinaan kaikissa muistiinpanoissa.",
        # A list, a field and a compound noun are places as well (from the second
        # review of PR #398).
        "Preserve original wording, dates, and labels in the notes.",
        "Keep dates as written in text fields.",
        "Keep dates as written in this field.",
        "Säilytä päivämäärät sellaisinaan kaikissa kenttämuistiinpanoissa.",
    ],
)
def test_a_sentence_that_is_no_rule_to_keep_dates_as_written_leaves_them_dates(rule):
    requirements = _requirements(
        FieldSpec(field_name="invoice_date", field_type="date", description="Invoice date"),
        FieldSpec(field_name="due_date", field_type="date", description="Due date"),
        FieldSpec(field_name="revision_date", field_type="date", description="Revision date"),
    )
    task = f"Extract the invoice date, the due date and the revision date.\n{rule}\n"

    _apply_type_overrides(requirements, original_text=task)

    assert [field.field_type for field in requirements.fields] == ["date", "date", "date"]


@pytest.mark.parametrize(
    ("task", "fields", "expected"),
    [
        # A later sentence on a field's own line stays its own, and a generic
        # "date" field does not take it from inside that line.
        (
            "- Document date: top right corner\n"
            "- Delivery date: when the goods arrive. Write the date as DD.MM.YYYY.",
            [("date", "date"), ("delivery_date", "date")],
            {"date": None, "delivery_date": "%d.%m.%Y"},
        ),
        (
            "- File format: PDF or Word\n"
            "- Delivery date: when the goods arrive. Use the format DD.MM.YYYY.",
            [("format", "str"), ("delivery_date", "date")],
            {"format": None, "delivery_date": "%d.%m.%Y"},
        ),
        (
            "- Due date: payment deadline. Write the due date as DD.MM.YYYY, not like "
            "the invoice date.\n- Invoice date",
            [("due_date", "date"), ("invoice_date", "date")],
            {"due_date": "%d.%m.%Y", "invoice_date": None},
        ),
    ],
)
def test_a_later_sentence_on_a_fields_own_line_stays_with_that_field(task, fields, expected):
    requirements = _requirements(
        *[FieldSpec(field_name=n, field_type=t, description=n) for n, t in fields]
    )

    _apply_type_overrides(requirements, original_text=task)

    assert {f.field_name: f.format for f in requirements.fields} == expected


def test_a_field_on_a_prose_line_does_not_take_its_neighbours_format():
    requirements = _requirements(
        FieldSpec(field_name="order_date", field_type="date", description="Order date"),
        FieldSpec(
            field_name="delivery_date", field_type="date", description="Delivery date in DD.MM.YYYY"
        ),
    )
    task = "Extract the order date as YYYY-MM-DD and the delivery date as DD.MM.YYYY."

    _apply_type_overrides(requirements, original_text=task)

    by_name = {field.field_name: field for field in requirements.fields}
    assert by_name["order_date"].format == "%Y-%m-%d"
    assert by_name["delivery_date"].format == "%d.%m.%Y"


def _overridden(task: str, **fields: str) -> dict[str, tuple[str, str | None]]:
    requirements = _requirements(
        *[FieldSpec(field_name=n, field_type=t, description=n) for n, t in fields.items()]
    )
    _apply_type_overrides(requirements, original_text=task)
    return {f.field_name: (f.field_type, f.format) for f in requirements.fields}


# Issue #96: a task-level rule to keep dates as written.
def test_a_task_level_rule_to_keep_dates_as_written_keeps_date_fields_as_text():
    task = (
        "Top-level fields:\n"
        "- Drawing title\n"
        "- Drawing date\n"
        "- Revision date (DD/MM/YYYY)\n"
        "\n"
        "Rules:\n"
        "- Preserve original wording, dimensions, dates, and labels.\n"
    )
    requirements = _requirements(
        FieldSpec(field_name="drawing_title", field_type="str", description="Title"),
        FieldSpec(field_name="drawing_date", field_type="date", description="Drawing date"),
        FieldSpec(field_name="revision_date", field_type="date", description="Revision date"),
    )

    _apply_type_overrides(requirements, original_text=task)

    by_name = {field.field_name: field for field in requirements.fields}
    assert (by_name["drawing_date"].field_type, by_name["drawing_date"].format) == ("str", None)
    # The field's own line wins over the task-level rule.
    assert by_name["revision_date"].field_type == "date"
    assert by_name["revision_date"].format == "%d/%m/%Y"
    assert normalize_extracted_data(
        {"drawing_title": "A-101", "drawing_date": "12.10.2025", "revision_date": "2025-10-14"},
        requirements,
    ) == {"drawing_title": "A-101", "drawing_date": "12.10.2025", "revision_date": "14/10/2025"}


def test_the_medical_rule_keeps_only_the_dates_without_a_format_of_their_own():
    task = (
        "Fields:\n"
        "- Date (DD/MM/YYYY)\n"
        "- Patient's date of birth (DD-MM-YYYY)\n"
        "- Visit date\n"
        "\n"
        "Rules:\n"
        "- Preserve dates exactly if the required format cannot be inferred.\n"
    )

    assert _overridden(task, date="date", patient_date_of_birth="date", visit_date="date") == {
        "date": ("date", "%d/%m/%Y"),
        "patient_date_of_birth": ("date", "%d-%m-%Y"),
        "visit_date": ("str", None),
    }


@pytest.mark.parametrize(
    "rule",
    [
        "Preserve original wording, dimensions, dates, and labels.",
        "Preserve dates exactly if the required format cannot be inferred.",
        "Keep all dates as written.",
        "Keep dates exactly as they appear in the document.",
        "Return dates as written; do not normalize them.",
        "Dates must be kept as written.",
        "Dates should remain unchanged.",
        "Leave the dates unchanged.",
        "Copy dates verbatim.",
        "Keep the original date format.",
        "Preserve the original format of all dates.",
        "Do not convert dates.",
        "Never reformat the dates.",
        "Extract date fields as text.",
        "If no format is given, keep dates as written.",
        "Keep dates in their original format.",
        "Keep the dates as they are.",
        "Don't normalise dates; the customer wants them exactly as printed.",
        "Säilytä päivämäärät sellaisinaan.",
        "Säilytä kaikki päivämäärät sellaisinaan.",
        "Päivämäärät tulee säilyttää sellaisinaan.",
        "Päivämäärät kirjataan alkuperäisessä muodossa.",
        "Päivämäärät on säilytettävä muuttamattomina.",
        "Älä muunna päivämääriä.",
        "Keep the following dates as written: invoice date, due date.",
        "Keep all dates as written and return the invoice number in uppercase.",
        "Keep dates as written in all fields.",
        "Keep dates as written in every field.",
        "Säilytä päivämäärät sellaisinaan kaikissa kentissä.",
    ],
)
def test_a_rule_to_keep_dates_as_written_makes_every_date_field_text(rule):
    task = f"Extract the invoice date and the due date.\n{rule}\n"

    assert _overridden(task, invoice_date="date", due_date="str") == {
        "invoice_date": ("str", None),
        "due_date": ("str", None),
    }


def test_words_before_dates_narrow_the_rule_to_those_dates():
    task = "- Drawing date\n- Revision date\nKeep revision dates as written.\n"

    assert _overridden(task, drawing_date="date", revision_date="date") == {
        "drawing_date": ("date", None),
        "revision_date": ("str", None),
    }


def test_a_format_for_all_dates_wins_over_a_rule_to_keep_them():
    task = (
        "Use YYYY-MM-DD for all dates.\n"
        "Preserve original wording, dimensions, dates, and labels.\n"
        "- Drawing date\n"
    )

    assert _overridden(task, drawing_date="date") == {"drawing_date": ("date", "%Y-%m-%d")}


# Issue #97: a date field's context is its own.
def test_a_sentence_about_another_field_on_a_fields_own_line_stays_with_that_field():
    task = (
        "- `order_date`: the order date, formatted DD/MM/YYYY. "
        "Keep `po_number` exactly as written.\n"
    )

    assert _overridden(task, order_date="date", po_number="str") == {
        "order_date": ("date", "%d/%m/%Y"),
        "po_number": ("str", None),
    }


def test_a_format_named_for_another_field_in_a_fields_own_line_is_not_its_own():
    task = (
        "- Order date: when the order was placed, not the delivery date (DD/MM/YYYY)\n"
        "- Delivery date\n"
    )

    assert _overridden(task, order_date="date", delivery_date="date") == {
        "order_date": ("date", None),
        "delivery_date": ("date", "%d/%m/%Y"),
    }


@pytest.mark.parametrize(
    ("task", "expected"),
    [
        ("- Invoice date: printed next to the total, as DD.MM.YYYY\n- Total", "%d.%m.%Y"),
        ("- Invoice date: same format as the due date, DD.MM.YYYY\n- Due date", "%d.%m.%Y"),
        ("- Invoice date: YYYY-MM-DD, unlike the due date which is DD.MM.YYYY", "%Y-%m-%d"),
    ],
)
def test_a_format_after_another_fields_clause_in_a_fields_own_line_stays_its_own(task, expected):
    result = _overridden(task, invoice_date="date", total="str", due_date="date")

    assert result["invoice_date"] == ("date", expected)


def test_a_possessive_label_finds_the_fields_own_line():
    task = "- Patient's date of birth (DD-MM-YYYY)\n"

    assert _overridden(task, patient_date_of_birth="date") == {
        "patient_date_of_birth": ("date", "%d-%m-%Y")
    }


def test_date_inside_date_of_birth_belongs_to_the_longer_field():
    task = "- Date (DD.MM.YYYY)\n- Date of birth (DD/MM/YYYY)\n"

    assert _overridden(task, date="date", date_of_birth="date") == {
        "date": ("date", "%d.%m.%Y"),
        "date_of_birth": ("date", "%d/%m/%Y"),
    }


def test_every_mention_of_a_field_on_a_line_is_read():
    task = "Extract the invoice date. Write the invoice date as DD.MM.YYYY.\n"

    assert _overridden(task, invoice_date="date") == {"invoice_date": ("date", "%d.%m.%Y")}


def test_the_format_nearest_the_field_wins():
    task = "- Order date (YYYY-MM-DD); the scanned forms print DD/MM/YYYY\n"

    assert _overridden(task, order_date="date") == {"order_date": ("date", "%Y-%m-%d")}


@pytest.mark.parametrize(
    ("task", "fields", "expected"),
    [
        (
            "Poimi seuraavat tiedot:\n- Toimituspäivämäärä (PP.KK.VVVV)\n- Tilauspäivämäärä\n",
            {"toimituspaivamaara": "date", "tilauspaivamaara": "date"},
            {"toimituspaivamaara": "%d.%m.%Y", "tilauspaivamaara": None},
        ),
        (
            "Kirjaa tarkastuspäivä muodossa PP.KK.VVVV ja seuraava tarkastus muodossa "
            "VVVV-KK-PP.\n",
            {"tarkastuspaiva": "date", "seuraava_tarkastus": "date"},
            {"tarkastuspaiva": "%d.%m.%Y", "seuraava_tarkastus": "%Y-%m-%d"},
        ),
        (
            "- dueDate (DD.MM.YYYY)\n- invoiceDate\n",
            {"due_date": "date", "invoice_date": "date"},
            {"due_date": "%d.%m.%Y", "invoice_date": None},
        ),
    ],
)
def test_a_field_key_finds_the_name_as_the_task_writes_it(task, fields, expected):
    result = _overridden(task, **fields)

    assert {name: fmt for name, (_, fmt) in result.items()} == expected


@pytest.mark.parametrize(
    ("task", "fields", "expected"),
    [
        # A field named after a preposition is a place or an owner, not a new
        # instruction: the format stays with the date field.
        (
            "- Invoice date: Return the date printed next to the Total in DD/MM/YYYY\n- Total\n",
            {"invoice_date": "date", "total": "str"},
            {"invoice_date": "%d/%m/%Y", "total": None},
        ),
        (
            "Give the start date of the project as YYYY-MM-DD.",
            {"start_date": "date", "project": "str"},
            {"start_date": "%Y-%m-%d", "project": None},
        ),
        (
            "Extract the signing date of the customer as DD.MM.YYYY and the customer name.",
            {"signing_date": "date", "customer": "str"},
            {"signing_date": "%d.%m.%Y", "customer": None},
        ),
        (
            "Extract the delivery date for each supplier in DD.MM.YYYY format.",
            {"delivery_date": "date", "supplier": "str"},
            {"delivery_date": "%d.%m.%Y", "supplier": None},
        ),
        # After "and" it starts one.
        (
            "Extract the order date and for the delivery date use DD.MM.YYYY.",
            {"order_date": "date", "delivery_date": "date"},
            {"order_date": None, "delivery_date": "%d.%m.%Y"},
        ),
    ],
)
def test_a_field_named_as_a_reference_does_not_end_a_date_fields_clause(task, fields, expected):
    result = _overridden(task, **fields)

    assert {name: fmt for name, (_, fmt) in result.items()} == expected


def test_a_format_just_before_a_date_fields_name_is_its_format():
    task = "Use DD/MM/YYYY for the order date and YYYY-MM-DD for the delivery date."

    assert _overridden(task, order_date="date", delivery_date="date") == {
        "order_date": ("date", "%d/%m/%Y"),
        "delivery_date": ("date", "%Y-%m-%d"),
    }


def test_a_plural_label_names_the_field_before_a_rule_to_keep_dates():
    task = "Use DD.MM.YYYY for the order dates. Keep dates as written."

    assert _overridden(task, order_date="date", ship_date="date") == {
        "order_date": ("date", "%d.%m.%Y"),
        "ship_date": ("str", None),
    }


def test_the_written_key_wins_over_the_same_words_run_together():
    task = "- duedate (YYYY-MM-DD)\n- due_date (DD.MM.YYYY)\n"

    assert _overridden(task, due_date="date", duedate="date") == {
        "due_date": ("date", "%d.%m.%Y"),
        "duedate": ("date", "%Y-%m-%d"),
    }


@pytest.mark.parametrize(
    "task",
    [
        "Order date: Convert YYYY-MM-DD to DD/MM/YYYY",
        "Order date: from YYYY-MM-DD into DD/MM/YYYY",
        "Order date: not YYYY-MM-DD but DD/MM/YYYY",
        "Order date: Convert (YYYY-MM-DD) to DD/MM/YYYY",
        'Order date: convert "YYYY-MM-DD" into "DD/MM/YYYY"',
        "Order date: `YYYY-MM-DD` in the source, DD/MM/YYYY",
    ],
)
def test_a_conversion_takes_the_format_it_converts_to(task):
    assert _overridden(task, order_date="date") == {"order_date": ("date", "%d/%m/%Y")}


@pytest.mark.parametrize(
    "task",
    [
        "For shipments only, keep dates as written.",
        "In the line items table, keep dates as written.",
        "Keep dates as written only for the shipment rows.",
        "Do not do the following: keep dates as written.",
    ],
)
def test_a_scoped_or_negated_rule_does_not_keep_every_date_as_text(task):
    assert _overridden(task, invoice_date="date") == {"invoice_date": ("date", None)}


@pytest.mark.parametrize(
    "task",
    [
        "For all documents, keep dates as written.",
        "Do not guess missing values: keep all dates as written.",
    ],
)
def test_a_rule_after_a_whole_task_scope_or_another_instruction_still_counts(task):
    assert _overridden(task, invoice_date="date") == {"invoice_date": ("str", None)}


def test_a_format_for_all_dates_is_read_from_the_clause_that_sets_it():
    task = "Order date: YYYY-MM-DD; use DD/MM/YYYY for all dates"

    assert _overridden(task, order_date="date", delivery_date="date") == {
        "order_date": ("date", "%Y-%m-%d"),
        "delivery_date": ("date", "%d/%m/%Y"),
    }


def test_a_rule_about_all_dates_does_not_name_a_field_called_date():
    task = "- Date (DD/MM/YYYY)\n- Due date\n\nKeep all dates exactly as written.\n"

    assert _overridden(task, date="date", due_date="date") == {
        "date": ("date", "%d/%m/%Y"),
        "due_date": ("str", None),
    }


def test_a_format_before_the_name_of_a_field_typed_date_is_its_format():
    task = "Use DD/MM/YYYY for the deadline. Keep all other dates as written."

    assert _overridden(task, deadline="date", order_date="date") == {
        "deadline": ("date", "%d/%m/%Y"),
        "order_date": ("str", None),
    }


@pytest.mark.parametrize(
    ("task", "kept"),
    [
        ("## Line items\n- Product\n- Keep dates as written.\n", False),
        ("Shipments:\n- Keep dates as written.\n", False),
        ("Shipments:\n- Carrier\n\nKeep dates as written.\n", True),
        ("Rules:\n- Keep dates as written.\n", True),
        ("## Output format\nKeep dates as written.\n", True),
        # A section about the dates, or about the whole document, is for every date.
        ("Dates:\n- Keep all dates as written.\n", True),
        ("## Dates\nKeep all dates as written.\n", True),
        ("Date handling:\n- Keep all dates as written.\n", True),
        ("Päivämäärät:\n- Säilytä päivämäärät sellaisinaan.\n", True),
        (
            "Extract the following from the invoice:\n- Invoice date\n- Keep dates as written\n",
            True,
        ),
        ("Shipment dates:\n- Keep dates as written.\n", False),
        ("Extract the following from each line item:\n- Keep dates as written.\n", False),
        ("## Dates for shipments\nKeep dates as written.\n", False),
        ("Date format for shipments:\n- Keep dates as written.\n", False),
        ("## Date extraction rules\nKeep all dates as written.\n", True),
        ("Date extraction rules:\n- Keep all dates as written.\n", True),
    ],
)
def test_a_rule_under_a_section_about_one_part_is_no_rule_for_every_date(task, kept):
    expected = ("str", None) if kept else ("date", None)

    assert _overridden(task, invoice_date="date") == {"invoice_date": expected}


@pytest.mark.parametrize(
    ("task", "kept"),
    [
        ("## Shipments\n### Rules\n- Keep dates as written.\n", False),
        ("## Rules\n- Keep dates as written.\n## Shipments\n- Carrier\n", True),
    ],
)
def test_a_rules_subsection_belongs_to_the_section_it_is_in(task, kept):
    expected = ("str", None) if kept else ("date", None)

    assert _overridden(task, invoice_date="date") == {"invoice_date": expected}


def test_a_format_for_one_named_date_beside_the_rule_keeps_the_rule():
    task = "Keep all dates as written; use DD/MM/YYYY for the revision date"

    assert _overridden(task, revision_date="date", issue_date="date") == {
        "revision_date": ("date", "%d/%m/%Y"),
        "issue_date": ("str", None),
    }


@pytest.mark.parametrize(
    "task",
    [
        "Keep dates as written; output them as DD/MM/YYYY",
        "Keep dates as written in DD.MM.YYYY format",
    ],
)
def test_a_format_for_the_dates_beside_the_rule_is_no_rule(task):
    assert _overridden(task, issue_date="date") == {"issue_date": ("date", None)}


@pytest.mark.parametrize(
    ("listed", "kept"),
    [
        ("invoice date", ["invoice_date"]),
        ("requested delivery date", ["requested_delivery_date"]),
        ("deadline", ["deadline"]),
        ("the invoice date and the deadline", ["invoice_date", "deadline"]),
        ("InvoiceDate", ["invoice_date"]),
        ("invoice dates", ["invoice_date"]),
    ],
)
def test_a_rule_for_the_following_dates_covers_the_dates_it_lists(listed, kept):
    task = f"Keep the following dates as written: {listed}."
    fields = ["invoice_date", "requested_delivery_date", "actual_delivery_date", "deadline"]

    result = _overridden(task, **dict.fromkeys(fields, "date"))

    assert [name for name in fields if result[name] == ("str", None)] == kept


def test_a_listed_plural_covers_the_plural_field_before_the_singular():
    task = "Keep the following dates as written: invoice dates."

    assert _overridden(task, invoice_date="date", invoice_dates="date") == {
        "invoice_date": ("date", None),
        "invoice_dates": ("str", None),
    }


@pytest.mark.parametrize(
    "task",
    [
        "Date handling: keep the following dates as written: invoice date, due date.",
        "Apply the following rules: keep the following dates as written: invoice date, due date.",
    ],
)
def test_the_list_of_dates_starts_after_the_instruction_that_introduces_it(task):
    assert _overridden(task, invoice_date="date", due_date="date", ship_date="date") == {
        "invoice_date": ("str", None),
        "due_date": ("str", None),
        "ship_date": ("date", None),
    }


def test_iso_for_one_named_date_beside_the_rule_keeps_that_date_a_date():
    task = "Keep dates as written; return the invoice date in ISO format."

    assert _overridden(task, invoice_date="date", due_date="date") == {
        "invoice_date": ("date", None),
        "due_date": ("str", None),
    }


@pytest.mark.parametrize(
    ("task", "shared"),
    [
        ("Return the order date and delivery date as DD/MM/YYYY", 2),
        ("Return the order date, the delivery date and the due date as DD/MM/YYYY", 3),
        ("- Order date and delivery date (DD/MM/YYYY)", 2),
        ("Extract the order date and delivery date (DD/MM/YYYY).", 2),
    ],
)
def test_date_fields_joined_by_and_share_the_format_after_them(task, shared):
    result = _overridden(task, order_date="date", delivery_date="date", due_date="date")

    formats = [("date", "%d/%m/%Y")] * shared + [("date", None)] * (3 - shared)
    assert list(result.values()) == formats


def test_a_long_task_line_is_read_quickly():
    padding = " " * 3000
    joins = "and" + " then" * 20_000
    task = (
        f"- Order date\n# Notes{padding}x\nRules:{padding * 10}x\nKeep all dates as written.\n"
        f"Extract the totals {joins} x.\n"
    )

    start = time.perf_counter()
    result = _overridden(task, order_date="date")

    assert time.perf_counter() - start < 1
    assert result == {"order_date": ("str", None)}


def test_a_long_text_with_many_formats_is_read_quickly():
    from gaik.software_components.extractor.schema import _detect_date_format

    start = time.perf_counter()
    found = _detect_date_format("Order date: DD/MM/YYYY (or) " * 15_000)

    assert time.perf_counter() - start < 1
    assert found == "%d/%m/%Y"


def test_a_format_marked_as_the_output_wins_over_the_source_format():
    task = "- Order date: YYYY-MM-DD in the source; output DD/MM/YYYY"

    assert _overridden(task, order_date="date") == {"order_date": ("date", "%d/%m/%Y")}


@pytest.mark.xfail(strict=True, reason="known limit: the item's next line is about the source")
def test_known_limit_a_following_line_about_the_source_gives_its_format():
    task = (
        "### observation_date\n"
        "Date the fault was observed.\n"
        "The log file prints its timestamps as DD/MM/YYYY.\n"
    )

    assert _overridden(task, observation_date="date") == {"observation_date": ("date", None)}


@pytest.mark.xfail(strict=True, reason="known limit: a description that only mentions a format")
def test_known_limit_a_description_that_mentions_a_format_gives_it():
    requirements = _requirements(
        FieldSpec(
            field_name="invoice_date",
            field_type="date",
            description="Invoice date; the document prints it as DD.MM.YYYY",
        )
    )

    _apply_type_overrides(
        requirements, original_text="Extract the invoice number and the invoice date."
    )

    assert requirements.fields[0].format is None
