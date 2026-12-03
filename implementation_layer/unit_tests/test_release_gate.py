"""Fail-closed release result validation and bounded real-client runner contracts."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import subprocess
import sys
import tarfile
import zipfile
from functools import partialmethod
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = _load_script("release_check")
smoke = _load_script("release_smoke")


def _passed_result(provider="azure", model="release-model"):
    return {
        "ok": True,
        "authenticated_live": True,
        "provider": provider,
        "backend": "native",
        "model": model,
        "checks": {name: {"ok": True} for name in gate.REQUIRED_CHECKS},
    }


_TRANSCRIPTION_ENV = {
    "RELEASE_AZURE_TRANSCRIPTION_MODEL": "transcribe-deployment",
    "RELEASE_OPENAI_TRANSCRIPTION_MODEL": "openai-transcribe",
}


def test_ci_required_provider_cannot_be_removed_from_configured_matrix():
    targets = gate.select_targets(
        "openai",
        {
            "RELEASE_OPENAI_MODEL": "openai-model",
            "RELEASE_AZURE_MODEL": "azure-deployment",
            **_TRANSCRIPTION_ENV,
        },
        ["azure"],
    )
    assert [target["provider"] for target in targets] == ["azure", "openai"]
    assert targets[0]["model"] == "azure-deployment"


def test_ci_keeps_native_azure_when_litellm_backend_is_selected():
    targets = gate.select_targets(
        "azure",
        {"RELEASE_AZURE_MODEL": "deployment", "RELEASE_AZURE_BACKENDS": "litellm"}
        | _TRANSCRIPTION_ENV,
        ["azure"],
    )
    assert [target["backend"] for target in targets] == ["native", "litellm"]


def test_litellm_azure_uses_explicit_deployment_endpoint_and_version():
    config = smoke.backend_config(
        {
            "provider": "azure",
            "model": "deployment",
            "api_key": "test",
            "azure_endpoint": "https://example.openai.azure.com",
            "api_version": "version",
        },
        "azure",
        "litellm",
    )
    assert config["provider"] == "litellm"
    assert config["model"] == "azure/deployment"
    assert config["base_url"] == "https://example.openai.azure.com"
    assert config["api_version"] == "version"


@pytest.mark.parametrize("providers", ["", "azure,", "unsupported"])
def test_empty_or_invalid_provider_matrix_fails(providers):
    with pytest.raises(ValueError):
        gate.select_targets(providers, {"RELEASE_AZURE_MODEL": "model"})


def test_a_credential_without_explicit_model_cannot_select_a_target():
    with pytest.raises(ValueError, match="RELEASE_AZURE_MODEL"):
        gate.select_targets("azure", {"AZURE_API_KEY": "fake-key"})


def test_success_requires_real_authentication_and_all_components():
    target = {"provider": "azure", "model": "release-model"}
    result = _passed_result()
    assert gate.validate_live_result(result, target, 0)
    result["authenticated_live"] = False
    assert not gate.validate_live_result(result, target, 0)
    result["authenticated_live"] = True
    del result["checks"]["data_extractor"]
    assert not gate.validate_live_result(result, target, 0)


def test_source_tracing_is_a_required_live_check():
    target = {"provider": "azure", "model": "release-model"}
    assert "source_tracing" in gate.REQUIRED_CHECKS
    assert "source_tracing" in smoke.REQUIRED_CHECKS
    result = _passed_result()
    assert gate.validate_live_result(result, target, 0)
    del result["checks"]["source_tracing"]
    assert not gate.validate_live_result(result, target, 0)
    result["checks"]["source_tracing"] = {"ok": False}
    assert not gate.validate_live_result(result, target, 0)


def test_failed_process_or_wrong_model_cannot_claim_success():
    target = {"provider": "azure", "model": "release-model"}
    assert not gate.validate_live_result(_passed_result(), target, 1)
    assert not gate.validate_live_result(_passed_result(model="another-model"), target, 0)


def test_selected_embedding_model_is_required_in_result():
    target = {"provider": "azure", "model": "release-model", "embedding_model": "embed-model"}
    result = _passed_result()
    assert not gate.validate_live_result(result, target, 0)
    result["checks"]["embedder"] = {"ok": True}
    result["embedding_model"] = "embed-model"
    assert gate.validate_live_result(result, target, 0)


def test_an_audio_provider_needs_an_explicit_transcription_model():
    with pytest.raises(ValueError, match="RELEASE_AZURE_TRANSCRIPTION_MODEL"):
        gate.select_targets("azure", {"RELEASE_AZURE_MODEL": "deployment"})
    with pytest.raises(ValueError, match="RELEASE_OPENAI_TRANSCRIPTION_MODEL"):
        gate.select_targets("openai", {"RELEASE_OPENAI_MODEL": "model"})
    (target,) = gate.select_targets(
        "azure", {"RELEASE_AZURE_MODEL": "deployment", "AZURE_TRANSCRIPTION_MODEL": "transcribe"}
    )
    assert target["transcription_model"] == "transcribe"


@pytest.mark.parametrize(
    ("providers", "environ", "expected"),
    [
        (
            "azure",
            {"RELEASE_AZURE_BACKENDS": "native,litellm"},
            [("azure", "native", "transcribe-deployment"), ("azure", "litellm", "")],
        ),
        # A LiteLLM-only selection must not drop the check.
        (
            "azure",
            {"RELEASE_AZURE_BACKENDS": "litellm"},
            [("azure", "litellm", "transcribe-deployment")],
        ),
        (
            "openai",
            {"RELEASE_OPENAI_MODEL": "openai-model", "RELEASE_OPENAI_BACKENDS": "litellm"},
            [("openai", "litellm", "openai-transcribe")],
        ),
    ],
)
def test_transcription_is_certified_once_per_provider(providers, environ, expected):
    targets = gate.select_targets(
        providers, {"RELEASE_AZURE_MODEL": "deployment", **environ, **_TRANSCRIPTION_ENV}
    )
    assert [
        (target["provider"], target["backend"], target["transcription_model"]) for target in targets
    ] == expected


def test_a_provider_without_an_audio_api_cannot_select_a_transcription_model():
    (target,) = gate.select_targets("google", {"RELEASE_GOOGLE_MODEL": "gemini"})
    assert target["transcription_model"] == ""
    with pytest.raises(ValueError, match="no audio API"):
        gate.select_targets(
            "google",
            {"RELEASE_GOOGLE_MODEL": "gemini", "RELEASE_GOOGLE_TRANSCRIPTION_MODEL": "model"},
        )


def test_selected_transcription_model_is_required_in_result():
    target = {"provider": "azure", "model": "release-model", "transcription_model": "transcribe"}
    result = _passed_result()
    assert not gate.validate_live_result(result, target, 0)
    result["checks"]["transcription"] = {"ok": True}
    assert not gate.validate_live_result(result, target, 0)
    result["transcription_model"] = "transcribe"
    assert gate.validate_live_result(result, target, 0)
    result["checks"]["transcription"] = {"ok": False}
    assert not gate.validate_live_result(result, target, 0)


def test_a_tts_model_is_optional_and_certified_once_per_audio_provider():
    environ = {"RELEASE_AZURE_MODEL": "deployment", **_TRANSCRIPTION_ENV}
    (target,) = gate.select_targets("azure", environ)
    assert target["tts_model"] == ""

    targets = gate.select_targets(
        "azure",
        {
            **environ,
            "RELEASE_AZURE_TTS_MODEL": " tts-hd ",
            "RELEASE_AZURE_BACKENDS": "native,litellm",
        },
    )
    assert [(t["backend"], t["tts_model"]) for t in targets] == [
        ("native", "tts-hd"),
        ("litellm", ""),
    ]
    with pytest.raises(ValueError, match="RELEASE_GOOGLE_TTS_MODEL"):
        gate.select_targets(
            "google", {"RELEASE_GOOGLE_MODEL": "gemini", "RELEASE_GOOGLE_TTS_MODEL": "model"}
        )


def test_selected_tts_model_is_required_in_result():
    target = {"provider": "azure", "model": "release-model", "tts_model": "tts-hd"}
    result = _passed_result()
    assert not gate.validate_live_result(result, target, 0)
    result["checks"]["tts"] = {"ok": True}
    assert not gate.validate_live_result(result, target, 0)
    result["tts_model"] = "tts-hd"
    assert gate.validate_live_result(result, target, 0)
    result["checks"]["tts"] = {"ok": False}
    assert not gate.validate_live_result(result, target, 0)


_SPEECH_URL = "https://speech.example.test/openai/deployments/{}/audio/speech?api-version=v"


def _fake_azure_speech(monkeypatch, deployment="tts-hd", seconds=2.0, rms=3000.0) -> list[dict]:
    """Answer the Azure speech POST with stand-in audio that decodes to ``seconds`` of
    sound at ``rms``."""
    import gaik.software_components.text_to_speech.text_to_speech as tts_module

    monkeypatch.setenv("TTS_ENDPOINT", _SPEECH_URL.format(deployment))
    payloads = []

    def post(url, *, headers, json, timeout):
        payloads.append(json)
        return SimpleNamespace(raise_for_status=lambda: None, content=b"audio")

    monkeypatch.setattr(tts_module.requests, "post", post)
    monkeypatch.setattr(smoke, "_mp3_speech", lambda audio, work_dir: (seconds, rms))
    return payloads


def _tts_check(model, tmp_path, budget=None):
    budget = budget or smoke.CallBudget(24, 2048)
    return smoke.tts_check({"use_azure": True, "api_key": "k"}, model, budget, tmp_path)


@pytest.mark.parametrize(
    ("model", "voice", "instructions"),
    [("tts-hd", "alloy", False), ("gpt-4o-mini-tts", "marin", True)],
)
def test_tts_check_speaks_without_a_voice_and_keeps_no_audio(
    monkeypatch, tmp_path, model, voice, instructions
):
    payloads = _fake_azure_speech(monkeypatch, deployment=model)
    budget = smoke.CallBudget(24, 2048)

    observation = _tts_check(model, tmp_path, budget)

    assert budget.calls == 1
    assert payloads[0]["voice"] == voice and payloads[0]["input"] == smoke.TTS_TEXT
    assert observation == {"voice": voice, "instructions_sent": instructions, "audio_seconds": 2.0}


@pytest.mark.parametrize(
    ("seconds", "rms", "error"), [(0.0, 0.0, "MP3 speech"), (2.0, 0.0, "silence")]
)
def test_tts_check_fails_without_mp3_speech(monkeypatch, tmp_path, seconds, rms, error):
    _fake_azure_speech(monkeypatch, seconds=seconds, rms=rms)
    with pytest.raises(AssertionError, match=error):
        _tts_check("tts-hd", tmp_path)


def test_tts_check_refuses_a_speech_url_of_another_deployment(monkeypatch, tmp_path):
    # Azure answers from the deployment in the URL, whatever the model is named.
    payloads = _fake_azure_speech(monkeypatch, deployment="tts-old")
    budget = smoke.CallBudget(24, 2048)
    with pytest.raises(AssertionError, match="another deployment"):
        _tts_check("tts-hd", tmp_path, budget)
    assert payloads == [] and budget.calls == 0
    # requests decodes an escaped letter before it sends the URL, so the check does too.
    escaped = "https://speech.example.test/openai/d%65ployments/tts-old/audio/speech"
    monkeypatch.setenv("TTS_ENDPOINT", escaped)
    with pytest.raises(AssertionError, match="another deployment"):
        _tts_check("tts-hd", tmp_path, budget)
    assert payloads == [] and budget.calls == 0
    assert smoke._endpoint_deployment(_SPEECH_URL.format("tts%2Dhd")) == "tts-hd"
    # A URL without a deployment segment, or the same name in other case, is accepted.
    assert smoke._endpoint_deployment("https://x.test/openai/v1/audio/speech") is None
    assert smoke._endpoint_deployment(_SPEECH_URL.format("TTS-HD")) == "TTS-HD"
    _fake_azure_speech(monkeypatch, deployment="TTS-HD")
    _tts_check("tts-hd", tmp_path)


def _ffmpeg_audio(tmp_path, *output):
    """Two seconds of a tone, encoded by ffmpeg with ``output`` options."""
    import shutil

    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg or ffprobe is not on PATH")
    path = tmp_path / "tone"
    made = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi"]
        + ["-i", "sine=frequency=440:duration=2", *output, str(path)],
        capture_output=True,
    )
    if made.returncode != 0:
        pytest.skip("this ffmpeg cannot encode the test audio")
    return path.read_bytes()


def test_mp3_speech_reads_an_mp3_file_and_nothing_else(tmp_path):
    seconds, rms = smoke._mp3_speech(_ffmpeg_audio(tmp_path, "-f", "mp3"), tmp_path)
    assert seconds == pytest.approx(2.0, abs=0.1) and rms > smoke.TTS_MIN_RMS
    # Silence decodes, but below the loudness the check asks for.
    silence = _ffmpeg_audio(tmp_path, "-af", "volume=0", "-f", "mp3")
    seconds, rms = smoke._mp3_speech(silence, tmp_path)
    assert seconds == pytest.approx(2.0, abs=0.1) and rms < smoke.TTS_MIN_RMS
    # AAC passes a frame-sync check, a WAV file can carry MP3 frames that the forced MP3
    # demuxer decodes, and an ID3 tag alone looks like an MP3.
    aac = _ffmpeg_audio(tmp_path, "-c:a", "aac", "-f", "adts")
    mp3_in_wav = _ffmpeg_audio(tmp_path, "-c:a", "libmp3lame", "-f", "wav")
    for other in (aac, mp3_in_wav, b"ID3" + bytes(2048)):
        assert smoke._mp3_speech(other, tmp_path) == (0.0, 0.0)


def test_a_run_without_a_tts_model_says_tts_is_not_configured(monkeypatch):
    import gaik.software_components.llm as llm

    def offline(messages, **kwargs):
        raise RuntimeError("offline")

    client = SimpleNamespace(provider="azure", model="m", raw=None, chat=offline)
    monkeypatch.setattr(smoke, "smoke_config", lambda *args: {"provider": "azure", "model": "m"})
    monkeypatch.setattr(llm, "create_llm_client", lambda config: client)
    args = SimpleNamespace(
        provider="azure",
        model="m",
        backend="native",
        timeout=1,
        max_calls=2,
        output_tokens=16,
        embedding_model=None,
        transcription_model=None,
        tts_model=None,
    )

    result = smoke.run_smoke(args)
    assert result["tts"] == "not configured" and result["ok"] is False
    args.tts_model = "tts-hd"
    assert "tts" not in smoke.run_smoke(args)


class _FakeAudioSegment:
    """Stands in for pydub's decoded fixture and its chunks, so no ffmpeg is needed."""

    def __init__(self, duration_ms=12_792):
        self.duration_ms = duration_ms

    def __len__(self):
        return self.duration_ms

    def __getitem__(self, item):
        return _FakeAudioSegment(min(item.stop, self.duration_ms) - item.start)

    def export(self, out_f, format="mp3", **kwargs):
        Path(out_f).write_bytes(b"chunk")


