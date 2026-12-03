"""Issue #105: a field name becomes a readable ASCII key, and camelCase is split."""

import pytest
from gaik.software_components.extractor import ExtractionRequirements, FieldSpec, field_key
from gaik.software_components.extractor.schema import _sanitize_field_name


@pytest.mark.parametrize(
    ("name", "key"),
    [
        # The table of #105.
        ("toimituspäivämäärä", "toimituspaivamaara"),
        ("työmaan_sää", "tyomaan_saa"),
        ("sää", "saa"),
        ("größe", "grosse"),
        ("dueDate", "due_date"),
        ("dateOfBirth", "date_of_birth"),
        ("Order Date", "order_date"),
        # Letters Unicode does not decompose.
        ("Maße", "masse"),
        ("Øresund", "oresund"),
        ("Łódź", "lodz"),
        ("ışık", "isik"),
        ("İstanbul", "istanbul"),
        ("Æble", "aeble"),
        # camelCase and acronyms.
        ("PONumber", "po_number"),
        ("invoiceID", "invoice_id"),
        ("HTTPStatus", "http_status"),
        ("pHValue", "ph_value"),
        ("ORDER_DATE", "order_date"),
        # A one-letter prefix is no word.
        ("iPhone", "iphone"),
        ("pH", "ph"),
        ("my_iPhone_model", "my_iphone_model"),
        # Nor is a one-letter suffix, or a capital that ends a word.
        ("MHz", "mhz"),
        ("GmbH", "gmbh"),
        ("MWh", "mwh"),
        ("USt-IdNr.", "ust_id_nr"),
        ("macOS", "mac_os"),
        ("invoiceNumber", "invoice_number"),
        ("HTTPServer", "http_server"),
        ("kWhPrice", "kwh_price"),
        # Digits, symbols and letters without an ASCII form, as before.
        ("Line2Total", "line2total"),
        ("area_m²", "area_m"),
        ("unit-price", "unit_price"),
        ("total_(eur)", "total_eur"),
        ("名前", ""),
    ],
)
def test_a_field_name_becomes_a_readable_ascii_key(name, key):
    assert field_key(name) == key


@pytest.mark.parametrize("name", ["order_date", "toimituspaivamaara", "line2total", "a_b_c"])
def test_a_snake_case_ascii_name_is_its_own_key(name):
    assert field_key(name) == name
    assert FieldSpec(field_name=name, field_type="str", description="x").field_name == name


def test_every_short_snake_case_ascii_name_is_its_own_key():
    import itertools

    letters = "abz09_"
    for size in range(1, 6):
        for chars in itertools.product(letters, repeat=size):
            name = "".join(chars)
            if name[0].isalpha() and name[-1] != "_" and "__" not in name:
                assert field_key(name) == name, name


def test_a_key_is_its_own_key_for_every_character():
    for code_point in range(0x10000):
        if 0xD800 <= code_point <= 0xDFFF:
            continue
        for name in (chr(code_point), f"ab{chr(code_point)}Cd"):
            key = field_key(name)
            assert key.isascii() and field_key(key) == key, (hex(code_point), key)


def test_a_name_gets_one_key_however_its_accents_are_encoded():
    import unicodedata

    decomposed = unicodedata.normalize("NFD", "déjàVu")
    assert decomposed != "déjàVu"
    assert field_key(decomposed) == field_key("déjàVu") == "deja_vu"


@pytest.mark.parametrize("name", ["modelDump", "model_validate", "model_config"])
def test_a_key_pydantic_reserves_is_refused_where_the_name_is_given(name):
    with pytest.raises(ValueError, match="reserved by Pydantic"):
        FieldSpec(field_name=name, field_type="str", description="x")


@pytest.mark.parametrize("name", ["model_number", "model_name", "modelYear"])
def test_other_model_names_are_keys_as_usual(name):
    assert FieldSpec(field_name=name, field_type="str", description="x").field_name == (
        field_key(name)
    )


def test_fieldspec_uses_the_key():
    spec = FieldSpec(field_name="toimituspäivämäärä", field_type="date", description="x")
    assert spec.field_name == "toimituspaivamaara"
    assert FieldSpec(field_name="dueDate", field_type="date", description="x").field_name == (
        "due_date"
    )


@pytest.mark.parametrize("name", ["名前", "123_total", "²"])
def test_a_name_without_a_leading_ascii_letter_is_refused_as_before(name):
    with pytest.raises(ValueError, match="start with a letter"):
        FieldSpec(field_name=name, field_type="str", description="x")


