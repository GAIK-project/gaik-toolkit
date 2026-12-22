"""A route runs only the models it offers, and team-only models only for the team."""

from __future__ import annotations

import json

import httpx
import pytest
from api.routers import (
    llm_judge,
    report_writer,
    report_writer_v2,
    source_normalizer,
    vision_extractor,
)
from api.utils import model_allow_list as allow
from api.utils import model_settings as settings
from fastapi import FastAPI, HTTPException

TIER = settings.TIER_HEADER.decode()


@pytest.fixture
def server_env(monkeypatch):
    for name in (
        "DEMO_SERVER_MODELS",
        "DEMO_OPEN_MODELS",
        "DEMO_LLM_MODEL",
        "DEMO_LLM_PROVIDER",
        "LLM_PROVIDER",
        "DEMO_EXTRA_CHAT_MODELS",
        "DEMO_TRANSCRIPTION_MODELS",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_SERVICE_ACCOUNT_JSON",
        "GOOGLE_PROJECT_ID",
        "GOOGLE_CLOUD_PROJECT",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AZURE_API_KEY", "server-key")
    monkeypatch.setenv("AZURE_ENDPOINT", "https://server.openai.azure.com")
    monkeypatch.setenv("AZURE_DEPLOYMENT", "gpt-6-luna")
    monkeypatch.setenv("ANTHROPIC_FOUNDRY_API_KEY", "foundry-key")
    monkeypatch.setenv("ANTHROPIC_FOUNDRY_RESOURCE", "server-foundry")


def _app(*routers: tuple[object, str]) -> FastAPI:
    app = FastAPI()
    app.add_middleware(settings.ModelSettingsMiddleware)
    for router, prefix in routers:
        app.include_router(router.router, prefix=prefix)
    return app


async def _send(app, method, path, staff=False, **kwargs):
    headers = {TIER: "staff"} if staff else {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, path, headers=headers, **kwargs)


def test_a_model_the_route_does_not_offer_is_refused(server_env):
    with pytest.raises(HTTPException) as refused:
        allow.check_model("any-deployment", ["gpt-6-luna"])
    assert refused.value.status_code == 422
    allow.check_model("gpt-6-luna", ["gpt-6-luna"])
    allow.check_model(None, ["gpt-6-luna"])  # the route's own default


def test_a_team_only_model_needs_the_team_tier(server_env):
    assert allow.is_team_only("gpt-6.2-astra")
    offered = allow.chat_models()
    assert offered[0] == "gpt-6-luna" and "gpt-6.2-astra" in offered
    # The report demos run on the server's provider only.
    assert not any(m.startswith("claude-") for m in offered)
    with pytest.raises(HTTPException) as refused:
        allow.check_model("gpt-6.2-astra", offered)
    assert refused.value.status_code == 403
    token = settings._staff.set(True)
    try:
        allow.check_model("gpt-6.2-astra", offered)
    finally:
        settings._staff.reset(token)


def test_a_team_only_model_stays_so_without_its_providers_credentials(server_env, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_FOUNDRY_API_KEY")
    assert allow.is_team_only("claude-opus-5-6")
    assert allow.is_team_only("claude-sonnet-5-6")  # only GPT-6 Luna and Haiku are open
    assert not allow.is_team_only("claude-haiku-5-5")
    assert allow.is_team_only("gpt-5.6-terra")  # not in any list: for the team too
    monkeypatch.setenv("DEMO_SERVER_MODELS", "azure:gpt-6-sol,azure:gpt-6.2-astra")
    assert allow.is_team_only("claude-opus-5-6")  # not listed: not open
    assert not allow.is_team_only("gpt-6.2-astra")  # listed without :staff
    assert not allow.is_team_only("gpt-6-luna")  # the server's own model


def test_speech_models_are_not_limited(server_env):
    for name in allow.transcription_models():
        assert not allow.is_team_only(name)


def test_the_dialect_model_is_offered_to_everyone_where_its_server_is_set(server_env, monkeypatch):
    monkeypatch.delenv(allow.DIALECT_BASE_ENV, raising=False)
    monkeypatch.delenv(allow.DIALECT_KEY_ENV, raising=False)
    assert allow.DIALECT_MODEL not in allow.transcriber_page_models()
    # An address without a key, or a key without an address, is not a server.
    monkeypatch.setenv(allow.DIALECT_BASE_ENV, "http://whisper.example:8080/fi-dialects/")
    assert allow.dialect_server() is None
    assert allow.DIALECT_MODEL not in allow.transcriber_page_models()
    monkeypatch.setenv(allow.DIALECT_KEY_ENV, "dialect-key")

    assert allow.dialect_server() == ("http://whisper.example:8080/fi-dialects", "dialect-key")
    assert allow.transcriber_page_models() == [allow.DIALECT_MODEL]
    assert not allow.is_team_only(allow.DIALECT_MODEL)
    assert allow.offered_to(allow.transcriber_page_models()) == [allow.DIALECT_MODEL]
    allow.check_model(allow.DIALECT_MODEL, allow.transcriber_page_models())
    # It is not a name the report demos pass to gaik's Transcriber.
    assert allow.DIALECT_MODEL not in allow.transcription_models()


def test_the_open_models_can_be_set_on_the_deployment(server_env, monkeypatch):
    monkeypatch.setenv("DEMO_OPEN_MODELS", "gpt-6-luna, gpt-6-sol")
    assert not allow.is_team_only("gpt-6-sol")
    assert allow.is_team_only("claude-haiku-5-5")


def test_a_team_model_as_server_default_gives_way_outside_the_team(server_env, monkeypatch):
    """With DEMO_LLM_MODEL on a team model, a run without a choice is on GPT-6 Luna
    outside the team and on the deployment's model for the team."""
    from api.utils.config import get_api_config

    monkeypatch.setenv("DEMO_LLM_MODEL", "gpt-6-sol")
    assert get_api_config()["model"] == "gpt-6-luna"
    assert allow.chat_models()[0] == "gpt-6-luna"
    assert allow.is_team_only("gpt-6-sol")
    token = settings._staff.set(True)
    try:
        assert get_api_config()["model"] == "gpt-6-sol"
        assert allow.chat_models()[0] == "gpt-6-sol"
    finally:
        settings._staff.reset(token)


def test_a_team_default_stays_where_the_provider_has_no_open_model(server_env, monkeypatch):
    from api.utils.config import get_api_config

    monkeypatch.setenv("DEMO_LLM_MODEL", "gpt-6-sol")
    monkeypatch.setenv("DEMO_OPEN_MODELS", "claude-haiku-5-5")
    # Nothing open runs on Azure, so the deployment's own model runs for everyone.
    assert get_api_config()["model"] == "gpt-6-sol"
    assert not allow.is_team_only("gpt-6-sol")


def test_the_report_demos_keep_their_defaults(server_env):
    assert "gpt-6-luna" in allow.chat_models()  # Report Writer writer default
    assert {"gpt-4o-transcribe", "whisper-1"} <= set(allow.transcription_models())


@pytest.mark.asyncio
async def test_a_judge_refuses_a_model_the_demo_does_not_offer(server_env, monkeypatch):
    def must_not_run(*args, **kwargs):
        raise AssertionError("no judge may be built for a refused model")

    monkeypatch.setattr(llm_judge, "_resolve_provider", must_not_run)
    app = _app((llm_judge, "/llm-judge"))
    body = {"extracted_text": "a", "expected_text": "b", "model": "any-deployment"}
    response = await _send(app, "POST", "/llm-judge/text-pair", json=body)
    assert response.status_code == 422
    panel = {
        "extracted_text": "a",
        "expected_text": "b",
        "judges": [
            {"provider": "openai", "model": "any-deployment"},
            {"provider": "openai", "model": "gpt-6-luna"},
        ],
    }
    response = await _send(app, "POST", "/llm-judge/panel/text-pair", json=panel)
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_the_vision_catalogue_lists_team_only_models_for_the_team(server_env):
    app = _app((vision_extractor, "/extract-vision"))
    everyone = (await _send(app, "GET", "/extract-vision/models")).json()["models"]
    team = (await _send(app, "GET", "/extract-vision/models", staff=True)).json()["models"]
    # Outside the team: GPT-6 Luna and Claude Haiku only.
    assert everyone["openai"] == ["gpt-6-luna"]
    assert everyone["claude"] == ["claude-haiku-5-5"]
    assert "claude-sonnet-5-6" in team["claude"]
    assert {"gpt-6-sol", "gpt-6.2-sol"} <= set(team["openai"])


@pytest.mark.asyncio
async def test_a_report_run_refuses_a_writer_model_the_demo_does_not_offer(server_env):
    app = _app((report_writer, "/report-writer"))
    config = {"writer_options": {"model": "any-deployment"}}
    response = await _send(
        app,
        "POST",
        "/report-writer/run",
        data={"config": json.dumps(config)},
        files={"files": ("notes.txt", b"text")},
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "writer model" in detail and "gpt-6-luna" in detail
    assert "gpt-6.2-astra" not in detail  # team-only names are listed for the team only


def _transcribing(model):
    return {"transcriber_options": {"ctor": {"transcription_model": model}}}


@pytest.fixture
def listed_speech_models(server_env, monkeypatch):
    """A deployment that lists names gaik's Transcriber refuses, and transcribes on an
    Azure deployment of another name."""
    monkeypatch.setenv(
        "DEMO_TRANSCRIPTION_MODELS", "gpt-4o-transcribe,gpt-4o-mini-transcribe,whisper-1,whisper"
    )
    monkeypatch.setenv("AZURE_TRANSCRIPTION_MODEL", "my-whisper-deployment")


def _report_writer_run(model):
    return {
        "data": {"config": json.dumps(_transcribing(model))},
        "files": {"files": ("notes.txt", b"text")},
    }


def _report_writer_v2_run(model):
    spec = {
        "title": "Demo report",
        "sections": [{"id": "summary", "title": "Summary"}],
        "sources": {"primary": ["notes.txt"]},
        "models": {"transcription": model},
    }
    return {
        "data": {"stage": "normalize", "spec": json.dumps(spec)},
        "files": [("artifacts", ("artifacts.json", b"{}")), ("files", ("notes.txt", b"text"))],
    }


def _source_normalizer_run(model):
    manifest = {
        "sources": [{"name": "notes.txt", "source_class": "primary"}],
        "options": {"transcription_model": model},
    }
    return {
        "data": {"manifest": json.dumps(manifest)},
        "files": {"files": ("notes.txt", b"text")},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("router", "prefix", "run"),
    [
        (report_writer, "/report-writer", _report_writer_run),
        (report_writer_v2, "/report-writer-v2", _report_writer_v2_run),
        (source_normalizer, "/source-normalizer", _source_normalizer_run),
    ],
    ids=["report-writer", "report-writer-v2", "source-normalizer"],
)
@pytest.mark.parametrize("own_key", [False, True], ids=["server-key", "own-key"])
async def test_a_report_run_refuses_a_transcription_model_its_transcriber_does_not_take(
    listed_speech_models, monkeypatch, router, prefix, run, own_key
):
    """Every report run passes its transcription model to gaik's Transcriber, which
    refuses these names only when it transcribes: the route refuses them before any
    upload is read, on the user's own key too."""
    # The form parser makes starlette's UploadFile, which FastAPI's only subclasses.
    from starlette.datastructures import UploadFile

    async def must_not_read(*args, **kwargs):
        raise AssertionError("no upload may be read for a refused model")

    monkeypatch.setattr(UploadFile, "read", must_not_read)
    if own_key:
        monkeypatch.setattr(allow, "request_model_settings", lambda: object())
    app = _app((router, prefix))
    for model in ("gpt-4o-mini-transcribe", "my-whisper-deployment"):
        response = await _send(app, "POST", f"{prefix}/run", **run(model))
        assert response.status_code == 422, response.text
        choices = response.json()["detail"].split("use one of:")[1]
        assert "gpt-4o-transcribe" in choices and model not in choices


def test_the_transcriber_check_holds_on_the_users_own_key(listed_speech_models, monkeypatch):
    # check_model does not limit a request on the user's own key; the Transcriber does.
    monkeypatch.setattr(allow, "request_model_settings", lambda: object())
    for refused in ("my-whisper-deployment", "whisper_local", "whisper", ""):
        with pytest.raises(HTTPException) as refusal:
            allow.check_transcription_model(refused)
        assert refusal.value.status_code == 422
    allow.check_transcription_model("whisper-1")
    allow.check_transcription_model(None)  # the server's model
    report_writer._check_run_models({"transcriber_options": {"ctor": {}}})


def test_only_report_writer_v2s_normalize_stage_checks_the_transcription_model(
    listed_speech_models,
):
    """The later stages do not transcribe: a workspace normalized without audio under a
    name now refused still curates, writes and rebuilds."""
    from types import SimpleNamespace

    models = SimpleNamespace(transcription="gpt-4o-mini-transcribe")
    for stage in ("curate", "synthesize", "rebuild"):
        report_writer_v2._check_spec_models(models, stage)
    with pytest.raises(HTTPException) as refused:
        report_writer_v2._check_spec_models(models, "normalize")
    assert refused.value.status_code == 422


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("transcriber_options", {"ctor": {"transcription_model": ["whisper-1"]}}),
        ("transcriber_options", {"ctor": {"transcription_model": 1}}),
        ("writer_options", {"model": {"name": "gpt-6-luna"}}),
        ("review_options", {"model": 5}),
    ],
)
def test_a_model_that_is_not_a_name_is_refused(server_env, key, value):
    # It skipped the checks as "no model named" but was still passed on.
    with pytest.raises(HTTPException) as refused:
        report_writer._check_run_models({key: value})
    assert refused.value.status_code == 422
    assert "must be a model name" in refused.value.detail


def test_the_names_a_report_run_takes_are_ones_gaiks_transcriber_runs(
    listed_speech_models, tmp_path
):
    from gaik.software_components.transcriber import Transcriber

    def resolves(name):
        transcriber = Transcriber(
            {"provider": "openai"}, output_dir=tmp_path, transcription_model=name
        )
        return transcriber._resolve_transcription_model()

    assert allow.transcription_models() == ["gpt-4o-transcribe", "whisper-1"]
    for name in allow.transcription_models():
        resolves(name)
    # whisper is left out as whisper-1's alias; the others gaik refuses.
    for name in ("gpt-4o-mini-transcribe", "my-whisper-deployment"):
        with pytest.raises(ValueError, match="Invalid transcription_model"):
            resolves(name)


@pytest.mark.asyncio
async def test_the_model_list_names_what_the_report_fields_accept(
    listed_speech_models, monkeypatch
):
    """The report demos' model fields offer the names their routes check, so a name
    picked there is never refused as unknown; team-only names only for the team."""
    from api.routers import model_settings

    monkeypatch.setenv("DEMO_EXTRA_CHAT_MODELS", "extra-deployment")
    app = _app((model_settings, "/model-settings"))
    everyone = (await _send(app, "GET", "/model-settings/server")).json()["report_models"]
    team = (await _send(app, "GET", "/model-settings/server", staff=True)).json()["report_models"]

    assert team == {"chat": allow.chat_models(), "transcription": allow.transcription_models()}
    assert everyone["chat"][0] == "gpt-6-luna"
    # A further deployment is for the team, like any model outside the open list.
    assert "extra-deployment" in team["chat"] and "extra-deployment" not in everyone["chat"]
    assert "gpt-6.2-astra" in team["chat"] and "gpt-6.2-astra" not in everyone["chat"]
    assert set(everyone["chat"]) == {m for m in team["chat"] if not allow.is_team_only(m)}
    # Every report demo offers only the names its Transcriber runs.
    assert everyone["transcription"] == ["gpt-4o-transcribe", "whisper-1"]
    for name in everyone["transcription"]:
        allow.check_transcription_model(name)
    for name in everyone["chat"]:
        allow.check_model(name, allow.chat_models())  # accepted outside the team too


def test_a_claude_judge_runs_through_foundry(server_env, monkeypatch):
    """The panel's Claude judge: Foundry when the deployment has no Anthropic key, and
    only the open Claude model outside the team. Through LiteLLM too, as in the API
    image, where the config's menu provider names Foundry."""
    import gaik.software_components.validators as validators

    built = []

    class FakeJudge:
        def __init__(self, *args, config=None, model=None, **kwargs):
            provider = settings.menu_provider(config) if config else kwargs.get("model_provider")
            built.append((provider, model))

    monkeypatch.setattr(validators, "LLMJudge", FakeJudge)
    llm_judge._make_judge("anthropic", "claude-haiku-5-5")
    assert built == [("anthropic_foundry", "claude-haiku-5-5")]
    with pytest.raises(HTTPException) as refused:
        llm_judge._make_judge("anthropic", "claude-sonnet-5-6")
    assert refused.value.status_code == 403


def test_csc_aitta_models_are_open(server_env, monkeypatch):
    # CSC hosts them at no cost: open whatever DEMO_OPEN_MODELS says.
    assert not allow.is_team_only("google/gemma-4-31b-it")
    assert not allow.is_team_only("openai/gpt-oss-120b")
    monkeypatch.setenv("DEMO_OPEN_MODELS", "gpt-6-luna")
    assert not allow.is_team_only("google/gemma-4-31b-it")


def test_a_judge_with_no_model_runs_an_open_one_outside_the_team(server_env, monkeypatch):
    """gaik's Foundry default is Claude Sonnet: a judge with no model named must not
    run it outside the team."""
    import gaik.software_components.validators as validators

    built = []

    class FakeJudge:
        def __init__(self, *args, config=None, model=None, **kwargs):
            built.append(model)

    monkeypatch.setattr(validators, "LLMJudge", FakeJudge)
    llm_judge._make_judge("anthropic", None)
    assert built == ["claude-haiku-5-5"]
    monkeypatch.setenv("GOOGLE_API_KEY", "g")
    with pytest.raises(HTTPException) as refused:
        llm_judge._make_judge("google", None)  # no open Gemini model
    assert refused.value.status_code == 403


def test_a_judge_with_no_model_runs_the_server_model(server_env, monkeypatch):
    """The model menu says the server default runs the judge: GPT-6 Sol for the team,
    the open GPT-6 Luna outside it, not gaik's AZURE_DEPLOYMENT."""
    import gaik.software_components.validators as validators

    built = []

    class FakeJudge:
        def __init__(self, *args, config=None, model=None, **kwargs):
            built.append(model)

    monkeypatch.setattr(validators, "LLMJudge", FakeJudge)
    monkeypatch.setenv("DEMO_LLM_MODEL", "gpt-6-sol")
    # The pages ask for "openai", which runs on the deployment's Azure.
    for provider in ("openai", "azure"):
        llm_judge._make_judge(provider, None)
        token = settings._staff.set(True)
        try:
            llm_judge._make_judge(provider, None)
        finally:
            settings._staff.reset(token)
    assert built == ["gpt-6-luna", "gpt-6-sol"] * 2


def test_rag_collections_are_built_on_an_open_model_for_the_team_too(server_env, monkeypatch):
    """The example collections are shared, so the team's default (GPT-6 Sol) must not
    build one that everyone then queries."""
    from api.utils.config import get_rag_api_config

    monkeypatch.setenv("DEMO_LLM_MODEL", "gpt-6-sol")
    token = settings._staff.set(True)
    try:
        assert get_rag_api_config()["model"] == "gpt-6-luna"
    finally:
        settings._staff.reset(token)


def test_claude_is_not_offered_without_claude_credentials(server_env, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_FOUNDRY_API_KEY")
    assert vision_extractor._offered_models("claude") == ()


@pytest.mark.asyncio
async def test_a_panel_takes_at_most_five_judges(server_env, monkeypatch):
    def must_not_run(*args, **kwargs):
        raise AssertionError("no judge may be built for a panel that is too large")

    monkeypatch.setattr(llm_judge, "_make_judge", must_not_run)
    app = _app((llm_judge, "/llm-judge"))
    panel = {
        "extracted_text": "a",
        "expected_text": "b",
        "judges": [{"provider": "openai", "model": "gpt-6-luna"}] * 6,
    }
    response = await _send(app, "POST", "/llm-judge/panel/text-pair", json=panel)
    assert response.status_code == 400
    assert "at most 5" in response.json()["detail"]
