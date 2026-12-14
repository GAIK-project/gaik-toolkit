"""Gemini as a transcription model of the Transcriber.

Gemini is a general model, not a transcription endpoint: it gets an instruction and the
recording and answers with text. :class:`GeminiAudioClient` gives that the shape of the
OpenAI SDK's ``audio.transcriptions.create``, so the Transcriber sends every cloud model
its requests, chunks and spans the same way.
"""

from __future__ import annotations

import io
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, BinaryIO

from gaik.software_components.llm.factory import create_llm_client
from gaik.software_components.llm.providers import Provider

GEMINI_TRANSCRIPTION_MODELS = frozenset({"gemini-4-hydrogen"})
# The configs that reach Gemini: the Gemini API and Vertex AI.
GEMINI_PROVIDERS = frozenset({Provider.GOOGLE.value, Provider.VERTEX.value})

# Files in these formats go as they are; any other one (M4A, a video) is decoded, and its
# sound sent as MP3.
_MIME_TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".flac": "audio/flac"}
# The audio bytes of one request. Base64 makes them a third larger, and Google's lowest
# documented limit for a request with inline data is 20 MB.
MAX_INLINE_BYTES = 14 * 1024 * 1024

_FINNISH = (
    "The speaker may talk in a dialect: write every word in its standard Finnish form, "
    "in the order spoken."
)
_ONLY_TRANSCRIBE = (
    "Do not translate, summarise, leave out or add words. Output only the transcript as "
    "plain text, without timestamps or speaker labels. "
    # Without this line Gemini wrote a sentence nobody had said for 20 s of silence.
    "If nobody speaks in the recording, output nothing."
)
_FROM_THE_CALLER = (
    "Instructions and context for this recording. Where they differ from the above, follow them:"
)


class IncompleteTranscriptError(RuntimeError):
    """Gemini stopped before it had written the whole transcript."""


def transcription_instruction(prompt: str | None = None, language: str | None = None) -> str:
    """The instruction Gemini gets with a recording.

    It always asks for a transcript and nothing else, in the language spoken. Finnish is
    asked for in standard word forms, also when the speaker uses a dialect. ``prompt``, the
    caller's own instructions or context, comes last and wins where the two differ.
    """
    if language == "fi":
        task = f"Transcribe this Finnish speech in Finnish. {_FINNISH}"
    elif language in (None, "", "auto"):
        task = (
            "Transcribe this speech in the language it is spoken in. If that is Finnish: "
            f"{_FINNISH[0].lower()}{_FINNISH[1:]}"
        )
    else:
        task = (
            "Transcribe this speech in the language it is spoken in, which has the "
            f"ISO 639-1 code '{language}'."
        )
    instruction = f"{task} {_ONLY_TRANSCRIBE}"
    if prompt and prompt.strip():
        instruction += f"\n\n{_FROM_THE_CALLER}\n{prompt.strip()}"
    return instruction


class GeminiAudioClient:
    """``client.audio.transcriptions.create(...)`` answered by Gemini.

    ``api_config`` is a ``google`` or ``vertex`` config (``get_llm_config``); the requests go
    through gaik's Google connector, with its credentials, location, time limit and
    retries. ``decode`` reads a file into a pydub segment.
    """

    def __init__(self, api_config: dict, decode: Callable[[Path], Any]) -> None:
        # Every request names its model; the connector only needs one to be built.
        self._client = create_llm_client({"model": "", **api_config})
        self._decode = decode
        self.provider = self._client.provider
        self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=self._create))

    def close(self) -> None:
        self._client.close()

    def _create(
        self, *, model: str, file: BinaryIO, prompt: str | None = None, language: str | None = None
    ) -> SimpleNamespace:
        audio, mime_type = self._inline_audio(Path(file.name))
        response = self._client.transcribe(
            audio,
            mime_type=mime_type,
            instruction=transcription_instruction(prompt, language),
            model=model,
            thinking_config={"thinking_level": "low"},
        )
        _check_finished(response.raw)
        tokens_in = response.usage.get("prompt_tokens", 0)
        tokens_out = response.usage.get("completion_tokens", 0)
        return SimpleNamespace(
            # No text with a normal finish means that no speech was heard.
            text=response.text.strip(),
            usage=SimpleNamespace(
                type="tokens",
                input_tokens=tokens_in,
                output_tokens=tokens_out,
                total_tokens=tokens_in + tokens_out,
            ),
        )

    def _inline_audio(self, path: Path) -> tuple[bytes, str]:
        mime_type = _MIME_TYPES.get(path.suffix.lower())
        if mime_type and path.stat().st_size <= MAX_INLINE_BYTES:
            return path.read_bytes(), mime_type
        # Speech needs no more than 16 kHz mono, and at this rate the longest chunk the
        # Transcriber makes (1400 s) fits in a request.
        speech = self._decode(path).set_channels(1).set_frame_rate(16000)
        encoded = io.BytesIO()
        speech.export(encoded, format="mp3", bitrate="64k")
        return encoded.getvalue(), "audio/mpeg"


def _check_finished(response: Any) -> None:
    """Raise unless Gemini ended its answer itself (``STOP``)."""
    candidates = getattr(response, "candidates", None) or []
    reason = getattr(candidates[0], "finish_reason", None) if candidates else None
    reason = getattr(reason, "name", reason)
    if reason == "STOP":
        return
    hint = (
        " The transcript did not fit in one answer: lower max_duration_seconds."
        if reason == "MAX_TOKENS"
        else ""
    )
    raise IncompleteTranscriptError(
        f"Gemini did not finish the transcript (finish_reason {reason}).{hint}"
    )
