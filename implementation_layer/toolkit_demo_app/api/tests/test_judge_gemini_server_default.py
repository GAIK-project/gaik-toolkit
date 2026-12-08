"""The judge runs the deployment's own Gemini model, which goes through LiteLLM."""

from __future__ import annotations

import pytest
from api.routers import llm_judge
from api.utils import model_settings


@pytest.fixture(autouse=True)
def gemini_api_deployment(monkeypatch):
    for name in ("GOOGLE_CLOUD_LOCATION_FALLBACK", "EMBEDDING_MODEL", "LITELLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEMO_LLM_PROVIDER", "google")
    monkeypatch.setenv("DEMO_LLM_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("GOOGLE_API_KEY", "g-key")
    monkeypatch.setattr(model_settings, "_litellm_takes_plain_models", lambda: True)
    monkeypatch.setattr(llm_judge, "server_api_config", lambda: _server_config())


def _server_config():
    from api.utils.config import server_api_config

    return server_api_config(team=True)


def test_a_google_judge_gets_the_gemini_server_model():
    config = llm_judge._server_default("google")

    assert config is not None
    assert config["provider"] == "litellm"
    assert config["model"] == "gemini-2.5-flash"


def test_another_provider_does_not_get_it():
    assert llm_judge._server_default("anthropic") is None
