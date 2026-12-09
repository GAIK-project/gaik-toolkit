"""What gaik's audio calls return: a transcript with its usage."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Transcript:
    """One transcription: its text (or subtitle body), the model and its usage."""

    text: str
    model: str
    provider: str
    raw: Any = None
    usage: dict[str, int] = field(default_factory=dict)


def transcription_usage(response: Any) -> dict[str, int]:
    """The usage of one transcription response, in chat-style token keys.

    OpenAI, Azure and LiteLLM answer with ``usage.type`` "tokens" (the
    gpt-4o-transcribe family) or "duration" (whisper-1), or none at all.
    """
    usage = getattr(response, "usage", None)
    if usage is None:
        return {}
    if usage.type == "tokens":
        return {
            "prompt_tokens": usage.input_tokens,
            "completion_tokens": usage.output_tokens,
            "total_tokens": usage.total_tokens,
        }
    if usage.type == "duration":
        return {"audio_seconds": math.ceil(usage.seconds)}
    raise ValueError(f"Unknown transcription usage type {usage.type!r}")
