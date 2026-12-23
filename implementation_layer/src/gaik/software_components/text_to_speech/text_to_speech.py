from __future__ import annotations

import logging
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import requests

from gaik.observability.tracing import llm_span
from gaik.software_components.config import create_openai_client, get_openai_config
from gaik.software_components.endpoints import check_endpoint, log_endpoint
from gaik.software_components.env_file import load_env_file
from gaik.software_components.llm.factory import (
    assert_openai_or_azure,
    create_llm_client,
    litellm_audio_model,
)
from gaik.software_components.llm.providers import resolve_provider

logger = logging.getLogger(__name__)

SUPPORTED_LANGUAGES = {
    "fi": "Finnish",
    "en": "English",
}
SUPPORTED_RESPONSE_FORMATS = {
    "mp3": "audio/mpeg",
    "opus": "audio/ogg",
    "aac": "audio/aac",
    "flac": "audio/flac",
    "wav": "audio/wav",
    "pcm": "application/octet-stream",
}
DEFAULT_LANGUAGE = "fi"
DEFAULT_MODEL = "tts-hd"
DEFAULT_VOICE = "marin"
DEFAULT_RESPONSE_FORMAT = "mp3"


# tts-1 and tts-1-hd (with a dated suffix such as tts-1-hd-1106) and the usual Azure
# deployment names for them: tts, tts-hd.
_TTS_1_FAMILY = re.compile(r"tts(?:-1)?(?:-hd)?(?:-\d+)?", re.IGNORECASE)
# Every speech model takes alloy: Azure's tts and tts-hd take alloy, echo, fable, onyx,
# nova and shimmer, OpenAI's tts-1 a few more, and gpt-4o-mini-tts all of them and
# marin and cedar. marin is refused by the tts-1 family.
_PLAIN_DEFAULT_VOICE = "alloy"


def _is_tts_1(model: str) -> bool:
    """Whether the name is the tts-1 family's, also with LiteLLM's service before it
    (``azure/tts-hd``)."""
    return bool(_TTS_1_FAMILY.fullmatch(model.strip().rsplit("/", 1)[-1]))


def _default_voice(model: str, chosen: bool | None = None) -> str:
    """The voice used when the caller names none.

    ``marin`` (``DEFAULT_VOICE``) goes only where the instructions go
    (:func:`_takes_instructions`): a model whose name has ``gpt``, or one the caller
    said takes them. Any other name, such as an Azure ``tts-hd`` deployment named
    ``speech-fi``, may be the ``tts-1`` family, which refuses ``marin``: it gets ``alloy``.
    """
    return DEFAULT_VOICE if _takes_instructions(model, chosen) else _PLAIN_DEFAULT_VOICE


def _takes_instructions(model: str, chosen: bool | None = None) -> bool:
    """Whether to send ``instructions`` to a speech model or deployment.

    ``tts-1`` and ``tts-1-hd`` take none (OpenAI's API reference; Azure answers 400), and
    their names (``tts``, ``tts-1``, ``tts-hd``, ``tts-1-hd``, with an optional dated
    suffix) never get them. Otherwise ``chosen`` decides when the caller set it
    (``TextToSpeech(send_instructions=...)`` or ``api_config["tts_instructions"]``), and
    the name when not: a name with ``gpt`` (``gpt-4o-mini-tts``) gets them. An Azure
    ``gpt-4o-mini-tts`` deployment named otherwise needs ``send_instructions=True``.
    """
    if _is_tts_1(model):
        return False
    if chosen is not None:
        return bool(chosen)
    return "gpt" in model.lower()


@dataclass
class SpeechSynthesisResult:
    audio_bytes: bytes
    job_id: str
    model: str
    voice: str
    language: str
    response_format: str = DEFAULT_RESPONSE_FORMAT
    content_type: str = SUPPORTED_RESPONSE_FORMATS[DEFAULT_RESPONSE_FORMAT]
    # The instructions sent with the request (the language line first); None for a
    # model that takes none (_takes_instructions), which speaks the text as written.
    instructions: str | None = None

    @property
    def filename(self) -> str:
        return f"{self.job_id}.{self.response_format}"

    def save(self, destination: str | Path) -> Path:
        target = Path(destination)
        if target.suffix:
            target.parent.mkdir(parents=True, exist_ok=True)
        else:
            target.mkdir(parents=True, exist_ok=True)
            target = target / self.filename
        target.write_bytes(self.audio_bytes)
        return target


