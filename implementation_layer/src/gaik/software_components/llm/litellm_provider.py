"""Optional LiteLLM backend behind the same GAIK component interface."""

from __future__ import annotations

import base64
import json
import logging
import re
from collections.abc import Iterator
from typing import Any

import litellm
from pydantic import BaseModel, ValidationError

from gaik.observability.tracing import record_request, record_response
from gaik.software_components.endpoints import (
    EndpointNotAllowedError,
    check_endpoint,
    log_endpoint,
    vertex_host,
)
from gaik.software_components.llm.audio import Transcript
from gaik.software_components.llm.base import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT_SECONDS,
    ChatMessage,
    ChatResponse,
    UsageCounter,
)
from gaik.software_components.llm.blocked import blocked_request_error, check_openai_choice
from gaik.software_components.llm.claude_options import (
    _NO_FORCED_TOOL_MODELS,
    _NO_SAMPLING_MODELS,
    _SAMPLING_KEYS,
    _STRICT_TOOL_MODELS,
    DEFAULT_MAX_TOKENS,
    _accepts_effort,
    _is_family,
    _strict_schema,
    _within_dropped_bounds,
)
from gaik.software_components.llm.config import VERTEX_DEFAULT_LOCATION, _env
from gaik.software_components.llm.content import image_data
from gaik.software_components.llm.gemini_schema import gemini_schema
from gaik.software_components.llm.parameters import normalize_chat_kwargs
from gaik.software_components.llm.retries import with_retries

logger = logging.getLogger(__name__)

# LiteLLM's services for Gemini models: Vertex AI and the Gemini API.
_GEMINI_SERVICES = frozenset({"vertex_ai", "gemini"})
# Settings that belong to one service: sent with an audio or embedding request
# only to the service they came for.
_VERTEX_SETTINGS = ("vertex_project", "vertex_location", "vertex_credentials")
_VERTEX_SERVICES = frozenset({"vertex_ai", "vertex_ai_beta"})
_SERVICE_CREDENTIALS = ("api_key", "api_base", "api_version", *_VERTEX_SETTINGS)
# LiteLLM's second names for a service, which take the same key and address.
_SAME_SERVICE = {
    "ollama_chat": "ollama",
    "cohere_chat": "cohere",
    "text-completion-openai": "openai",
}
# One Microsoft Foundry resource serves these at one address with one key.
_AZURE_SERVICES = frozenset({"azure", "azure_ai", "azure_text"})
# LiteLLM's services for Claude: the Anthropic API and Microsoft Foundry.
_CLAUDE_SERVICES = frozenset({"anthropic", "azure_ai"})


def _claude_options(model: str, options: dict[str, Any], config: dict) -> dict[str, Any]:
    """The options gaik's Claude connector sends, for a plain Claude name.

    The effort goes as ``output_config.effort`` to a model that takes that level
    and is dropped for any other: LiteLLM's ``reasoning_effort`` would also turn
    on thinking, which the Claude connector never does. Sampling options are
    dropped for the models that refuse them, one token limit becomes
    ``max_tokens``, and without one the config's ``max_tokens`` or 16000 applies,
    not LiteLLM's default of the model's whole output limit.
    """
    options = dict(options)
    effort = options.pop("reasoning_effort", None)
    if _accepts_effort(model, effort):
        options["output_config"] = {**(options.get("output_config") or {}), "effort": effort}
    if _is_family(model, _NO_SAMPLING_MODELS):
        for key in _SAMPLING_KEYS:
            options.pop(key, None)
    token_keys = [
        key
        for key in ("max_tokens", "max_completion_tokens", "max_output_tokens")
        if key in options
    ]
    if len(token_keys) > 1:
        raise ValueError("Use only one token limit: " + ", ".join(token_keys))
    if token_keys:
        options["max_tokens"] = options.pop(token_keys[0])
    else:
        options["max_tokens"] = config.get("max_tokens") or DEFAULT_MAX_TOKENS
    return options