_SENTENCES = (
    "Huoltoteknikko Matti Virtanen ilmoittaa, että pumppu vuotaa kattilahuoneessa.",
    "Vuoto havaittiin maanantaina kello yhdeksän, ja kiireellisyys on korkea.",
)
_BOTH_SENTENCES = " ".join(_SENTENCES)


def _fake_audio_provider(monkeypatch, replies):
    """Route the Transcriber to a fake raw audio client that returns (or raises) the
    replies in request order: the single request, then the two chunks."""
    import gaik.software_components.transcriber.transcriber as transcriber_module

    received = []
    outcomes = iter(replies)

    def create(**kwargs):
        received.append({key: value for key, value in kwargs.items() if key != "file"})
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(text=outcome, usage=None)

    raw = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=create)))
    monkeypatch.setattr(transcriber_module, "_create_audio_client", lambda config: raw)
    # The Transcriber decodes through _decode_audio, which runs ffmpeg itself.
    monkeypatch.setattr(transcriber_module, "_decode_audio", lambda path: _FakeAudioSegment())
    monkeypatch.setattr(transcriber_module.time, "sleep", lambda seconds: None)
    return received


def _transcription_check(tmp_path, max_calls=24):
    budget = smoke.CallBudget(max_calls, 2048)
    config = {"use_azure": False, "api_key": "test-key"}
    return smoke.transcription_check(config, "gpt-4o-transcribe", budget, tmp_path), budget