@pytest.mark.parametrize(
    ("first", "second"),
    [("sää", "saa"), ("Maße", "Masse"), ("dueDate", "due_date")],
)
def test_two_names_with_one_key_are_refused(first, second):
    # Before, "sää" and "saa" were the keys "s" and "saa", and "Maße" was "ma_e":
    # now they fold to one key, which would hold one value for two fields.
    assert field_key(first) == field_key(second)
    with pytest.raises(ValueError, match="Duplicate field_name"):
        ExtractionRequirements(
            use_case_name="t",
            fields=[
                FieldSpec(field_name=first, field_type="str", description="a"),
                FieldSpec(field_name=second, field_type="str", description="b"),
            ],
        )


def test_a_collection_name_gets_the_same_key():
    assert _sanitize_field_name("Rivitiedot ääniraportista") == "rivitiedot_aaniraportista"
    assert _sanitize_field_name("lineItems") == "line_items"
    assert _sanitize_field_name("名前") == "records"


def _analysis(*names: str):
    from gaik.software_components.extractor.schema import ChildContainerSpec, StructureAnalysis

    return StructureAnalysis(
        structure_type="parent_with_nested_list",
        parent_container_name="",
        parent_description="",
        item_description="",
        reasoning="test",
        child_containers=[
            ChildContainerSpec(container_name=name, container_description=name) for name in names
        ],
    )


def test_two_spellings_of_one_collection_name_one_collection():
    from gaik.software_components.extractor.schema import _resolve_child_containers

    specs = _resolve_child_containers(_analysis("lineItems", "line_items"))
    assert [spec.container_name for spec in specs] == ["line_items"]


def test_two_collections_whose_words_fold_to_one_key_are_refused():
    from gaik.software_components.extractor.schema import _resolve_child_containers

    with pytest.raises(ValueError, match="same key 'masse'"):
        _resolve_child_containers(_analysis("Maße", "Masse"))


def test_a_collection_name_pydantic_reserves_is_refused():
    with pytest.raises(ValueError, match="reserved by Pydantic"):
        _sanitize_field_name("modelConfig")


def _parent_with(field_type: str):
    from gaik.software_components.extractor.schema import (
        ChildRequirements,
        _create_parent_with_nested_list_model,
    )

    parent = ExtractionRequirements(
        use_case_name="t",
        fields=[FieldSpec(field_name="Masse", field_type=field_type, description="x")],
    )
    child = ChildRequirements(
        container_name=_sanitize_field_name("Maße"),
        container_description="rows",
        requirements=ExtractionRequirements(
            use_case_name="rows",
            fields=[FieldSpec(field_name="width", field_type="str", description="w")],
        ),
    )
    return _create_parent_with_nested_list_model(parent_requirements=parent, children=[child])


def test_a_parent_value_and_a_collection_with_one_key_are_refused():
    with pytest.raises(ValueError, match="same key 'masse'"):
        _parent_with("str")


def test_a_saved_schema_whose_parent_value_has_a_collections_key_still_loads():
    # A folder saved by an older release, where the collection replaced the value.
    from gaik.software_components.extractor.saved_schema import rebuild_from_requirements
    from gaik.software_components.extractor.schema import (
        ChildRequirements,
        CompositeExtractionRequirements,
    )

    def fields(name: str, field_type: str) -> ExtractionRequirements:
        return ExtractionRequirements(
            use_case_name=name,
            fields=[FieldSpec(field_name=name, field_type=field_type, description="x")],
        )

    requirements = CompositeExtractionRequirements(
        parent_requirements=fields("lines", "str"),
        children=[
            ChildRequirements(
                container_name="lines",
                container_description="rows",
                requirements=fields("width", "str"),
            )
        ],
    )

    with pytest.warns(UserWarning, match="'lines' has the key of a repeated collection"):
        model = rebuild_from_requirements("lines_Extraction", requirements)
    assert model is not None and list(model.model_fields) == ["lines"]
    (row_model,) = model.model_fields["lines"].annotation.__args__
    assert list(row_model.model_fields) == ["width"]


def test_a_parent_list_with_a_collections_key_is_that_collection():
    model = _parent_with("list[str]")
    assert list(model.model_fields) == ["masse"]
    (row_model,) = model.model_fields["masse"].annotation.__args__
    assert list(row_model.model_fields) == ["width"]
