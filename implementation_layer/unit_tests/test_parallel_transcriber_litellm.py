"""Whisper with a LiteLLM config goes through gaik's LiteLLM connector."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import openai
import pytest

pytest.importorskip("litellm")

from gaik.software_components.llm import litellm_provider  # noqa: E402
from gaik.software_components.parallel_transcriber import (  # noqa: E402
    ParallelTranscriber,
    TranscriptionConfig,
    TranscriptionModel,
)
from gaik.software_components.parallel_transcriber._retry import with_retry  # noqa: E402

CONFIG = {
    "provider": "litellm",
    "model": "gpt-4o",
    "litellm_provider": "azure",
    "api_key": "k",
    "base_url": "https://res1.openai.azure.com",
    "api_version": "2025-03-01-preview",
}

SRT = "1\n00:00:00,000 --> 00:00:01,000\nhei\n"


@pytest.fixture
def requests(monkeypatch):
    seen: list[dict] = []
    replies: list = []

    def transcription(**kwargs):
        seen.append({**kwargs, "file": kwargs["file"].read()})
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(litellm_provider.litellm, "transcription", transcription)
    return seen, replies


def _audio(tmp_path):
    path = tmp_path / "clip.mp3"
    path.write_bytes(b"synthetic audio")
    return path


def test_whisper_asks_litellm_for_srt_and_keeps_it(tmp_path, requests):
    seen, replies = requests
    replies.append(SimpleNamespace(text=SRT, usage=None))
    transcriber = ParallelTranscriber(
        {**CONFIG, "transcription_model": "whisper-eu"},
        TranscriptionConfig(max_retries=0, language="fi", prompt="names"),
    )

    assert transcriber._call_whisper_single(_audio(tmp_path)) == SRT
    (request,) = seen
    assert (request["model"], request["custom_llm_provider"]) == ("whisper-eu", "azure")
    assert (request["response_format"], request["language"], request["prompt"]) == (
        "srt",
        "fi",
        "names",
    )
    assert request["file"] == b"synthetic audio"


def test_a_gpt4o_model_is_asked_for_json(tmp_path, requests):
    seen, replies = requests
    replies.append(SimpleNamespace(text="hei maailma", usage=None))
    transcriber = ParallelTranscriber(
        {**CONFIG, "transcription_model": "gpt-4o-transcribe"},
        TranscriptionConfig(max_retries=0),
    )

    srt = transcriber._call_whisper_single(_audio(tmp_path))

    assert seen[0]["response_format"] == "json"
    assert "hei maailma" in srt


@pytest.mark.parametrize("service", ["azure", "openai"])
@pytest.mark.parametrize(("status", "sent"), [(500, 3), (503, 3), (400, 1)])
def test_a_server_error_is_sent_three_times_on_every_service(
    tmp_path, monkeypatch, service, status, sent
):
    """Counted at the HTTP call, through LiteLLM and the SDK under it: as often as on the
    OpenAI/Azure path, where the SDK sends a 5xx three times."""
    requests: list[bytes] = []

    def send(self, request, **kwargs):
        requests.append(request.read())
        return httpx.Response(status, json={"error": {"message": "m"}}, request=request)

    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setattr(httpx.Client, "send", send)
    monkeypatch.setattr("time.sleep", lambda _: None)
    config = {**CONFIG, "litellm_provider": service, "transcription_model": "whisper"}
    if service == "openai":
        config["base_url"] = None
    transcriber = ParallelTranscriber(config, TranscriptionConfig(max_retries=2))

    with pytest.raises(openai.APIStatusError):
        transcriber._call_whisper_single(_audio(tmp_path))

    assert len(requests) == sent
    assert all(b"synthetic audio" in body for body in requests)


def test_diarize_refuses_a_litellm_config():
    with pytest.raises(NotImplementedError, match="azure config"):
        ParallelTranscriber(CONFIG, TranscriptionConfig(model=TranscriptionModel.GPT4O_DIARIZE))


def test_a_litellm_config_without_a_transcription_model_is_refused():
    with pytest.raises(NotImplementedError, match="LITELLM_TRANSCRIPTION_MODEL"):
        ParallelTranscriber(CONFIG, TranscriptionConfig())


def test_an_sdk_server_error_keeps_the_sdks_own_retries(monkeypatch):
    """The OpenAI SDK retries a 5xx itself; with_retry adds no rounds on top."""
    monkeypatch.setattr("time.sleep", lambda _: None)
    calls: list[int] = []
    response = httpx.Response(500, request=httpx.Request("POST", "https://api.openai.com"))

    def call():
        calls.append(1)
        raise openai.InternalServerError("server error", response=response, body=None)

    with pytest.raises(openai.InternalServerError):
        with_retry(call, max_retries=2, base_delay=0, max_429_retries=2)
    assert len(calls) == 1
