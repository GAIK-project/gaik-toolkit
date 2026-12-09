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


def test_without_a_configured_model_an_explicit_one_is_sent_as_it_is(tmp_path):
    config = {**CONFIG, "transcription_model": ""}

    explicit = module.Transcriber(config, output_dir=tmp_path, transcription_model="whisper")
    assert explicit._resolve_transcription_model() == "whisper"
    with pytest.raises(ValueError, match="LITELLM_TRANSCRIPTION_MODEL"):
        module.Transcriber(config, output_dir=tmp_path)._resolve_transcription_model()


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
        transcription_model="whisper-eu",
        usage=usage,
    )

    # The chunker keeps each piece under the 1 s limit, so 2 s make three.
    assert len(requests) == 3
    assert all(f"part {n}" in text for n in (1, 2, 3))
    assert requests[1]["prompt"].endswith("part 1")
    assert all(request["model"] == "whisper-eu" for request in requests)
    assert usage.snapshot() == {"audio_seconds": 6}
