"""GAIK's Finnish dialect model on the Transcriber page: its own server and key, open to
every user, and the server's cloud model when the dialect server fails."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from api.routers import model_settings as catalogue
from api.routers import transcriber as route
from api.utils import model_allow_list as allow
from api.utils import model_settings as settings
from fastapi import FastAPI
from fastapi.testclient import TestClient
from gaik.software_components.endpoints import EndpointNotAllowedError
from gaik.software_components.transcriber import Transcriber as RealTranscriber

DIALECT_BASE = "http://dialects.example.org:8080/fi-dialects"
SEGMENTS = [{"start": 0.0, "end": 7.5, "speaker": "SPEAKER_00", "text": "Vaikka minäkin"}]


@pytest.fixture
def runs(monkeypatch) -> list[dict]:
    """A server with Azure, the HH server and the dialect server; keeps each run's kwargs."""
    for name in (
        "DEMO_SERVER_MODELS",
        "DEMO_OPEN_MODELS",
        "DEMO_LLM_MODEL",
        "DEMO_LLM_PROVIDER",
        "LLM_PROVIDER",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_SERVICE_ACCOUNT_JSON",
        "GOOGLE_PROJECT_ID",
        "GOOGLE_CLOUD_PROJECT",
        "AITTA_API_KEY",
        "AITTA_API_TOKEN",
        "AITTA_TOKEN",
        "GAIK_ALLOWED_ENDPOINT_HOSTS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AZURE_API_KEY", "key")
    monkeypatch.setenv("AZURE_ENDPOINT", "https://server.openai.azure.com")
    # The HH server's Whisper is on another host than the dialect server here, so the
    # dialect address is allowed only by what the route passes.
    monkeypatch.setenv("LOCAL_TRANSCRIBER_API_BASE", "http://whisper.example.org:8080")
    monkeypatch.setenv("LOCAL_TRANSCRIBER_API_KEY", "hh-key")
    monkeypatch.setenv(allow.DIALECT_BASE_ENV, DIALECT_BASE)
    monkeypatch.setenv(allow.DIALECT_KEY_ENV, "dialect-key")
    seen: list[dict] = []

    class FakeTranscriber:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def transcribe(self, file_path, custom_context=""):
            local = self.kwargs.get("transcription_model") == "whisper_local"
            seen.append(self.kwargs)
            if local and "fail" in self.kwargs["local_api_key"]:
                raise ConnectionError("connection refused")
            return SimpleNamespace(
                raw_transcript="Vaikka minäkin" if local else "cloud text",
                enhanced_transcript=None,
                job_id="job-1",
                segments=SEGMENTS if local else None,
                srt_content=None,
                vtt_content=None,
                duration_s=1.0,
                audio_duration_s=7.5,
                usage=None,
            )

    monkeypatch.setattr("gaik.software_components.transcriber.Transcriber", FakeTranscriber)
    monkeypatch.setattr(
        "gaik.software_components.transcriber.get_openai_config",
        lambda use_azure=True: {"provider": "azure", "transcription_model": "cloud-model"},
    )
    monkeypatch.setattr(route, "_audio_seconds", lambda path: 7.5)
    return seen


@pytest.fixture
def client(runs) -> TestClient:
    app = FastAPI()
    app.add_middleware(settings.ModelSettingsMiddleware)
    app.include_router(route.router, prefix="/transcribe")
    app.include_router(catalogue.router, prefix="/model-settings")
    return TestClient(app)


def _post(client: TestClient, model: str | None = allow.DIALECT_MODEL, **data):
    if model is not None:
        data["transcription_model"] = model
    return client.post(
        "/transcribe",
        files={"file": ("murre.mp3", b"ID3\x03\x00audio", "audio/mpeg")},
        data={"language": "fi", "diarization": "true", "prefer_local_first": "false", **data},
    )


def test_every_user_is_offered_the_dialect_model(client):
    body = client.get("/model-settings/server").json()

    assert body["transcriber_models"] == [allow.DIALECT_MODEL]


def test_the_dialect_model_runs_on_its_own_server_with_its_own_key(client, runs):
    response = _post(client)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transcription_model"] == allow.DIALECT_MODEL
    assert body["used_fallback"] is False
    assert [s["text"] for s in body["segments"]] == ["Vaikka minäkin"]
    (run,) = runs
    assert run["transcription_model"] == "whisper_local"
    assert run["local_api_base"] == DIALECT_BASE
    assert run["local_api_key"] == "dialect-key"
    assert run["language"] == "fi" and run["diarization"] is True
    assert run["api_config"]["allowed_endpoint_hosts"] == [DIALECT_BASE]


def test_gaik_lets_the_key_go_to_the_dialect_server_as_the_route_asks(client, runs, tmp_path):
    """The address check in gaik's Transcriber passes with the route's api_config, and
    refuses the same address without it (it is not LOCAL_TRANSCRIBER_API_BASE's host)."""
    _post(client)
    (run,) = runs
    real = {**run, "output_dir": tmp_path}

    RealTranscriber(**real)
    without = {**real, "api_config": {"provider": "azure", "transcription_model": "cloud-model"}}
    with pytest.raises(EndpointNotAllowedError):
        RealTranscriber(**without)


def test_the_cloud_model_writes_it_when_the_dialect_server_fails(client, runs, monkeypatch):
    monkeypatch.setenv(allow.DIALECT_KEY_ENV, "fail-key")

    body = _post(client).json()

    assert body["transcription_model"] == "cloud-model"
    assert body["used_fallback"] is True
    assert "connection refused" in body["fallback_reason"]
    local, cloud = runs
    assert local["local_api_base"] == DIALECT_BASE
    assert cloud.get("transcription_model") is None
    assert "allowed_endpoint_hosts" not in cloud["api_config"]


def test_the_hh_servers_whisper_is_unchanged(client, runs):
    body = _post(client, model=None, prefer_local_first="true").json()

    assert body["transcription_model"] == "whisper_local"
    (run,) = runs
    assert run["local_api_base"] == "http://whisper.example.org:8080"
    assert run["local_api_key"] == "hh-key"
    assert "allowed_endpoint_hosts" not in run["api_config"]


@pytest.mark.parametrize("own_key", [False, True])
def test_a_deployment_without_the_dialect_server_refuses_it(client, runs, monkeypatch, own_key):
    monkeypatch.delenv(allow.DIALECT_KEY_ENV)
    if own_key:
        monkeypatch.setattr(allow, "request_model_settings", lambda: object())

    response = _post(client)

    assert response.status_code == 422, response.text
    assert runs == []
    assert client.get("/model-settings/server").json()["transcriber_models"] == []
