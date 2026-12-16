"""Which model names a route runs on the server's own credentials.

A request that names a model gets it only when the route offers that model, and a
chat model that is not open (``model_settings.open_models``) only for the GAIK
team. The team tier comes from the signed-in user's session: the Next proxy reads
it there and sends ``x-gaik-model-tier`` on the requests it forwards; it never
forwards a browser's own copy of that header. A request on the user's own key
runs on their credential and is not limited here.
"""

from __future__ import annotations

import os
from collections.abc import Iterable

from fastapi import HTTPException

from .model_settings import (
    gemini_provider,
    is_open_model,
    menu_provider,
    request_is_staff,
    request_model_settings,
    server_models,
)

# A further chat deployment the report demos may name beside the server catalogue:
# the Report Writer page's writer default.
_EXTRA_CHAT_DEFAULT = "gpt-6-luna"


# What the Transcriber page offers beside the HH server and the server's own cloud model.
_TRANSCRIBER_PAGE_MODELS = ("gemini-4-hydrogen",)

# GAIK's fine-tune of Whisper large v3 for Finnish dialects
# (GAIK-project/whisper-large-v3-fi-dialects), served on the HH server beside its
# WhisperX with the same API, so gaik's whisper_local runs it. Offered where the
# deployment sets its address and key.
DIALECT_MODEL = "whisper_fi_dialects"
DIALECT_BASE_ENV = "LOCAL_DIALECT_TRANSCRIBER_API_BASE"
DIALECT_KEY_ENV = "LOCAL_DIALECT_TRANSCRIBER_API_KEY"
# Models gaik's Transcriber runs that a report run does not name unless the deployment
# lists them in DEMO_TRANSCRIPTION_MODELS: OpenAI has gpt-transcribe, and an Azure
# resource only when it is deployed there.
_NOT_BY_DEFAULT = frozenset({"gpt-transcribe"})


def _env_list(name: str, default: str) -> list[str]:
    return [v.strip() for v in os.getenv(name, default).split(",") if v.strip()]


def dialect_server() -> tuple[str, str] | None:
    """The dialect model's server address and key, or None where either is unset."""
    base = os.getenv(DIALECT_BASE_ENV, "").strip().rstrip("/")
    key = os.getenv(DIALECT_KEY_ENV, "").strip()
    return (base, key) if base and key else None


def _server_config() -> dict:
    from .config import server_api_config

    try:
        return server_api_config()
    except Exception:
        return {}


def is_team_only(model: str) -> bool:
    """Whether ``model`` is kept for the GAIK team, whatever credentials the server has.

    Every chat model is, except the open ones (``model_settings.is_open_model``).
    Speech-to-text models are not limited, the dialect model on the HH server among
    them, and the model a request without a choice runs on is open to that request: it
    runs anyway (``config.server_api_config`` makes it an open one outside the team
    where the provider has one).
    """
    if is_open_model(model) or model in transcription_models() or model == DIALECT_MODEL:
        return False
    return model != str(_server_config().get("model") or "")


def chat_models() -> list[str]:
    """Chat models the report demos may name: the server's own model, the server
    catalogue's models on the same provider (these routes run every step on it)
    and ``DEMO_EXTRA_CHAT_MODELS`` (comma-separated)."""
    config = _server_config()
    provider, default = menu_provider(config), config.get("model")
    models = [str(default)] if default else []
    models += [m.model for m in server_models() if m.provider == provider]
    models += _env_list("DEMO_EXTRA_CHAT_MODELS", _EXTRA_CHAT_DEFAULT)
    return list(dict.fromkeys(models))


def transcription_models() -> list[str]:
    """Speech-to-text models the report demos may name: those of
    ``DEMO_TRANSCRIPTION_MODELS`` (by default all but ``_NOT_BY_DEFAULT``) and the
    server's own that gaik's Transcriber runs (``transcriber_names``), which every report
    demo passes it to."""
    runnable = transcriber_names()
    models = _env_list("DEMO_TRANSCRIPTION_MODELS", ",".join(sorted(runnable - _NOT_BY_DEFAULT)))
    configured = _server_config().get("transcription_model")
    if configured:
        models.append(str(configured))
    return [m for m in dict.fromkeys(models) if m in runnable]


