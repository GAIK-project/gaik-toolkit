"""The demo's model calls stay in the region it names."""

from __future__ import annotations

import pytest
from api.utils import model_settings
from api.utils.model_settings import region_overrides


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("GOOGLE_CLOUD_LOCATION", "GOOGLE_CLOUD_LOCATION_FALLBACK"):
        monkeypatch.delenv(name, raising=False)


def test_vertex_is_named_the_eu_so_gaik_never_falls_back_by_itself():
    from gaik.software_components.llm import get_llm_config

    overrides = region_overrides("vertex")
    config = get_llm_config("vertex", project_id="p", model="gemini-test", **overrides)

    assert overrides == {"location": "eu"}
    assert config["location"] == "eu"
    assert config.get("location_fallback") is None


def test_vertex_takes_its_location_and_a_named_fallback_from_the_environment(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "europe-north1")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION_FALLBACK", "europe-west4")
    assert region_overrides("vertex") == {
        "location": "europe-north1",
        "location_fallback": "europe-west4",
    }


@pytest.mark.parametrize("provider", ["azure", "openai", "aitta", "anthropic_foundry"])
def test_other_providers_get_nothing_added(provider):
    assert region_overrides(provider) == {}


def _request_config_for(chosen_provider: str, model: str = "gemini-x") -> dict:
    chosen = type("Chosen", (), {"provider": chosen_provider, "model": model})()
    settings_token = model_settings._settings.set(None)
    server_token = model_settings._server_model.set(chosen)
    try:
        return model_settings.get_request_api_config()
    finally:
        model_settings._server_model.reset(server_token)
        model_settings._settings.reset(settings_token)


def test_the_server_model_path_sends_vertex_through_litellm_in_the_eu(monkeypatch):
    monkeypatch.setenv("GOOGLE_PROJECT_ID", "p")
    monkeypatch.setattr(model_settings, "_litellm_takes_plain_models", lambda: True)

    config = _request_config_for("vertex")

    assert config["provider"] == "litellm"
    assert config["model"] == "gemini-x"
    assert config["vertex_location"] == "eu"


def test_the_server_model_path_keeps_the_google_connector_with_a_fallback(monkeypatch):
    monkeypatch.setenv("GOOGLE_PROJECT_ID", "p")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION_FALLBACK", "global")

    config = _request_config_for("vertex")

    assert config["provider"] == "vertex"
    assert config["location"] == "eu"
    assert config["location_fallback"] == "global"