def test_transcription_check_certifies_both_requests_without_keeping_transcripts(
    monkeypatch, tmp_path
):
    received = _fake_audio_provider(monkeypatch, [_BOTH_SENTENCES, *_SENTENCES])
    observation, budget = _transcription_check(tmp_path)

    assert "prompt" not in received[0]
    assert received[1]["prompt"] == smoke.TRANSCRIPTION_CONTEXT
    assert received[2]["prompt"].endswith(_SENTENCES[0])
    assert budget.calls == 3
    assert observation["single_requests"] == 1 and observation["chunk_requests"] == 2
    assert observation["anchor_hits"] == {"single": [4, 4], "chunks": [4, 4], "of": 4}
    assert "Huoltoteknikko" not in json.dumps(observation)


@pytest.mark.parametrize(
    ("replies", "message"),
    [
        # The single request skips the first sentence, as gpt-4o-transcribe did on
        # robotic speech.
        ([_SENTENCES[1], *_SENTENCES], "lost a sentence"),
        # The second chunk comes back in English.
        ([_BOTH_SENTENCES, _SENTENCES[0], "The leak was found on Monday."], "lost a sentence"),
        # The second chunk request fails; the Transcriber raises, naming its time range.
        ([_BOTH_SENTENCES, _SENTENCES[0], RuntimeError("chunk failed")], "request failed"),
    ],
)
def test_transcription_check_fails_on_a_lost_sentence_or_a_failed_chunk(
    monkeypatch, tmp_path, replies, message
):
    _fake_audio_provider(monkeypatch, replies)
    with pytest.raises(AssertionError, match=message):
        _transcription_check(tmp_path)


