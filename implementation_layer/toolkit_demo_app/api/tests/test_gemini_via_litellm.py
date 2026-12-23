"""Gemini menu models run through gaik's LiteLLM connector, in the region named."""

from __future__ import annotations

import json

import pytest
from api.utils import model_settings
from api.utils.model_settings import litellm_config

# The real detector, kept before the fixture below replaces it for the other tests.
TAKES_PLAIN_MODELS = model_settings._litellm_takes_plain_models
ACCOUNT = json.dumps({"type": "service_account", "project_id": "p"})


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in (
        "GOOGLE_CLOUD_LOCATION",
        "GOOGLE_CLOUD_LOCATION_FALLBACK",
        "LITELLM_API_KEY",
        "LITELLM_BASE_URL",
        "LITELLM_API_VERSION",
        "EMBEDDING_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GOOGLE_PROJECT_ID", "demo-project")
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", ACCOUNT)
    # The demo's local environment may lack litellm; the detector has its own tests.
    monkeypatch.setattr(model_settings, "_litellm_takes_plain_models", lambda: True)


def test_a_vertex_model_keeps_its_name_and_the_eu():
    config = litellm_config("vertex", "gemini-4-argon")

    assert config["provider"] == "litellm"
    assert config["model"] == "gemini-4-argon"
    assert config["litellm_provider"] == "vertex_ai"
    assert config["vertex_project"] == "demo-project"
    assert config["vertex_location"] == "eu"
    assert config["vertex_credentials"] == ACCOUNT


def test_a_vertex_model_takes_the_location_the_deployment_names(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "europe-north1")

    assert litellm_config("vertex", "gemini-4-argon")["vertex_location"] == "europe-north1"


def test_a_named_fallback_keeps_gaiks_google_connector(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION_FALLBACK", "global")

    assert litellm_config("vertex", "gemini-4-argon") is None


def test_a_gemini_api_model_uses_the_google_key(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "g-key")

    config = litellm_config("google", "gemini-4-argon")

    assert config["litellm_provider"] == "gemini"
    assert config["api_key"] == "g-key"


def test_the_deployments_own_litellm_settings_are_not_inherited(monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "other")
    monkeypatch.setenv("LITELLM_BASE_URL", "https://proxy.example")
    monkeypatch.setenv("LITELLM_TRANSCRIPTION_MODEL", "azure/whisper")
    monkeypatch.setenv("LITELLM_SPEECH_MODEL", "azure/tts")

    config = litellm_config("vertex", "gemini-4-argon")

    assert config["api_key"] is None
    assert config["base_url"] is None
    assert (config["transcription_model"], config["speech_model"]) == ("", "")


def test_embeddings_stay_on_the_same_service():
    assert litellm_config("vertex", "gemini-4-argon")["embedding_model"] == (
        "vertex_ai/gemini-embedding-001"
    )


@pytest.mark.parametrize("provider", ["azure", "openai", "aitta"])
def test_other_providers_keep_their_own_connector(provider):
    assert litellm_config(provider, "some-model") is None


def test_the_config_builds_gaiks_litellm_client():
    pytest.importorskip("litellm")
    from gaik.software_components.llm.factory import create_llm_client

    client = create_llm_client(litellm_config("vertex", "gemini-4-argon"))

    assert client.provider == "litellm"
    assert client.model == "gemini-4-argon"


def test_an_older_gaik_keeps_the_google_connector(monkeypatch):
    from gaik.software_components.llm import providers

    monkeypatch.delattr(providers, "LITELLM_PLAIN_MODELS")

    assert TAKES_PLAIN_MODELS() is False


def test_without_litellm_installed_the_google_connector_stays(monkeypatch):
    import importlib.util

    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name, *a: None if name == "litellm" else real(name, *a)
    )

    assert TAKES_PLAIN_MODELS() is False


def test_an_openai_embedding_setting_is_not_sent_to_gemini(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-small")

    assert litellm_config("vertex", "gemini-4-argon")["embedding_model"] == (
        "vertex_ai/gemini-embedding-001"
    )


def test_a_gemini_embedding_setting_is_kept(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL", "gemini-embedding-002")

    assert litellm_config("vertex", "gemini-4-argon")["embedding_model"] == (
        "vertex_ai/gemini-embedding-002"
    )


def test_the_menu_provider_stays_vertex():
    from api.utils.model_settings import menu_provider

    assert menu_provider(litellm_config("vertex", "gemini-4-argon")) == "vertex"
    assert menu_provider({"provider": "azure", "model": "gpt-6-luna"}) == "azure"


def test_the_deployments_own_gemini_model_runs_through_litellm(monkeypatch):
    from api.utils.config import server_api_config

    monkeypatch.setenv("DEMO_LLM_PROVIDER", "vertex")
    monkeypatch.setenv("DEMO_LLM_MODEL", "gemini-4-argon")

    config = server_api_config(team=True)

    assert config["provider"] == "litellm"
    assert config["model"] == "gemini-4-argon"
    assert config["vertex_location"] == "eu"


def test_report_demos_still_list_the_catalogues_gemini_models(monkeypatch):
    from api.utils import model_allow_list
    from api.utils.model_settings import ServerModel

    monkeypatch.setattr(
        model_allow_list,
        "_server_config",
        lambda: litellm_config("vertex", "gemini-4-argon"),
    )
    entry = ServerModel(provider="vertex", model="gemini-4-carbon", label="Gemini 4 Carbon")
    monkeypatch.setattr(model_allow_list, "server_models", lambda: [entry])

    assert "gemini-4-carbon" in model_allow_list.chat_models()


@pytest.mark.parametrize("name", ["text-embedding-005", "text-multilingual-embedding-002"])
def test_a_google_embedding_setting_without_the_gemini_prefix_is_kept(monkeypatch, name):
    monkeypatch.setenv("EMBEDDING_MODEL", name)

    assert litellm_config("vertex", "gemini-4-argon")["embedding_model"] == f"vertex_ai/{name}"


def test_an_ada_embedding_setting_is_not_sent_to_gemini(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-ada-002")

    assert litellm_config("vertex", "gemini-4-argon")["embedding_model"] == (
        "vertex_ai/gemini-embedding-001"
    )
