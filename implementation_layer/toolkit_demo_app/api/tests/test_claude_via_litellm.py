"""Claude menu models run through gaik's LiteLLM connector, on the address checked."""

from __future__ import annotations

import pytest
from api.routers import llm_judge
from api.utils import model_settings
from api.utils.model_settings import litellm_config

# The real detector, kept before the fixture below replaces it for the other tests.
SENDS_CLAUDE = model_settings._litellm_sends_claude


@pytest.fixture(autouse=True)
def claude_env(monkeypatch):
    for name in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_MAX_TOKENS",
        "LITELLM_API_KEY",
        "LITELLM_BASE_URL",
        "LITELLM_API_VERSION",
        "LITELLM_EMBEDDING_MODEL",
        "DEMO_LLM_PROVIDER",
        "DEMO_LLM_MODEL",
        "DEMO_SERVER_MODELS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_FOUNDRY_API_KEY", "foundry-key")
    monkeypatch.setenv("ANTHROPIC_FOUNDRY_RESOURCE", "gaik-res")
    # The demo's local environment may lack litellm; the detectors have their own tests.
    monkeypatch.setattr(model_settings, "_litellm_takes_plain_models", lambda: True)
    monkeypatch.setattr(model_settings, "_litellm_sends_claude", lambda: True)


def test_a_foundry_model_keeps_its_name_and_the_deployments_resource():
    config = litellm_config("anthropic_foundry", "claude-sonnet-5-6")

    assert config["provider"] == "litellm"
    assert config["model"] == "claude-sonnet-5-6"
    assert config["litellm_provider"] == "azure_ai"
    assert config["menu_provider"] == "anthropic_foundry"
    assert config["base_url"] == "https://gaik-res.services.ai.azure.com"
    assert config["api_key"] == "foundry-key"


def test_the_output_limit_follows_anthropic_max_tokens(monkeypatch):
    assert litellm_config("anthropic_foundry", "claude-haiku-5-5")["max_tokens"] == 16000

    monkeypatch.setenv("ANTHROPIC_MAX_TOKENS", "4000")

    assert litellm_config("anthropic_foundry", "claude-haiku-5-5")["max_tokens"] == 4000


def test_a_resource_that_names_another_host_is_refused(monkeypatch):
    from gaik.software_components.endpoints import EndpointNotAllowedError

    monkeypatch.setenv("ANTHROPIC_FOUNDRY_RESOURCE", "evil.example.com/x")

    with pytest.raises(EndpointNotAllowedError):
        litellm_config("anthropic_foundry", "claude-sonnet-5-6")