def test_transcription_check_fails_if_the_default_request_carries_a_prompt(monkeypatch, tmp_path):
    from gaik.software_components.transcriber import Transcriber

    # The regression of issue #100: an instruction sent as every request's prompt.
    monkeypatch.setattr(
        Transcriber,
        "__init__",
        partialmethod(Transcriber.__init__, default_prompt="Detect the language."),
    )
    _fake_audio_provider(monkeypatch, [_BOTH_SENTENCES, *_SENTENCES])
    with pytest.raises(AssertionError, match="without a prompt"):
        _transcription_check(tmp_path)


def test_transcription_check_fails_on_a_changed_fixture(monkeypatch, tmp_path):
    changed = tmp_path / "changed.mp3"
    changed.write_bytes(b"not the fixture")
    monkeypatch.setattr(smoke, "TRANSCRIPTION_FIXTURE", changed)
    received = _fake_audio_provider(monkeypatch, [])
    with pytest.raises(AssertionError, match="fixture changed"):
        _transcription_check(tmp_path)
    assert received == []


def test_transcription_requests_count_against_the_shared_budget(monkeypatch, tmp_path):
    received = _fake_audio_provider(monkeypatch, [_BOTH_SENTENCES, *_SENTENCES])
    # Two calls left: the single request and the first chunk; the budget refuses the
    # second chunk before it reaches the provider, and the check stops on the budget.
    with pytest.raises(RuntimeError, match="Live release request budget exceeded"):
        _transcription_check(tmp_path, max_calls=2)
    assert len(received) == 2


