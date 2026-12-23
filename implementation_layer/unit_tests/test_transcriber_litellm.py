"""A LiteLLM config transcribes through gaik's LiteLLM connector."""

from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("litellm")

from gaik.software_components.llm import litellm_provider  # noqa: E402
from gaik.software_components.llm.base import UsageCounter  # noqa: E402
from gaik.software_components.transcriber import transcriber as module  # noqa: E402

CONFIG = {
    "provider": "litellm",
    "model": "gpt-4o",
    "litellm_provider": "azure",
    "api_key": "k",
    "base_url": "https://res1.openai.azure.com",
    "api_version": "2025-03-01-preview",
    "transcription_model": "whisper-eu",
    "max_retries": 0,
}


class _Audio:
    def __len__(self):
        return 2000

    def __getitem__(self, _slice):
        return self

    def export(self, path, format):  # noqa: A002 - PyDub signature
        Path(path).write_bytes(b"synthetic audio")


@pytest.fixture
def requests(monkeypatch):
    seen: list[dict] = []

    def transcription(**kwargs):
        seen.append({**kwargs, "file": kwargs["file"].read()})
        usage = SimpleNamespace(type="duration", seconds=1.5)
        return SimpleNamespace(text=f"part {len(seen)}", usage=usage)

    monkeypatch.setattr(litellm_provider.litellm, "transcription", transcription)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    return seen


def test_a_litellm_config_is_accepted_and_uses_its_transcription_model(tmp_path):
    transcriber = module.Transcriber(CONFIG, output_dir=tmp_path)

    assert transcriber._resolve_transcription_model() == "whisper-eu"


def test_the_configs_own_prefixed_model_may_be_named_again(tmp_path):
    config = {**CONFIG, "transcription_model": "azure/whisper"}
    transcriber = module.Transcriber(
        config, output_dir=tmp_path, transcription_model="azure/whisper"
    )

    assert transcriber._resolve_transcription_model() == "azure/whisper"


CLAUDE_ON_FOUNDRY = {
    "provider": "litellm",
    "model": "claude-sonnet-5-6",
    "litellm_provider": "azure_ai",
    "api_key": "k",
    "base_url": "https://res1.services.ai.azure.com",
    "transcription_model": "",
}
GEMINI_ON_VERTEX = {
    "provider": "litellm",
    "model": "gemini-2.5-flash",
    "litellm_provider": "vertex_ai",
    "vertex_location": "eu",
}


@pytest.mark.parametrize("config", [CLAUDE_ON_FOUNDRY, GEMINI_ON_VERTEX])
@pytest.mark.parametrize("model", [None, "gpt-4o-transcribe", "whisper", "gemini-4-hydrogen"])
def test_a_config_without_an_audio_model_is_refused_before_any_request(
    tmp_path, requests, config, model
):
    """The chat model's service gets neither the audio nor another service's model name."""
    with pytest.raises(NotImplementedError, match="LITELLM_TRANSCRIPTION_MODEL"):
        module.Transcriber(config, output_dir=tmp_path, transcription_model=model)
    with pytest.raises(NotImplementedError, match="LITELLM_TRANSCRIPTION_MODEL"):
        module.split_and_transcribe_with_context(
            "audio.wav", config, audio=_Audio(), transcription_model=model
        )
    assert requests == []


def test_a_config_without_an_audio_model_still_runs_local_whisper(tmp_path):
    transcriber = module.Transcriber(
        CLAUDE_ON_FOUNDRY, output_dir=tmp_path, transcription_model="whisper_local"
    )

    assert transcriber._resolve_transcription_model() == "whisper_local"


def test_the_configs_model_is_used_and_an_ignored_explicit_one_is_named(tmp_path, capsys):
    transcriber = module.Transcriber(
        CONFIG, output_dir=tmp_path, transcription_model="gpt-4o-transcribe"
    )

    assert transcriber._resolve_transcription_model() == "whisper-eu"
    printed = capsys.readouterr().out
    assert "'gpt-4o-transcribe' is ignored" in printed and "whisper-eu" in printed


@pytest.mark.parametrize("model", ["gpt-transcribe", "azure/gpt-transcribe"])
def test_gpt_transcribe_gets_its_languages_with_a_service_prefix_too(tmp_path, requests, model):
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"synthetic audio")
    config = {**CONFIG, "transcription_model": model}

    module.Transcriber(config, output_dir=tmp_path, language="fi")._single_pass_transcription(
        audio, None, model
    )

    (request,) = requests
    assert request["extra_body"] == {"languages": ["fi"]} and "language" not in request


def test_chunks_keep_their_text_when_the_usage_cannot_be_read(tmp_path, monkeypatch, requests):
    """A paid transcript is not marked as failed for its usage, as on the SDK path."""
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"synthetic audio")
    reply = SimpleNamespace(text="hei", usage=SimpleNamespace(type="new"))
    monkeypatch.setattr(litellm_provider.litellm, "transcription", lambda **kwargs: reply)

    def run(usage):
        return module.split_and_transcribe_with_context(
            str(audio), CONFIG, audio=_Audio(), usage=usage, allow_partial=True
        )

    assert "hei" in run(None)
    with pytest.raises(ValueError, match="Unknown transcription usage type"):
        run(UsageCounter())


def test_a_single_pass_goes_through_litellm(tmp_path, requests):
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"synthetic audio")
    usage = UsageCounter()
    transcriber = module.Transcriber(CONFIG, output_dir=tmp_path, language="fi")

    text = transcriber._single_pass_transcription(audio, "names", "whisper-eu", usage)

    assert text == "part 1"
    (request,) = requests
    assert (request["model"], request["custom_llm_provider"]) == ("whisper-eu", "azure")
    assert (request["file"], request["prompt"], request["language"]) == (
        b"synthetic audio",
        "names",
        "fi",
    )
    assert usage.snapshot() == {"audio_seconds": 2}


def test_every_chunk_goes_through_litellm(tmp_path, requests):
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"synthetic audio")
    usage = UsageCounter()

    text = module.split_and_transcribe_with_context(
        str(audio),
        CONFIG,
        max_duration_seconds=1,
        audio=_Audio(),
        usage=usage,
    )

    # The chunker keeps each piece under the 1 s limit, so 2 s make three.
    assert len(requests) == 3
    assert all(f"part {n}" in text for n in (1, 2, 3))
    assert requests[1]["prompt"].endswith("part 1")
    assert all(request["model"] == "whisper-eu" for request in requests)
    assert usage.snapshot() == {"audio_seconds": 6}
