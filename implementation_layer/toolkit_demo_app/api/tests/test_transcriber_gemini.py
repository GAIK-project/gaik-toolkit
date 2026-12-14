"""Gemini on the Transcriber page: offered where it can run, and only to the GAIK team."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from api.routers import model_settings as catalogue
from api.routers import transcriber as route
from api.utils import model_allow_list as allow
from api.utils import model_settings as settings
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from gaik.software_components.transcriber import transcriber as component

GEMINI = "gemini-4-hydrogen"
# What gaik 0.14.0, the release before Gemini, runs.
BEFORE_GEMINI = {"whisper", "whisper-1", "gpt-4o-transcribe", "whisper_local"}


@pytest.fixture
def runs(monkeypatch) -> list[dict]:
    """A server with Azure, Google and the HH server; keeps what the Transcriber gets."""
    for name in (
        "DEMO_SERVER_MODELS",
        "DEMO_OPEN_MODELS",
        "DEMO_LLM_MODEL",
        "DEMO_LLM_PROVIDER",
        "DEMO_TRANSCRIPTION_MODELS",
        "LLM_PROVIDER",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_LOCATION",
        "GOOGLE_CLOUD_LOCATION_FALLBACK",
        "AITTA_API_KEY",
        "AITTA_API_TOKEN",
        "AITTA_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AZURE_API_KEY", "key")
    monkeypatch.setenv("AZURE_ENDPOINT", "https://server.openai.azure.com")
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", "{}")
    monkeypatch.setenv("GOOGLE_PROJECT_ID", "project")
    monkeypatch.setenv("LOCAL_TRANSCRIBER_API_BASE", "http://local")
    monkeypatch.setenv("LOCAL_TRANSCRIBER_API_KEY", "key")
    # Set here as well, so that the tests hold on a gaik that does not run it yet.
    monkeypatch.setattr(
        component, "ALLOWED_TRANSCRIPTION_MODELS", {*BEFORE_GEMINI, "gpt-transcribe", GEMINI}
    )
    seen: list[dict] = []

    class FakeTranscriber:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def transcribe(self, file_path, custom_context=""):
            seen.append({**self.kwargs, "custom_context": custom_context})
            return SimpleNamespace(
                raw_transcript="Hei maailma",
                enhanced_transcript=None,
                job_id="job-1",
                segments=None,
                srt_content=None,
                vtt_content=None,
                duration_s=1.2,
                audio_duration_s=3.0,
                usage={"total_tokens": 20},
            )

    monkeypatch.setattr("gaik.software_components.transcriber.Transcriber", FakeTranscriber)
    monkeypatch.setattr(route, "_audio_seconds", lambda path: 3.0)
    return seen


@pytest.fixture
def client(runs) -> TestClient:
    app = FastAPI()
    app.add_middleware(settings.ModelSettingsMiddleware)
    app.include_router(route.router, prefix="/transcribe")
    app.include_router(catalogue.router, prefix="/model-settings")
    return TestClient(app)


def _headers(staff: bool) -> dict[str, str]:
    return {settings.TIER_HEADER.decode(): "staff"} if staff else {}


def _post(client: TestClient, model: str | None = GEMINI, *, staff: bool = True, **data):
    if model is not None:
        data["transcription_model"] = model
    return client.post(
        "/transcribe",
        files={"file": ("talk.mp3", b"ID3\x03\x00audio", "audio/mpeg")},
        data=data,
        headers=_headers(staff),
    )


def _listed(client: TestClient, *, staff: bool) -> list[str]:
    body = client.get("/model-settings/server", headers=_headers(staff)).json()
    return body["transcriber_models"]


def test_the_team_transcribes_with_gemini_in_the_eu(client, runs):
    response = _post(client, language="fi", custom_context="Write the words exactly as spoken.")

    assert response.status_code == 200, response.text
    assert response.json()["transcription_model"] == GEMINI
    (run,) = runs  # the HH server is not tried first
    config = run["api_config"]
    assert (config["provider"], config["location"]) == ("vertex", "eu")
    assert not config.get("location_fallback")
    assert config["transcription_model"] == config["model"] == GEMINI
    assert run["language"] == "fi"
    assert run["custom_context"] == "Write the words exactly as spoken."


def test_outside_the_team_gemini_is_refused_and_not_listed(client, runs):
    response = _post(client, staff=False)

    assert response.status_code == 403
    assert "GAIK project team" in response.json()["detail"]
    assert runs == []
    assert _listed(client, staff=False) == []
    assert _listed(client, staff=True) == [GEMINI]


def test_the_deployment_can_open_it_and_the_length_limit_then_holds(client, runs, monkeypatch):
    monkeypatch.setenv("DEMO_OPEN_MODELS", f"gpt-6-luna,{GEMINI}")
    assert _listed(client, staff=False) == [GEMINI]
    assert _post(client, staff=False).status_code == 200

    monkeypatch.setattr(route, "_audio_seconds", lambda path: 31 * 60)
    assert _post(client, staff=False).status_code == 413
    assert len(runs) == 1


def test_an_older_gaik_does_not_offer_it(client, runs, monkeypatch):
    monkeypatch.setattr(component, "ALLOWED_TRANSCRIPTION_MODELS", BEFORE_GEMINI)

    assert _listed(client, staff=True) == []
    response = _post(client)
    assert response.status_code == 422
    assert "not available on this demo" in response.json()["detail"]
    assert "use one of" not in response.json()["detail"]
    assert runs == []
    # What the page did before goes on as it was.
    assert _post(client, model=None, prefer_local_first="false").status_code == 200


def test_a_server_without_google_credentials_does_not_offer_it(client, runs, monkeypatch):
    monkeypatch.delenv("GOOGLE_SERVICE_ACCOUNT_JSON")

    assert _listed(client, staff=True) == []
    assert _post(client).status_code == 422
    assert runs == []


@pytest.mark.parametrize("model", ["gpt-transcribe", "whisper-1", "gemini-4-carbon"])
def test_the_page_names_no_other_model(client, runs, model):
    assert _post(client, model=model).status_code == 422
    assert runs == []


def test_gemini_does_not_need_azure(client, runs, monkeypatch):
    monkeypatch.delenv("AZURE_API_KEY")
    assert _post(client).status_code == 200


def test_the_report_demos_do_not_offer_the_new_names(runs, monkeypatch):
    """They pass the Transcriber an Azure or OpenAI config, which does not run Gemini, and
    the server's Azure has no gpt-transcribe."""
    assert allow.transcription_models() == ["gpt-4o-transcribe", "whisper-1"]
    monkeypatch.setattr(allow, "request_model_settings", lambda: object())  # an own key
    with pytest.raises(HTTPException) as refused:
        allow.check_transcription_model(GEMINI)
    assert refused.value.status_code == 422


def test_a_deployment_that_has_gpt_transcribe_can_list_it(runs, monkeypatch):
    monkeypatch.setenv("DEMO_TRANSCRIPTION_MODELS", f"gpt-transcribe,{GEMINI}")
    assert allow.transcription_models() == ["gpt-transcribe", "gpt-4o-transcribe"]
