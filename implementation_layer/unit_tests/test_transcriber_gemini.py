"""The Transcriber on Gemini: an instruction and the recording in one generate_content call."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("google.genai")

from gaik.software_components.llm import google_provider  # noqa: E402
from gaik.software_components.llm.blocked import ContentBlockedError  # noqa: E402
from gaik.software_components.transcriber import gemini  # noqa: E402
from gaik.software_components.transcriber import transcriber as module  # noqa: E402
from google.genai import types as genai_types  # noqa: E402

MODEL = "gemini-4-hydrogen"
CONFIG = {"provider": "vertex", "project_id": "project", "model": "gemini-other"}


def _answer(text: str = "Hei maailma.", reason: str | None = "STOP"):
    """A real SDK response, as ``generate_content`` returns it."""
    return genai_types.GenerateContentResponse(
        candidates=[
            genai_types.Candidate(
                content=genai_types.Content(
                    role="model", parts=[genai_types.Part(text=text)] if text else []
                ),
                finish_reason=reason,
            )
        ]
        if reason
        else [],
        usage_metadata=genai_types.GenerateContentResponseUsageMetadata(
            prompt_token_count=250, candidates_token_count=12, thoughts_token_count=30
        ),
    )


class _Gemini:
    """Stands in for ``genai.Client``: keeps the requests, answers from ``answers``."""

    def __init__(self) -> None:
        self.answers: list = []
        self.requests: list[dict] = []
        self.clients: list[dict] = []
        self.closed = 0

    def client(self, **kwargs):
        self.clients.append(kwargs)
        return SimpleNamespace(
            models=SimpleNamespace(generate_content=self._generate), close=self._close
        )

    def _close(self) -> None:
        self.closed += 1

    def _generate(self, **kwargs):
        self.requests.append(kwargs)
        answer = self.answers.pop(0) if self.answers else _answer()
        if isinstance(answer, Exception):
            raise answer
        return answer

    def parts(self, index: int = 0):
        (content,) = self.requests[index]["contents"]
        assert content.role == "user"
        return content.parts

    def instructions(self) -> list[str]:
        return [self.parts(index)[0].text for index in range(len(self.requests))]


class _Audio:
    """A pydub segment stand-in that writes its export settings as its bytes."""

    def __init__(self, duration_ms: int) -> None:
        self.duration_ms = duration_ms
        self.settings: dict = {}

    def __len__(self) -> int:
        return self.duration_ms

    def __getitem__(self, item: slice) -> _Audio:
        return _Audio(item.stop - item.start)

    def set_channels(self, channels: int) -> _Audio:
        self.settings["channels"] = channels
        return self

    def set_frame_rate(self, rate: int) -> _Audio:
        self.settings["rate"] = rate
        return self

    def export(self, target, format, **kwargs):  # noqa: A002 - PyDub's signature
        data = f"{format} {self.settings | kwargs}".encode()
        if isinstance(target, str):
            Path(target).write_bytes(data)
        else:
            target.write(data)


@pytest.fixture
def api(monkeypatch) -> _Gemini:
    fake = _Gemini()
    monkeypatch.setattr(google_provider.genai, "Client", fake.client)
    monkeypatch.setattr(module, "_decode_audio", lambda path: _Audio(10_000))
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)
    return fake


def _recording(tmp_path: Path, name: str = "talk.wav") -> Path:
    path = tmp_path / name
    path.write_bytes(b"the recording")
    return path


def _transcriber(tmp_path: Path, **kwargs) -> module.Transcriber:
    return module.Transcriber(
        kwargs.pop("api_config", CONFIG),
        output_dir=tmp_path / "out",
        **{"transcription_model": MODEL, **kwargs},
    )


# -- which model runs --------------------------------------------------------------------


def test_gemini_gets_the_instruction_and_the_recording(api, tmp_path):
    result = _transcriber(tmp_path, language="fi").transcribe(_recording(tmp_path))

    (request,) = api.requests
    assert request["model"] == MODEL  # not the chat model the config names
    assert request["config"].thinking_config.thinking_level == genai_types.ThinkingLevel.LOW
    instruction, audio = api.parts()
    assert instruction.text == gemini.transcription_instruction(language="fi")
    assert (audio.inline_data.data, audio.inline_data.mime_type) == (b"the recording", "audio/wav")
    assert result.raw_transcript == "Hei maailma."
    assert result.model_used == MODEL
    # Thinking is billed as output, so it counts as output here too.
    assert result.usage == {"prompt_tokens": 250, "completion_tokens": 42, "total_tokens": 292}
    assert api.closed == 1


def test_the_config_can_name_the_gemini_model(api, tmp_path):
    config = {**CONFIG, "transcription_model": MODEL}
    _transcriber(tmp_path, api_config=config, transcription_model=None).transcribe(
        _recording(tmp_path)
    )
    assert api.requests[0]["model"] == MODEL


def test_the_gemini_api_works_like_vertex(api, tmp_path):
    config = {"provider": "google", "api_key": "test", "model": "gemini-other"}
    _transcriber(tmp_path, api_config=config).transcribe(_recording(tmp_path))
    assert api.clients[0]["api_key"] == "test"
    assert api.requests[0]["model"] == MODEL


def test_busy_and_failing_answers_get_the_connectors_retries(api, tmp_path):
    _transcriber(tmp_path).transcribe(_recording(tmp_path))
    # The SDK sends a 429 or 5xx again, as often as for every other Gemini call of gaik.
    assert api.clients[0]["http_options"].retry_options.attempts == 3


@pytest.mark.parametrize("provider", ["openai", "azure"])
def test_gemini_needs_a_google_config(provider):
    with pytest.raises(ValueError, match="needs a Google config"):
        module.Transcriber({"provider": provider, "api_key": "x"}, transcription_model=MODEL)
    with pytest.raises(ValueError, match="needs a Google config"):
        module.split_and_transcribe_with_context(
            "unused.wav", {"provider": provider, "api_key": "x"}, transcription_model=MODEL
        )


@pytest.mark.parametrize("model", [None, "whisper-1", "gpt-4o-transcribe", "whisper_local"])
def test_a_google_config_runs_only_a_named_gemini_model(model):
    with pytest.raises(NotImplementedError, match=MODEL):
        module.Transcriber(CONFIG, transcription_model=model)
    with pytest.raises(NotImplementedError, match=MODEL):
        module.split_and_transcribe_with_context("unused.wav", CONFIG, transcription_model=model)


# -- what Gemini is asked ----------------------------------------------------------------


def test_the_callers_prompt_is_an_instruction_after_the_built_in_one(api, tmp_path):
    transcriber = _transcriber(
        tmp_path, language="fi", default_prompt="Write the words exactly as spoken."
    )
    transcriber.transcribe(_recording(tmp_path), custom_context="Names: Kometankuja.")

    (instruction,) = api.instructions()
    built_in = gemini.transcription_instruction(language="fi")
    assert instruction.startswith(built_in)
    added = instruction.removeprefix(built_in)
    assert "Where they differ from the above, follow them" in added
    assert added.endswith("\nWrite the words exactly as spoken.\nNames: Kometankuja.")


@pytest.mark.parametrize("prompt", [None, "", "  \n"])
def test_no_prompt_adds_nothing(prompt):
    assert gemini.transcription_instruction(prompt, "fi") == gemini.transcription_instruction(
        language="fi"
    )


@pytest.mark.parametrize("language", ["fi", "sv", "auto", None])
def test_every_instruction_asks_for_the_transcript_only(language):
    instruction = gemini.transcription_instruction(language=language)
    assert "If nobody speaks in the recording, output nothing." in instruction
    assert "Do not translate, summarise, leave out or add words." in instruction
    assert "Output only the transcript as plain text" in instruction


def test_the_language_decides_what_is_asked():
    finnish = gemini.transcription_instruction(language="fi")
    detected = gemini.transcription_instruction(language="auto")
    swedish = gemini.transcription_instruction(language="sv")
    assert "Finnish speech in Finnish" in finnish and "standard Finnish form" in finnish
    # Detection keeps the Finnish rule, for the case that the speech is Finnish.
    assert "in the language it is spoken in" in detected and "If that is Finnish" in detected
    assert "standard Finnish form" in detected
    assert "'sv'" in swedish and "Finnish" not in swedish


def test_a_language_that_is_not_a_code_fails_before_any_request(api, tmp_path):
    with pytest.raises(ValueError, match="ISO-639-1"):
        _transcriber(tmp_path, language="finnish").transcribe(_recording(tmp_path))
    assert api.requests == []


# -- how an answer ends ------------------------------------------------------------------


def test_silence_is_an_empty_transcript(api, tmp_path):
    api.answers = [_answer(text="")]
    result = _transcriber(tmp_path).transcribe(_recording(tmp_path))
    assert result.raw_transcript == ""
    assert len(api.requests) == 1


@pytest.mark.parametrize("reason", ["MAX_TOKENS", "OTHER", None])
def test_an_unfinished_answer_is_an_error_not_a_short_transcript(api, tmp_path, reason):
    api.answers = [_answer("Hei maa", reason)]
    with pytest.raises(gemini.IncompleteTranscriptError) as caught:
        _transcriber(tmp_path).transcribe(_recording(tmp_path))
    assert f"finish_reason {reason}" in str(caught.value)
    assert ("max_duration_seconds" in str(caught.value)) is (reason == "MAX_TOKENS")
    assert api.closed == 1


def test_a_blocked_answer_is_named_as_one(api, tmp_path):
    api.answers = [_answer("", "SAFETY")]
    with pytest.raises(ContentBlockedError):
        _transcriber(tmp_path).transcribe(_recording(tmp_path))


# -- what is sent ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "mime_type"),
    [("a.wav", "audio/wav"), ("a.MP3", "audio/mpeg"), ("a.flac", "audio/flac")],
)
def test_a_small_audio_file_goes_as_it_is(api, tmp_path, name, mime_type):
    _transcriber(tmp_path).transcribe(_recording(tmp_path, name))
    blob = api.parts()[1].inline_data
    assert (blob.data, blob.mime_type) == (b"the recording", mime_type)


@pytest.mark.parametrize("name", ["a.m4a", "a.mp4", "too-large.wav"])
def test_other_files_go_as_mono_mp3(api, tmp_path, monkeypatch, name):
    if name == "too-large.wav":
        monkeypatch.setattr(gemini, "MAX_INLINE_BYTES", 5)
    _transcriber(tmp_path).transcribe(_recording(tmp_path, name))
    blob = api.parts()[1].inline_data
    assert blob.mime_type == "audio/mpeg"
    assert blob.data == b"mp3 {'channels': 1, 'rate': 16000, 'bitrate': '64k'}"


def test_the_longest_chunk_fits_in_a_request():
    bytes_per_second = 64_000 / 8
    assert module.REMOTE_MAX_DURATION_SECONDS * bytes_per_second < gemini.MAX_INLINE_BYTES
    assert gemini.MAX_INLINE_BYTES * 4 / 3 < 20_000_000


# -- long recordings ---------------------------------------------------------------------


@pytest.fixture
def long_recording(api, monkeypatch, tmp_path):
    monkeypatch.setattr(module, "_decode_audio", lambda path: _Audio(150_000))
    return _recording(tmp_path, "long.mp3")


def test_every_chunk_gets_the_same_instruction(api, tmp_path, long_recording):
    api.answers = [_answer("ensimmäinen"), _answer("toinen"), _answer("kolmas")]
    transcriber = _transcriber(
        tmp_path, language="fi", default_prompt="Names: Kometankuja.", max_duration_seconds=60
    )
    result = transcriber.transcribe(long_recording)

    # The end of the previous transcript would read as something to do or to repeat.
    expected = gemini.transcription_instruction("Names: Kometankuja.", "fi")
    assert api.instructions() == [expected] * 3
    assert [word in result.raw_transcript for word in ("ensimmäinen", "toinen", "kolmas")] == [
        True
    ] * 3
    assert result.usage["total_tokens"] == 3 * 292
    assert api.closed == 1


def test_a_chunk_that_is_cut_off_is_not_passed_on_as_whole(api, tmp_path, long_recording):
    api.answers = [_answer("ensimmäinen"), _answer("toi", "MAX_TOKENS")]
    with pytest.raises(RuntimeError, match=r"Segment 2 of 3 .*IncompleteTranscriptError"):
        _transcriber(tmp_path, max_duration_seconds=60).transcribe(long_recording)
    assert len(api.requests) == 2


def test_a_cut_off_chunk_is_marked_with_allow_partial(api, tmp_path, long_recording):
    api.answers = [_answer("ensimmäinen"), _answer("toi", "MAX_TOKENS"), _answer("kolmas")]
    result = _transcriber(tmp_path, max_duration_seconds=60, allow_partial=True).transcribe(
        long_recording
    )
    assert "[Transcription failed for segment 2]" in result.raw_transcript
    assert "toi" not in result.raw_transcript and "kolmas" in result.raw_transcript
    assert [failed["segment"] for failed in result.failed_segments] == [2]