def test_wheel_version_comes_from_gaik_metadata(tmp_path):
    path = tmp_path / "gaik.whl"
    with zipfile.ZipFile(path, "w") as wheel:
        wheel.writestr("gaik-0.8.0.dist-info/METADATA", "Name: gaik\nVersion: 0.8.0\n")
    assert gate.wheel_version(path) == "0.8.0"


def _distributions(tmp_path, *, missing_sql=None, repository_data=False):
    source = tmp_path / "source"
    source.mkdir()
    files = {"__init__.py": b"", "py.typed": b"", "sql/schema.sql": b"SELECT 1;"}
    for name, content in files.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    directory = tmp_path / "dist"
    directory.mkdir()
    metadata = b"Name: gaik\nVersion: 0.8.0\n"
    with zipfile.ZipFile(directory / "gaik-0.8.0-py3-none-any.whl", "w") as wheel:
        wheel.writestr("gaik-0.8.0.dist-info/METADATA", metadata)
        for name, content in files.items():
            if missing_sql != "wheel" or not name.endswith(".sql"):
                wheel.writestr("gaik/" + name, content)
    with tarfile.open(directory / "gaik-0.8.0.tar.gz", "w:gz") as archive:
        archived = {
            "implementation_layer/src/gaik/" + name: content
            for name, content in files.items()
            if missing_sql != "sdist" or not name.endswith(".sql")
        }
        archived["PKG-INFO"] = metadata
        if repository_data:
            archived["implementation_layer/toolkit_demo_app/public/demo.mp4"] = b"video"
        for name, content in archived.items():
            member = tarfile.TarInfo("gaik-0.8.0/" + name)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return directory, source