def test_the_anthropic_api_gets_its_own_address_named(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-key")

    config = litellm_config("anthropic", "claude-opus-5-6")

    assert config["litellm_provider"] == "anthropic"
    assert config["api_key"] == "a-key"
    # Named, so LiteLLM never reads ANTHROPIC_API_BASE itself, unchecked.
    assert config["base_url"] == "https://api.anthropic.com"


def test_an_anthropic_base_url_the_deployment_sets_is_passed_on_to_be_checked(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://proxy.example.org")

    assert litellm_config("anthropic", "claude-opus-5-6")["base_url"] == (
        "https://proxy.example.org"
    )


def test_a_litellm_key_endpoint_or_embedding_of_the_deployment_is_never_inherited(monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "other-key")
    monkeypatch.setenv("LITELLM_BASE_URL", "https://other.example.org")
    monkeypatch.setenv("LITELLM_EMBEDDING_MODEL", "azure/text-embedding-3-small")
    monkeypatch.setenv("LITELLM_TRANSCRIPTION_MODEL", "azure/whisper")
    monkeypatch.setenv("LITELLM_SPEECH_MODEL", "azure/tts")

    config = litellm_config("anthropic_foundry", "claude-sonnet-5-6")

    assert config["api_key"] == "foundry-key"
    assert config["base_url"] == "https://gaik-res.services.ai.azure.com"
    assert config["embedding_model"] == ""
    assert (config["transcription_model"], config["speech_model"]) == ("", "")


def test_an_older_gaik_keeps_the_claude_connector(monkeypatch):
    from gaik.software_components.llm import providers

    monkeypatch.setattr(model_settings, "_litellm_sends_claude", SENDS_CLAUDE)
    monkeypatch.delattr(providers, "LITELLM_CLAUDE", raising=False)

    assert litellm_config("anthropic_foundry", "claude-sonnet-5-6") is None


def test_a_gaik_without_plain_models_keeps_the_claude_connector(monkeypatch):
    monkeypatch.setattr(model_settings, "_litellm_sends_claude", SENDS_CLAUDE)
    monkeypatch.setattr(model_settings, "_litellm_takes_plain_models", lambda: False)

    assert litellm_config("anthropic_foundry", "claude-sonnet-5-6") is None


def test_the_config_builds_gaiks_litellm_client():
    pytest.importorskip("litellm")
    from gaik.software_components.llm.factory import create_llm_client

    client = create_llm_client(litellm_config("anthropic_foundry", "claude-sonnet-5-6"))

    assert client.provider == "litellm"
    assert client.model == "claude-sonnet-5-6"


def test_a_menu_pick_of_claude_runs_through_litellm(monkeypatch):
    chosen = model_settings.ServerModel("anthropic_foundry", "claude-haiku-5-5", "Claude Haiku 5.5")
    token = model_settings._server_model.set(chosen)
    try:
        config = model_settings.get_request_api_config()
    finally:
        model_settings._server_model.reset(token)

    assert config["provider"] == "litellm"
    assert config["litellm_provider"] == "azure_ai"


def test_the_deployments_claude_model_leads_the_menu_under_its_provider(monkeypatch):
    monkeypatch.setenv("DEMO_LLM_PROVIDER", "anthropic_foundry")
    monkeypatch.setenv("DEMO_LLM_MODEL", "claude-haiku-5-5")

    assert model_settings._server_default() == ("anthropic_foundry", "claude-haiku-5-5")


def test_the_foundry_claude_judge_runs_through_litellm(monkeypatch):
    seen = {}

    class Judge:
        def __init__(self, *, config, model):
            seen.update(config=config, model=model)

    import gaik.software_components.validators as validators

    monkeypatch.setattr(validators, "LLMJudge", Judge)
    monkeypatch.setattr(llm_judge, "get_request_api_config", lambda: None)
    monkeypatch.setattr(llm_judge, "_server_default", lambda provider: None)
    monkeypatch.setattr(llm_judge, "request_is_staff", lambda: True)
    monkeypatch.setattr(llm_judge, "_offered_models", lambda provider: ["claude-sonnet-5-6"])
    monkeypatch.setattr(llm_judge, "check_model", lambda model, offered: None)

    llm_judge._make_judge("anthropic", "claude-sonnet-5-6")

    assert seen["config"]["provider"] == "litellm"
    assert seen["config"]["litellm_provider"] == "azure_ai"
    assert seen["model"] == "claude-sonnet-5-6"


def test_the_anthropic_base_url_host_is_trusted_as_the_claude_connector_trusts_it(monkeypatch):
    pytest.importorskip("litellm")
    from gaik.software_components.llm.factory import create_llm_client

    monkeypatch.delenv("GAIK_ALLOWED_ENDPOINT_HOSTS", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://proxy.example.org")

    client = create_llm_client(litellm_config("anthropic", "claude-opus-5-6"))

    assert client.model == "claude-opus-5-6"


def test_without_anthropic_base_url_no_other_host_is_allowed(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-key")

    assert litellm_config("anthropic", "claude-opus-5-6")["allowed_endpoint_hosts"] is None


@pytest.mark.parametrize("model", ["sonnet-prod", "gaik-claude-sonnet"])
def test_a_foundry_deployment_not_named_claude_keeps_the_claude_connector(model):
    assert litellm_config("anthropic_foundry", model) is None
