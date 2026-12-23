"""Factory that turns a config dict into a ``ProviderClient`` instance.

Lazy-imports the provider-specific adapter so that an installation without the
``llm-anthropic`` or ``llm-google`` extras can still use OpenAI/Azure.
"""

from __future__ import annotations

from gaik.software_components.config import create_openai_client
from gaik.software_components.llm.base import ProviderClient
from gaik.software_components.llm.providers import Provider, resolve_provider
from gaik.software_components.llm.traced_client import traced_client


def create_llm_client(config: dict) -> ProviderClient:
    """Return a ``ProviderClient`` matching the configured provider.

    Accepts either the new ``{"provider": ..., ...}`` shape or the legacy
    OpenAI/Azure dict (``{"use_azure": True, "api_key": ...}``). Raises
    ``ImportError`` with a useful hint if the provider's SDK extra is missing.

    The client is wrapped for tracing only when gaik's tracing is switched on:
    an OTLP endpoint or ``GAIK_TRACING=true`` is set, never because of what is
    installed (see ``gaik.observability.tracing``); otherwise it is returned as
    is. A wrapped client's model calls each make an OpenTelemetry span, sent
    through gaik's own exporter (the ``gaik[otel]`` extra with an endpoint) or
    to the application's own tracer provider, set before or after the client is
    made. The client behaves the same either way.
    """
    return traced_client(_create_llm_client(config))


def litellm_audio_model(config: dict, key: str, *, component: str) -> str:
    """The audio model a LiteLLM config names under ``key`` (``transcription_model`` or
    ``speech_model``).

    The config's service is its chat model's and need not do audio (Claude, Gemini), so a
    config that names no audio model is refused as any other config without audio is.
    """
    model = config.get(key)
    if not model:
        raise NotImplementedError(
            f"{component} needs a LiteLLM config that names its {key} "
            f"(LITELLM_{key.upper()}), e.g. azure/<deployment>, or an OpenAI/Azure config."
        )
    return model


def _create_llm_client(config: dict) -> ProviderClient:
    name = resolve_provider(config=config)
    config = {**config, "provider": name, "use_azure": name == Provider.AZURE.value}
    if name == Provider.LITELLM.value:
        try:
            from gaik.software_components.llm.litellm_provider import LiteLLMProvider
        except ImportError as exc:
            raise ImportError(
                "LiteLLM requires the 'llm-litellm' extra: pip install 'gaik[llm-litellm]'"
            ) from exc
        return LiteLLMProvider(config)
    if name in (
        Provider.OPENAI.value,
        Provider.AZURE.value,
        Provider.OPENAI_COMPATIBLE.value,
        Provider.AITTA.value,
    ):
        from gaik.software_components.llm.openai_provider import OpenAIProvider

        return OpenAIProvider(config)
    if name in (Provider.ANTHROPIC.value, Provider.ANTHROPIC_FOUNDRY.value):
        try:
            from gaik.software_components.llm.anthropic_provider import AnthropicProvider
        except ImportError as exc:
            raise ImportError(
                "Anthropic provider requires the 'llm-anthropic' extra: "
                "pip install 'gaik[llm-anthropic]'"
            ) from exc
        return AnthropicProvider(config)
    if name in (Provider.GOOGLE.value, Provider.VERTEX.value):
        try:
            from gaik.software_components.llm.google_provider import GoogleProvider
        except ImportError as exc:
            raise ImportError(
                "Google provider requires the 'llm-google' extra: pip install 'gaik[llm-google]'"
            ) from exc
        return GoogleProvider(config)
    raise ValueError(f"Unsupported provider: {name}")


def assert_openai_or_azure(config: dict, *, component: str) -> None:
    """Raise NotImplementedError if config picks a non-OpenAI/Azure provider.

    The audio components (transcriber, parallel_transcriber, text_to_speech) call it
    for any provider but LiteLLM, which has its own ``transcribe`` and ``speech``:
    Anthropic has no audio API and Google's audio is served through different APIs.
    An OpenAI-compatible chat endpoint does not imply support for OpenAI's
    transcription or speech endpoints.
    """
    # A bare legacy config means standard OpenAI, as in create_openai_client().
    provider = resolve_provider(config={"use_azure": False, **config})
    if provider not in {Provider.OPENAI.value, Provider.AZURE.value}:
        raise NotImplementedError(
            f"{component} only supports OpenAI/Azure (got provider='{provider}'). "
            "OpenAI-compatible chat endpoints do not necessarily support "
            "transcription or text-to-speech. Configure an OpenAI/Azure audio provider, "
            "or a LiteLLM config with a transcription_model or speech_model."
        )


def build_compat_client(config: dict):
    """Pick a client matching the config's provider, with legacy bit-for-bit fallback.

    Components call this from their constructors so OpenAI/Azure users keep
    using the original ``OpenAI``/``AzureOpenAI`` instance (preserving the exact
    deterministic call paths and kwargs in older code), while non-OpenAI
    providers go through the multi-provider ``ProviderClient`` adapter.

    Returns the raw ``OpenAI``/``AzureOpenAI`` client for OpenAI/Azure configs,
    including legacy configs with ``use_azure``; returns a ``ProviderClient``
    for other providers, including Aitta and custom compatible servers.
    Minimal legacy dictionaries without either routing field retain standard
    OpenAI. New callers wanting the environment-selected provider should use
    ``get_llm_config()`` or ``create_llm_client()``.
    """
    if "provider" not in config and "use_azure" not in config:
        return create_openai_client({**config, "provider": Provider.OPENAI.value})
    name = resolve_provider(config=config)
    if name in (Provider.OPENAI.value, Provider.AZURE.value):
        return create_openai_client({**config, "provider": name})
    return create_llm_client(config)
