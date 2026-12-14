"""OpenAI's gpt-transcribe takes ``languages``, a list, in place of ``language``."""

from __future__ import annotations

from email import message_from_bytes

import httpx
import pytest
from gaik.software_components.transcriber import transcriber as module


def _fields(request: httpx.Request) -> dict[str, list[str]]:
    """The form fields of a multipart request, without the file."""
    head = b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n"
    fields: dict[str, list[str]] = {}
    for part in message_from_bytes(head + request.read()).get_payload():
        name = part.get_param("name", header="content-disposition")
        if name != "file":
            fields.setdefault(name, []).append(part.get_payload(decode=True).decode())
    return fields


def _transcribe(tmp_path, config: dict | None = None, **kwargs) -> tuple[httpx.Request, object]:
    requests = []

    def respond(request):
        requests.append(request)
        usage = {"type": "duration", "seconds": 3.2}
        return httpx.Response(200, json={"text": "Hei maailma.", "usage": usage})

    audio = tmp_path / "talk.wav"
    audio.write_bytes(b"synthetic audio")
    with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
        result = module.Transcriber(
            {
                "provider": "openai",
                "api_key": "test-key",
                "base_url": "https://api.openai.com/v1",
                "http_client": transport,
                "max_retries": 0,
                **(config or {}),
            },
            output_dir=tmp_path / "out",
            **kwargs,
        ).transcribe(audio)
    (request,) = requests
    return request, result


def test_gpt_transcribe_gets_a_list_of_languages_and_no_language(tmp_path):
    request, result = _transcribe(
        tmp_path,
        transcription_model="gpt-transcribe",
        language="fi",
        default_prompt="Names: Kometankuja.",
    )
    fields = _fields(request)
    assert fields["model"] == ["gpt-transcribe"]
    assert fields["languages[]"] == ["fi"]
    assert "language" not in fields
    assert fields["prompt"] == ["Names: Kometankuja."]
    assert result.model_used == "gpt-transcribe"
    assert result.usage == {"audio_seconds": 4}


def test_gpt_transcribe_detects_the_language_with_auto(tmp_path):
    request, _ = _transcribe(tmp_path, transcription_model="gpt-transcribe")
    assert not {"language", "languages", "languages[]"} & set(_fields(request))


def test_the_config_can_name_gpt_transcribe(tmp_path):
    config = {"transcription_model": "gpt-transcribe"}
    request, _ = _transcribe(tmp_path, config, language="fi")
    assert _fields(request)["languages[]"] == ["fi"]


@pytest.mark.parametrize("model", ["gpt-4o-transcribe", "whisper-1"])
def test_the_other_models_keep_language(tmp_path, model):
    request, _ = _transcribe(tmp_path, transcription_model=model, language="fi")
    fields = _fields(request)
    assert fields["language"] == ["fi"]
    assert "languages[]" not in fields


def test_azure_runs_the_deployment_of_that_name(tmp_path):
    transcriber = module.Transcriber(
        {"provider": "azure", "api_key": "x", "transcription_model": "whisper"},
        output_dir=tmp_path,
        transcription_model="gpt-transcribe",
    )
    assert transcriber._resolve_transcription_model() == "gpt-transcribe"