def _inline_images(messages: list[ChatMessage]) -> list[ChatMessage]:
    """Image parts as gaik's own Google and Claude connectors take them: a base64
    data URL only, so LiteLLM fetches no URL for the caller, without the metadata
    the file carries besides the pixels (``content.image_data``)."""
    result = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    mime_type, data = image_data(part)
                    image = part.get("image_url")
                    url = f"data:{mime_type};base64,{base64.b64encode(data).decode('ascii')}"
                    image = {**image, "url": url} if isinstance(image, dict) else {"url": url}
                    part = {**part, "image_url": image}
                parts.append(part)
            message = {**message, "content": parts}
        result.append(message)
    return result


def _send(call, options: dict[str, Any]):
    """``call(**options)``, retried by gaik rather than by LiteLLM.

    LiteLLM's ``num_retries`` resends at once and resends refused requests (400,
    401) too. gaik retries only what may pass (429, 5xx, a timeout, a lost
    connection) and waits 1, 2, 4 ... seconds between tries, as the providers' own
    SDKs back off.
    """
    retries = options.pop("num_retries", DEFAULT_MAX_RETRIES)
    return with_retries(lambda: call(**options, num_retries=0), tries=int(retries) + 1)


def _is_strict_rejection(error: BaseException) -> bool:
    """Whether Claude refused a strict tool's schema: a word for it in the message,
    or an error about the tool itself (``tools.0.custom: For 'number' type, ...``)."""
    message = str(getattr(error, "message", error)).lower()
    return any(word in message for word in ("strict", "schema", "grammar")) or bool(
        re.search(r"tools\.\d+\.custom", message)
    )


def _with_system(messages: list[ChatMessage], text: str) -> list[ChatMessage]:
    """``messages`` with ``text`` as a system message after the leading ones, so it
    joins Claude's system prompt as the Claude connector's addition does."""
    lead = 0
    while lead < len(messages) and messages[lead].get("role") == "system":
        lead += 1
    return [*messages[:lead], {"role": "system", "content": text}, *messages[lead:]]


def _check_vertex_location(model: str, location: str) -> None:
    """Refuse a Vertex AI request LiteLLM would send to another location.

    LiteLLM swaps a named location for the first of a model's ``supported_regions``
    in its price list when the location is not among them, with only a warning.
    gaik uses a named location as given, as its Google connector does, so such a
    request is an error here instead of leaving the region.
    """
    try:
        from litellm.llms.vertex_ai.vertex_llm_base import VertexBase
    except ImportError:  # A LiteLLM without the lookup does not swap locations.
        return
    name = model.split("/", 1)[1] if model.split("/", 1)[0] in _VERTEX_SERVICES else model
    used = VertexBase.get_vertex_region(location, name)
    if used != location:
        raise EndpointNotAllowedError(
            f"LiteLLM would send {name} to Vertex AI location '{used}', not the "
            f"'{location}' named; name a location the model is served in"
        )