def test_distribution_validation_preserves_sql_typing_and_source(tmp_path):
    directory, source = _distributions(tmp_path)
    report = gate.validate_distributions(directory, "0.8.0", source)
    assert len(report) == 2
    assert all(item["runtime_files"] == 3 and len(item["sha256"]) == 64 for item in report)


@pytest.mark.parametrize("artifact", ["wheel", "sdist"])
def test_distribution_validation_rejects_missing_runtime_asset(tmp_path, artifact):
    directory, source = _distributions(tmp_path, missing_sql=artifact)
    with pytest.raises(ValueError, match="runtime files differ"):
        gate.validate_distributions(directory, "0.8.0", source)


def test_distribution_validation_rejects_repository_data(tmp_path):
    directory, source = _distributions(tmp_path, repository_data=True)
    with pytest.raises(ValueError, match="allowlist"):
        gate.validate_distributions(directory, "0.8.0", source)


def test_distribution_validation_rejects_oversized_artifact(tmp_path, monkeypatch):
    directory, source = _distributions(tmp_path)
    monkeypatch.setattr(gate, "MAX_DISTRIBUTION_BYTES", 1)
    with pytest.raises(ValueError, match="packaging budget"):
        gate.validate_distributions(directory, "0.8.0", source)


def test_distribution_validation_requires_sdist_as_well_as_wheel(tmp_path):
    directory, source = _distributions(tmp_path)
    next(directory.glob("*.tar.gz")).unlink()
    with pytest.raises(ValueError, match="exactly one"):
        gate.validate_distributions(directory, "0.8.0", source)


def test_request_budget_blocks_transport_and_caps_output():
    class Client:
        provider = "azure"
        model = "release-model"
        raw = None

        def __init__(self):
            self.calls = []

        def chat(self, messages, **kwargs):
            self.calls.append(kwargs)

    actual = Client()
    bounded = smoke.BoundedClient(actual, max_calls=1, output_tokens=128)
    bounded.chat([{"role": "user", "content": "test"}])
    with pytest.raises(RuntimeError, match="budget"):
        bounded.chat([{"role": "user", "content": "test"}])
    assert actual.calls == [{"max_completion_tokens": 128}]


def test_command_deadline_terminates_a_running_process():
    with pytest.raises(subprocess.TimeoutExpired):
        gate._run_command([sys.executable, "-c", "import time; time.sleep(60)"], timeout=0.1)


def test_raw_client_budget_preserves_raw_component_branch_and_sampling_kwargs():
    from gaik.software_components.llm.base import ProviderClient

    calls = []

    def actual_parse(**kwargs):
        calls.append(kwargs)
        return "real-result"

    raw = SimpleNamespace(
        beta=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=actual_parse))),
        chat=SimpleNamespace(completions=SimpleNamespace(create=actual_parse)),
        embeddings=SimpleNamespace(create=actual_parse),
    )
    wrapped = smoke.BoundedOpenAIClient(raw, "azure", smoke.CallBudget(1, 256))
    assert not isinstance(wrapped, ProviderClient)
    assert wrapped.beta.chat.completions.parse(model="gpt-6-luna", temperature=0) == "real-result"
    assert calls == [{"model": "gpt-6-luna", "temperature": 0, "max_completion_tokens": 256}]
    with pytest.raises(RuntimeError, match="budget"):
        wrapped.chat.completions.create(model="gpt-6-luna")


def test_both_release_gates_leave_out_the_v2_image_pin_check_by_its_real_name():
    """pytest ignores a --deselect that names nothing, so a renamed test would come
    back into the gate unnoticed; test.yml and release_check.py must name it."""
    path, name = gate.V2_IMAGE_PIN_TEST.split("::")
    assert f"def {name}(" in (ROOT / path).read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    assert f"--deselect {gate.V2_IMAGE_PIN_TEST}" in workflow
    script = (ROOT / "scripts" / "release_check.py").read_text(encoding="utf-8")
    assert re.search(r'"--deselect",\s*V2_IMAGE_PIN_TEST,', script)