def transcriber_names() -> frozenset[str]:
    """The names gaik's Transcriber takes as ``transcription_model``
    (``ALLOWED_TRANSCRIPTION_MODELS``) in a report run, less ``whisper_local``, which needs
    an endpoint and key the report runs do not pass, ``whisper``, its alias that runs as
    ``whisper-1`` does (on Azure both run the configured deployment), so one name stands
    for it, and the Gemini models, which need a Google config where a report run passes an
    OpenAI or Azure one. The Transcriber refuses any other name, a deployment name too, but
    only once it transcribes. Empty where gaik's transcriber cannot be imported, so that
    nothing named is taken while the model list still loads.
    """
    return frozenset(
        name
        for name in _gaik_transcriber_names() - {"whisper_local", "whisper"}
        if not name.startswith("gemini-")
    )


def _gaik_transcriber_names() -> frozenset[str]:
    try:
        from gaik.software_components.transcriber.transcriber import (
            ALLOWED_TRANSCRIPTION_MODELS,
        )
    except ImportError:
        return frozenset()
    return frozenset(ALLOWED_TRANSCRIPTION_MODELS)


def transcriber_page_models() -> list[str]:
    """The models the Transcriber page may name in a request: the dialect model, where
    the deployment sets its server (``dialect_server``), open to every user like the HH
    server's other models; and Gemini, where the installed gaik's Transcriber runs it
    (the API image has gaik from PyPI, and 0.14.0 does not) and the server has Google
    credentials. Gemini is a chat model too, so ``is_team_only`` keeps it for the team
    like the Gemini models in the model menu."""
    models = [DIALECT_MODEL] if dialect_server() is not None else []
    if gemini_provider() is not None:
        names = _gaik_transcriber_names()
        models += [model for model in _TRANSCRIBER_PAGE_MODELS if model in names]
    return models


def offered_to(models: Iterable[str]) -> list[str]:
    """``models`` without the team-only ones, unless the request is from the team."""
    if request_is_staff():
        return list(models)
    return [m for m in models if not is_team_only(m)]


def check_team_tier(model: str | None) -> None:
    """Refuse a team-only model outside the team (not for a user's own key)."""
    if not model or request_model_settings() is not None:
        return
    if not request_is_staff() and is_team_only(model):
        raise HTTPException(
            403, f"{model} is for the GAIK project team. Pick another model in the model menu."
        )


def check_model(model: str | None, offered: Iterable[str], field: str = "model") -> None:
    """Refuse a model the route does not offer, or a team-only one outside the team.

    No model named means the route's own default, which is always allowed. A request
    on the user's own key is not checked: it does not use the server's credentials.
    """
    if not model or request_model_settings() is not None:
        return
    offered = list(offered)
    if model not in offered:
        choices = ", ".join(offered_to(offered)[:12])
        raise HTTPException(
            422,
            f"The {field} '{model}' is not available on this demo. Leave the field empty "
            f"for the server's model{f', or use one of: {choices}' if choices else ''}.",
        )
    check_team_tier(model)


def check_transcription_model(model: str | None) -> None:
    """``check_model`` for a report run's transcription model, which must be one gaik's
    Transcriber runs (``transcriber_names``) on the user's own key too, where
    ``check_model`` does not limit it."""
    check_model(model, transcription_models(), "transcription model")
    runnable = transcriber_names()
    if model is not None and model not in runnable:
        raise HTTPException(
            422,
            f"The report demos do not run the transcription model '{model}'. Leave the "
            f"field empty for the server's model, or use one of: "
            f"{', '.join(sorted(runnable))}.",
        )
