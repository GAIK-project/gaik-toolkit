"""The Extractor demo's fields mode: the model and the field specs use the same names."""

import asyncio

import pytest
from api.routers import extractor
from fastapi import HTTPException


def _extract(monkeypatch, fields):
    seen = {}

    class FakeExtractor:
        def __init__(self, *args, **kwargs):
            pass

    async def run_extraction(_extractor, model, requirements, *args):
        seen["model"] = list(model.model_fields)
        seen["specs"] = [spec.field_name for spec in requirements.fields]
        return extractor.ExtractResponse(results=[], document_count=1)

    monkeypatch.setattr("gaik.software_components.extractor.DataExtractor", FakeExtractor)
    monkeypatch.setattr(extractor, "get_api_config", lambda: {"model": "m"})
    monkeypatch.setattr(extractor, "get_model_options", lambda config: {})
    monkeypatch.setattr(extractor, "_run_extraction", run_extraction)
    request = extractor.ExtractRequest(documents=["text"], user_requirements="x", fields=fields)
    asyncio.run(extractor.extract_data(request))
    return seen


def test_the_model_uses_the_normalised_field_names(monkeypatch):
    seen = _extract(monkeypatch, {"unit-price": "Price", "total_(eur)": "Total"})
    assert seen["model"] == seen["specs"] == ["unit_price", "total_eur"]


def test_two_names_for_the_same_field_are_a_bad_request(monkeypatch):
    with pytest.raises(HTTPException) as caught:
        _extract(monkeypatch, {"unit-price": "Price", "unit_price": "Price again"})
    assert caught.value.status_code == 400


@pytest.mark.parametrize(
    ("fields", "named"),
    [
        ({"unit-price": "Price", "unit_price": "Price again"}, '"unit-price" and "unit_price"'),
        ({"sää": "Weather", "saa": "Gets", "x": "X"}, '"sää" and "saa"'),
    ],
)
def test_the_bad_request_names_the_fields_that_share_a_key(monkeypatch, fields, named):
    if extractor.field_key("sää") != "saa":
        pytest.skip("the installed gaik has no field_key yet")
    with pytest.raises(HTTPException) as caught:
        _extract(monkeypatch, fields)
    assert caught.value.status_code == 400
    assert named in caught.value.detail


@pytest.mark.parametrize("name", ["123", "modelConfig"])
def test_a_name_that_cannot_be_a_key_is_a_bad_request(monkeypatch, name):
    if name == "modelConfig" and extractor.field_key("modelConfig") != "model_config":
        pytest.skip("the installed gaik has no field_key yet")
    with pytest.raises(HTTPException) as caught:
        _extract(monkeypatch, {name: "A field", "total": "Total"})
    assert caught.value.status_code == 400
    assert f'"{name}"' in caught.value.detail


def test_two_names_without_a_key_are_each_a_name_that_cannot_be_used(monkeypatch):
    with pytest.raises(HTTPException) as caught:
        _extract(monkeypatch, {"名前": "Name", "名称": "Title"})
    assert caught.value.status_code == 400
    assert 'Field "名前" cannot be used' in caught.value.detail