class LiteLLMProvider:
    """Use explicit LiteLLM model IDs such as ``azure/gpt-6-luna``.

    A plain model name works too when ``litellm_provider`` names the service, for
    example ``{"model": "gemini-2.5-flash", "litellm_provider": "vertex_ai"}``, so a
    caller can keep showing and comparing the name it already uses.

    Credentials and options are scoped to each request. This adapter does not
    modify LiteLLM globals, environment variables, callbacks, or logging.
    """

    provider = "litellm"

    def __init__(self, config: dict):
        self.model = config.get("model", "")
        self.litellm_provider = config.get("litellm_provider") or None
        if not self.model or ("/" not in self.model and not self.litellm_provider):
            raise ValueError(
                "LiteLLM requires a provider-prefixed model, e.g. azure/gpt-6-luna, "
                "or a plain model with litellm_provider, e.g. vertex_ai"
            )
        self.embedding_model = config.get("embedding_model", "")
        config = dict(config)
        if (
            self._is_gemini(self.model)
            and self.litellm_provider == "vertex_ai"
            and not config.get("vertex_location")
            and not config.get("base_url")
        ):
            # LiteLLM's own default is us-central1. The Google connector reads
            # GOOGLE_CLOUD_LOCATION and else stays in the EU, and so does this one.
            config["vertex_location"] = _env("GOOGLE_CLOUD_LOCATION") or VERTEX_DEFAULT_LOCATION
        if config.get("base_url"):
            host = check_endpoint(
                config["base_url"],
                provider="litellm",
                allowed_hosts=config.get("allowed_endpoint_hosts"),
                what="base_url",
            )
        elif self._service(self.model) == "vertex_ai" and config.get("vertex_location"):
            # The host LiteLLM builds from the location, so the log names the region.
            host = vertex_host(str(config["vertex_location"]))
            _check_vertex_location(self.model, str(config["vertex_location"]))
        else:
            host = f"default for {self._service(self.model)}"
        log_endpoint("litellm", host)
        self._config = dict(config)
        self.raw = litellm
        self.usage = UsageCounter()

    def _service(self, model: str) -> str:
        """The LiteLLM service a model goes to: its prefix, else ``litellm_provider``."""
        return model.split("/", 1)[0] if "/" in model else str(self.litellm_provider)

    def _is_gemini(self, model: str) -> bool:
        """A plain Gemini name, which stands in for gaik's Google connector. A
        prefixed model keeps LiteLLM's own handling."""
        return (
            "/" not in model
            and self.litellm_provider in _GEMINI_SERVICES
            and model.startswith("gemini")
        )

    def _is_claude(self, model: str) -> bool:
        """A plain Claude name, which stands in for gaik's Claude connector. A
        prefixed model keeps LiteLLM's own handling."""
        return (
            "/" not in model
            and self.litellm_provider in _CLAUDE_SERVICES
            and model.startswith("claude")
        )

    def _options(self, kwargs: dict[str, Any], *, chat: bool = True) -> dict[str, Any]:
        options = {}
        for source, target in (
            ("api_key", "api_key"),
            ("base_url", "api_base"),
            ("api_version", "api_version"),
            ("timeout", "timeout"),
            ("max_retries", "num_retries"),
            ("vertex_project", "vertex_project"),
            ("vertex_location", "vertex_location"),
            ("vertex_credentials", "vertex_credentials"),
        ):
            if self._config.get(source) is not None:
                options[target] = self._config[source]
        options.setdefault("timeout", DEFAULT_TIMEOUT_SECONDS)
        options.setdefault("num_retries", DEFAULT_MAX_RETRIES)
        # An address passed with the call receives the key just as the configured
        # base_url does, so it is checked the same way. LiteLLM takes either name.
        for name in ("api_base", "base_url"):
            if kwargs.get(name) is not None:
                check_endpoint(
                    kwargs[name],
                    provider="litellm",
                    allowed_hosts=self._config.get("allowed_endpoint_hosts"),
                    what=name,
                )
        options.update(kwargs)
        if chat:
            model = options.get("model", self.model)
            options = normalize_chat_kwargs(model, options, config=self._config)
            if self._is_gemini(str(model)):
                # The Google connector drops OpenAI's reasoning option. LiteLLM would
                # make it a thinking budget, and refuses xhigh and max.
                options.pop("reasoning_effort", None)
            elif self._is_claude(str(model)):
                options = _claude_options(str(model), options, self._config)
        return options

    def _completion(self, messages: list[ChatMessage], options: dict[str, Any]) -> tuple[str, Any]:
        """The model and ``litellm.completion``'s response, with a content-filter
        refusal raised as ContentBlockedError."""
        model = options.pop("model", self.model)
        if self._service(model) == "vertex_ai" and self._config.get("vertex_location"):
            _check_vertex_location(model, str(self._config["vertex_location"]))
        if "/" not in model and self.litellm_provider:
            # A prefixed model names its own service, so only a plain one gets this.
            options.setdefault("custom_llm_provider", self.litellm_provider)
        if self._is_gemini(str(model)) or self._is_claude(str(model)):
            messages = _inline_images(messages)
        try:
            return model, _send(
                litellm.completion, {**options, "model": model, "messages": messages}
            )
        except Exception as error:
            blocked = blocked_request_error(error, provider=self.provider, model=model)
            if blocked is not None:
                raise blocked from error
            raise

    def chat(self, messages: list[ChatMessage], **kwargs: Any) -> ChatResponse:
        options = self._options(kwargs)
        effort = options.get("reasoning_effort") or (options.get("output_config") or {}).get(
            "effort"
        )
        record_request({**options, "reasoning_effort": effort})
        model, response = self._completion(messages, options)
        usage = (
            {k: v for k, v in response.usage.model_dump().items() if isinstance(v, int)}
            if response.usage
            else {}
        )
        self.usage.add(usage)
        record_response(response)
        check_openai_choice(response.choices[0], provider=self.provider, model=str(model))
        return ChatResponse(
            text=response.choices[0].message.content or "",
            model=response.model,
            provider=self.provider,
            raw=response,
            usage=usage,
        )

    def chat_parsed(
        self,
        messages: list[ChatMessage],
        response_format: type[BaseModel],
        **kwargs: Any,
    ) -> BaseModel:
        schema: Any = response_format
        model = str(kwargs.get("model", self.model))
        if self._is_claude(model):
            return self._claude_parsed(messages, response_format, **kwargs)
        if self._is_gemini(model):
            # A plain Gemini name stands in for gaik's Google connector, so it gets
            # the schema that connector sends: no $defs, titles or
            # additionalProperties. A prefixed model keeps LiteLLM's own handling.
            schema = {
                "type": "json_schema",
                "json_schema": {
                    "name": response_format.__name__,
                    "schema": gemini_schema(response_format),
                },
            }
        response = self.chat(messages, response_format=schema, **kwargs)
        return response_format.model_validate_json(response.text)

    def _claude_parsed(
        self,
        messages: list[ChatMessage],
        response_format: type[BaseModel],
        **kwargs: Any,
    ) -> BaseModel:
        """A plain Claude name's structured answer, asked as gaik's Claude connector asks.

        The schema goes as one Claude tool, in Claude's own format so LiteLLM passes
        it as it is: strict, with every object closed and the bounds it cannot carry
        stated in the descriptions, for the models that take strict tools; forced,
        or offered and asked for in the system prompt on the models that refuse a
        forced tool. A schema refused in strict form (an open dict field, say) is
        sent once more as a plain tool. An answer that breaks only a dropped bound
        on a field marked ``FIT_TO_BOUNDS`` is fitted to it; one cut off at the
        output limit is an error.
        """
        name = response_format.__name__
        model = str(kwargs.get("model", self.model))
        schema = response_format.model_json_schema()
        tool: dict[str, Any] = {
            "name": name,
            "description": (response_format.__doc__ or f"Return data matching {name}.").strip(),
            "input_schema": schema,
        }
        if _is_family(model, _STRICT_TOOL_MODELS):
            # Without strict, Claude Sonnet 5 sometimes wraps the arguments in an
            # extra key, and Pydantic rejects the whole response.
            tool["input_schema"] = _strict_schema(schema)
            tool["strict"] = True
        tool_choice: Any = {"type": "function", "function": {"name": name}}
        if _is_family(model, _NO_FORCED_TOOL_MODELS):
            # These models refuse a forced tool, so it is offered and asked for; a
            # reply without the call still raises below.
            tool_choice = "auto"
            messages = _with_system(messages, f"Answer only by calling the {name} tool.")

        def ask() -> ChatResponse:
            return self.chat(messages, tools=[tool], tool_choice=tool_choice, **kwargs)

        try:
            response = ask()
        except litellm.BadRequestError as error:
            if "strict" not in tool or not _is_strict_rejection(error):
                raise
            tool.pop("strict")
            tool["input_schema"] = schema
            response = ask()
        choice = response.raw.choices[0]
        if getattr(choice, "finish_reason", None) == "length":
            raise ValueError(
                f"Claude's answer for '{name}' was cut off at the output limit; "
                "raise max_tokens or ANTHROPIC_MAX_TOKENS."
            )
        calls = getattr(choice.message, "tool_calls", None) or []
        call = next((c for c in calls if c.function.name == name), None)
        if call is None:
            raise ValueError(f"Claude did not answer with '{name}'.")
        if getattr(choice, "finish_reason", None) == "stop":
            # A finished tool call ends in "tool_calls". LiteLLM has no name for Claude
            # 5.6's `schema_enforcement_failed` (a 200 with an unfinished tool input)
            # and reports it as "stop".
            raise ValueError(
                f"Claude could not produce output matching the schema of '{name}'; "
                "allow null for values the source may lack, or raise max_tokens."
            )
        data = json.loads(call.function.arguments or "{}")
        try:
            return response_format.model_validate(data)
        except ValidationError as error:
            # The model saw the dropped bounds only as words in the descriptions.
            fitted = (
                _within_dropped_bounds(response_format, error, data) if "strict" in tool else None
            )
            if fitted is None:
                raise
            data, changed = fitted
            result = response_format.model_validate(data)
            logger.warning(
                "Claude's answer for '%s' broke bounds its strict schema could not hold; "
                "fitted to them: %s",
                name,
                ", ".join(changed),
            )
            return result

    def chat_stream(self, messages: list[ChatMessage], **kwargs: Any) -> Iterator[str]:
        options = self._options(kwargs)
        model, stream = self._completion(messages, {**options, "stream": True})
        try:
            for chunk in stream:
                if chunk.choices:
                    check_openai_choice(chunk.choices[0], provider=self.provider, model=str(model))
                if chunk.choices and chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content
        except Exception as error:
            # LiteLLM can raise its filter error while the stream is read, too.
            blocked = blocked_request_error(error, provider=self.provider, model=str(model))
            if blocked is not None:
                raise blocked from error
            raise
        finally:
            close = getattr(stream, "close", None)
            if callable(close):
                close()

    def _check_audio_model(self, model: str, name: str, kwargs: dict[str, Any]) -> None:
        """Refuse a plain audio model whose service nothing names, as for chat.

        LiteLLM would guess its service from the name and send the config's key
        there: ``whisper-1`` goes to OpenAI with, say, an Anthropic key.
        """
        if "/" not in model and not (self.litellm_provider or kwargs.get("custom_llm_provider")):
            raise ValueError(
                f"LiteLLM needs a provider-prefixed {name}, e.g. azure/whisper, or "
                "litellm_provider in the config"
            )

    def _request_service(self, model: str, kwargs: dict[str, Any]) -> str:
        """The service LiteLLM sends an audio or embedding request to."""
        if kwargs.get("custom_llm_provider"):
            # LiteLLM routes by a service named with the call, whatever the model.
            return str(kwargs["custom_llm_provider"])
        named = self._service(model) if "/" in model or self.litellm_provider else ""
        address = self._config.get("base_url")
        if named and address:
            return named
        # LiteLLM picks the service of a plain embedding model, by its name or the
        # address, and sends some azure/ names to OpenAI when it has no address.
        try:
            return litellm.get_llm_provider(
                model,
                custom_llm_provider=None if "/" in model else self.litellm_provider,
                api_base=address,
            )[1]
        except Exception:
            return named

    def _shares_chat_service(self, service: str) -> bool:
        """Whether the config's key and address, the chat model's, serve ``service`` too."""
        chat = self._service(self.model)
        if self._config.get("base_url"):
            # A LiteLLM proxy serves every model at its address.
            if chat == "litellm_proxy" or {chat, service} <= _AZURE_SERVICES:
                return True
        return _SAME_SERVICE.get(service, service) == _SAME_SERVICE.get(chat, chat)

    def _own_service_options(self, model: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        """The options for an audio or embedding request, with only its own
        service's settings.

        The config's key and address belong to the chat model's service. A model
        on another service gets neither, and LiteLLM reads that service's own from
        the environment. Vertex settings go to every Vertex request, so its region
        holds, and to no other, where LiteLLM would put them in the request body.
        A value passed with the call is the caller's choice and stays. A named Vertex
        location is used as given or refused, as for chat.
        """
        options = self._options(kwargs, chat=False)
        if options.get("base_url") is not None:
            # LiteLLM reads api_base first, so the config's would win over the call's.
            kwargs = {"api_base": options.pop("base_url"), **kwargs}
            options["api_base"] = kwargs["api_base"]
        service = self._request_service(model, kwargs)
        same_service = self._shares_chat_service(service)
        for key in _SERVICE_CREDENTIALS:
            if key in kwargs:
                continue
            if key in _VERTEX_SETTINGS:
                if service not in _VERTEX_SERVICES:
                    options.pop(key, None)
            elif not same_service:
                options.pop(key, None)
        if "/" not in model and self.litellm_provider:
            options.setdefault("custom_llm_provider", self.litellm_provider)
        if service in _VERTEX_SERVICES and options.get("vertex_location"):
            _check_vertex_location(model, str(options["vertex_location"]))
        return options

    def _audio_options(self, model: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        """The options of an audio call without the unset ones. ``max_retries`` counts
        gaik's retries, as in the config."""
        options = self._own_service_options(
            model, {key: value for key, value in kwargs.items() if value is not None}
        )
        if "max_retries" in options:
            options["num_retries"] = options.pop("max_retries")
        return options

    def transcribe(self, file: Any, **kwargs: Any) -> Transcript:
        """``file`` (an open audio file, or its name and the file) transcribed by
        ``litellm.transcription``.

        The model is ``model`` or the config's ``transcription_model``; ``language``,
        ``prompt`` and ``response_format`` (``json``, ``srt``, ...) pass on when set.
        gaik retries as for chat, rewinding the file before each try. A stream that
        cannot be rewound is sent once.
        """
        model = kwargs.pop("model", None) or self._config.get("transcription_model")
        if not model:
            raise ValueError("LiteLLM transcription requires a transcription_model")
        self._check_audio_model(str(model), "transcription_model", kwargs)
        options = self._audio_options(str(model), kwargs)
        stream = file[1] if isinstance(file, tuple) else file
        start = None
        if hasattr(stream, "read"):
            if stream.seekable():
                start = stream.tell()
            else:
                options["num_retries"] = 0

        def call(**request: Any) -> Any:
            if start is not None:
                stream.seek(start)
            # The SDK underneath retries on its own unless told not to. LiteLLM's Azure
            # client does not take the setting, so there each try may send three times.
            return litellm.transcription(**request, max_retries=0)

        response = _send(call, {**options, "model": model, "file": file})
        return Transcript(
            text=response.text or "", model=str(model), provider=self.provider, raw=response
        )

    def speech(self, text: str, **kwargs: Any) -> bytes:
        """The audio ``litellm.speech`` makes of ``text``.

        The model is ``model`` or the config's ``speech_model``; ``voice`` is
        required, and ``response_format`` (``mp3`` by default), ``speed`` and
        ``instructions`` pass on when set.
        """
        model = kwargs.pop("model", None) or self._config.get("speech_model")
        if not model:
            raise ValueError("LiteLLM speech requires a speech_model")
        self._check_audio_model(str(model), "speech_model", kwargs)
        if not kwargs.get("voice"):
            raise ValueError("LiteLLM speech requires a voice")
        options = self._audio_options(str(model), kwargs)
        options.setdefault("response_format", "mp3")

        def call(**request: Any) -> Any:
            return litellm.speech(**request, max_retries=0)

        response = _send(call, {**options, "model": model, "input": text})
        return response.content

    def embed(self, texts: list[str], **kwargs: Any) -> list[list[float]]:
        model = kwargs.pop("model", self.embedding_model)
        if not model:
            raise ValueError("LiteLLM embeddings require an explicit embedding_model")
        options = self._own_service_options(str(model), kwargs)
        response = _send(litellm.embedding, {**options, "model": model, "input": texts})
        record_response(response)
        return [item["embedding"] for item in sorted(response.data, key=lambda item: item["index"])]
