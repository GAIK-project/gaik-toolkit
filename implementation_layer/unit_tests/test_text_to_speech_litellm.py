"""A LiteLLM config makes speech through gaik's LiteLLM connector."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("litellm")

from gaik.software_components.llm import litellm_provider  # noqa: E402
from gaik.software_components.text_to_speech import TextToSpeech  # noqa: E402

CONFIG = {
    "provider": "litellm",
    "model": "gpt-4o",
    "litellm_provider": "azure",
    "api_key": "k",
    "base_url": "https://res1.openai.azure.com",
    "api_version": "2025-03-01-preview",
    "speech_model": "gpt-4o-mini-tts",
}


@pytest.fixture
def requests(monkeypatch):
    seen: list[dict] = []

    def speech(**kwargs):
        seen.append(kwargs)
        return SimpleNamespace(content=b"MP3")

    monkeypatch.setattr(litellm_provider.litellm, "speech", speech)
    return seen


def test_speech_goes_through_litellm_with_the_configured_model(requests):
    speaker = TextToSpeech(CONFIG, language="fi")

    result = speaker.synthesize("Hei maailma", voice="coral", response_format="wav")

    assert result.audio_bytes == b"MP3"
    assert result.model == "gpt-4o-mini-tts" and result.content_type == "audio/wav"
    (request,) = requests
    assert (request["model"], request["custom_llm_provider"]) == ("gpt-4o-mini-tts", "azure")
    assert (request["input"], request["voice"], request["response_format"]) == (
        "Hei maailma",
        "coral",
        "wav",
    )
    # A GPT speech model gets the language line as instructions.
    assert "instructions" in request


def test_an_explicit_model_wins_over_the_config(requests):
    speaker = TextToSpeech(CONFIG, model="tts-1-eu", send_instructions=False)

    speaker.synthesize("Hello", speed=1.2)

    (request,) = requests
    assert request["model"] == "tts-1-eu"
    assert request["speed"] == 1.2 and "instructions" not in request


def test_a_litellm_config_without_a_speech_model_is_refused():
    config = {key: value for key, value in CONFIG.items() if key != "speech_model"}

    with pytest.raises(NotImplementedError, match="LITELLM_SPEECH_MODEL"):
        TextToSpeech(config)
    # A plain name would go to the chat model's service; a prefixed one names its own.
    with pytest.raises(NotImplementedError, match="LITELLM_SPEECH_MODEL"):
        TextToSpeech(config, model="tts-1")
    assert TextToSpeech(config, model="azure/tts-hd").model == "azure/tts-hd"


@pytest.mark.parametrize("model", ["azure/tts-hd", "openai/tts-1"])
def test_a_prefixed_tts_1_model_gets_no_instructions(requests, model):
    TextToSpeech(CONFIG, model=model, send_instructions=True).synthesize("Hei")

    (request,) = requests
    assert "instructions" not in request and request["voice"] == "alloy"