class TextToSpeech:
    """Generate speech audio from text using OpenAI or Azure OpenAI.

    Every request carries the voice and ``response_format``. The instructions (the
    language line, ``default_instructions`` and a call's ``instructions``) go to a model
    whose name contains ``gpt``, never to the ``tts-1`` family, and to any other name
    only with ``send_instructions=True`` (or ``api_config["tts_instructions"]``), for
    an Azure ``gpt-4o-mini-tts`` deployment named otherwise (:func:`_takes_instructions`).
    ``SpeechSynthesisResult.instructions`` says what was sent. ``speed`` goes to a model
    without instructions always, and to one with them only when it is not 1.0, the
    default. Without a ``voice``, a model that gets the instructions speaks with
    ``marin`` (``DEFAULT_VOICE``) and any other with ``alloy``, since the ``tts-1``
    family refuses ``marin`` (:func:`_default_voice`).
    """

    def __init__(
        self,
        api_config: dict | None = None,
        *,
        use_azure: bool = True,
        model: str | None = None,
        language: Literal["fi", "en"] = DEFAULT_LANGUAGE,
        voice: str | None = None,
        response_format: Literal[
            "mp3", "opus", "aac", "flac", "wav", "pcm"
        ] = DEFAULT_RESPONSE_FORMAT,
        speed: float = 1.0,
        default_instructions: str | None = None,
        send_instructions: bool | None = None,
    ) -> None:
        self.api_config = api_config or get_openai_config(use_azure=use_azure)
        # None decides by the model name; api_config["tts_instructions"] is the same switch.
        self.send_instructions = (
            send_instructions
            if send_instructions is not None
            else self.api_config.get("tts_instructions")
        )
        # Resolve like create_openai_client: a bare legacy config (neither
        # ``provider`` nor ``use_azure``) means standard OpenAI, whatever LLM_PROVIDER says.
        provider = resolve_provider(config={"use_azure": False, **self.api_config})
        self._litellm = provider == "litellm"
        if self._litellm:
            if "/" not in (model or ""):
                # A plain name goes to the config's own service, which must do speech.
                litellm_audio_model(self.api_config, "speech_model", component="TextToSpeech")
            # gaik's LiteLLM connector makes the speech (its ``speech`` method).
            self.client = create_llm_client(self.api_config)
        else:
            assert_openai_or_azure({"provider": provider}, component="TextToSpeech")
            # Azure speech goes through _synthesize_with_azure_endpoint's raw HTTP call,
            # which never touches this client; building it there would demand an unused
            # AZURE_ENDPOINT.
            self.client = (
                None
                if self.api_config.get("use_azure", False)
                else create_openai_client(self.api_config)
            )
        if self.api_config.get("use_azure", False) and self._azure_tts_endpoint():
            # Refuse a wrong address when the speaker is built, not at the first request.
            self._check_azure_tts_endpoint(self._azure_tts_endpoint())
        self.model = model or self._resolve_default_model()
        if (
            self.send_instructions is None
            and not _is_tts_1(self.model)
            and "gpt" not in self.model.lower()
        ):
            # The name says neither tts-1 nor gpt: say once, here, what is not sent.
            logger.warning(
                "TextToSpeech: the model %r is not known to take instructions, so the language "
                "line and any instructions are not sent; pass send_instructions=True for a "
                "gpt-4o-mini-tts deployment.",
                self.model,
            )
        if language not in SUPPORTED_LANGUAGES:
            supported = ", ".join(SUPPORTED_LANGUAGES)
            raise ValueError(f"Unsupported language '{language}'. Supported languages: {supported}")
        self.language = language
        self.voice = voice or _default_voice(self.model, self.send_instructions)
        self.response_format = response_format
        self.speed = speed
        self.default_instructions = default_instructions

    def synthesize(
        self,
        text: str,
        *,
        language: Literal["fi", "en"] | None = None,
        voice: str | None = None,
        instructions: str | None = None,
        speed: float | None = None,
        response_format: Literal["mp3", "opus", "aac", "flac", "wav", "pcm"] | None = None,
    ) -> SpeechSynthesisResult:
        text = text.strip()
        if not text:
            raise ValueError("Text input cannot be empty.")
        resolved_language = language or self.language
        if resolved_language not in SUPPORTED_LANGUAGES:
            supported = ", ".join(SUPPORTED_LANGUAGES)
            raise ValueError(
                f"Unsupported language '{resolved_language}'. Supported languages: {supported}"
            )

        resolved_voice = voice or self.voice
        resolved_speed = self.speed if speed is None else speed
        resolved_format = response_format or self.response_format
        if resolved_format not in SUPPORTED_RESPONSE_FORMATS:
            supported = ", ".join(SUPPORTED_RESPONSE_FORMATS)
            raise ValueError(
                f"Unsupported response format '{resolved_format}'. Supported formats: {supported}"
            )

        resolved_instructions = (
            self._build_instructions(language=resolved_language, instructions=instructions)
            if _takes_instructions(self.model, self.send_instructions)
            else None
        )
        request: dict = {
            "model": self.model,
            "input": text,
            "voice": resolved_voice,
            "response_format": resolved_format,
        }
        # The tts-1 family takes speed; a GPT speech model gets it only when it was asked
        # for, since 1.0 is the default anyway.
        if resolved_instructions is None or resolved_speed != 1.0:
            request["speed"] = resolved_speed
        if resolved_instructions is not None:
            request["instructions"] = resolved_instructions

        use_azure = self.api_config.get("use_azure", False)
        with llm_span(
            "TextToSpeech",
            provider="litellm" if self._litellm else "azure" if use_azure else "openai",
            model=self.model,
            operation="text_to_speech",
        ) as call:
            if self._litellm:
                speech = {key: value for key, value in request.items() if key != "input"}
                audio_bytes = self.client.speech(text, **speech)
            elif use_azure:
                audio_bytes = self._synthesize_with_azure_endpoint(request)
            else:
                with self.client.audio.speech.with_streaming_response.create(**request) as response:
                    audio_bytes = b"".join(response.iter_bytes())
            call.record_text(text)

        return SpeechSynthesisResult(
            audio_bytes=audio_bytes,
            job_id=uuid.uuid4().hex,
            model=self.model,
            voice=resolved_voice,
            language=resolved_language,
            response_format=resolved_format,
            content_type=SUPPORTED_RESPONSE_FORMATS[resolved_format],
            instructions=resolved_instructions,
        )

    def _resolve_default_model(self) -> str:
        load_env_file()
        if self._litellm:
            return self.api_config["speech_model"]
        if self.api_config.get("use_azure", False):
            return os.getenv("AZURE_TTS_MODEL", DEFAULT_MODEL)
        return os.getenv("OPENAI_TTS_MODEL", DEFAULT_MODEL)

    def _synthesize_with_azure_endpoint(self, payload: dict) -> bytes:
        """POST ``payload`` (the same body the OpenAI branch sends) to the Azure speech URL.

        Azure's speech operation takes ``response_format`` and ``speed`` as OpenAI's
        does, so the audio comes back in the format the result is labelled with.
        """
        tts_endpoint, api_key = self._azure_tts_target()

        response = requests.post(
            tts_endpoint,
            headers={
                "Content-Type": "application/json",
                "api-key": api_key,
            },
            json=payload,
            timeout=120,
        )
        response.raise_for_status()
        return response.content

    def _azure_tts_endpoint(self) -> str | None:
        load_env_file()
        return self.api_config.get("tts_endpoint") or os.getenv("TTS_ENDPOINT")

    def _azure_tts_target(self) -> tuple[str, str]:
        """The Azure speech URL and its key, taken together from one source.

        ``api_config["tts_endpoint"]`` goes with ``api_config["api_key"]``; ``TTS_ENDPOINT``
        goes with ``AZURE_API_KEY``, as before, so a speech resource with its own key keeps
        working. Either falls back to the other key when its own is missing.
        """
        load_env_file()
        tts_endpoint = self._azure_tts_endpoint()
        if self.api_config.get("tts_endpoint"):
            api_key = self.api_config.get("api_key") or os.getenv("AZURE_API_KEY")
        else:
            api_key = os.getenv("AZURE_API_KEY") or self.api_config.get("api_key")
        if not tts_endpoint:
            raise ValueError(
                "No Azure text-to-speech endpoint: set api_config['tts_endpoint'] or TTS_ENDPOINT."
            )
        if not api_key:
            raise ValueError(
                "No Azure text-to-speech key: set api_config['api_key'] or AZURE_API_KEY."
            )
        self._check_azure_tts_endpoint(tts_endpoint)
        return tts_endpoint, api_key

    def _check_azure_tts_endpoint(self, tts_endpoint: str) -> None:
        host = check_endpoint(
            tts_endpoint,
            provider="azure",
            allowed_hosts=self.api_config.get("allowed_endpoint_hosts"),
            what="tts_endpoint",
        )
        log_endpoint("azure", host)

    def _build_instructions(self, *, language: str, instructions: str | None) -> str:
        language_instruction = {
            "fi": "Speak naturally in Finnish with clear pronunciation.",
            "en": "Speak naturally in English with clear pronunciation.",
        }[language]

        instruction_parts = [language_instruction]
        if self.default_instructions:
            instruction_parts.append(self.default_instructions.strip())
        if instructions:
            instruction_parts.append(instructions.strip())
        return " ".join(part for part in instruction_parts if part)
