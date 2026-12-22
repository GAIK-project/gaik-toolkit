"""Anthropic Claude adapter (direct API and Foundry).

Pydantic structured output is implemented with Anthropic's tool-use mechanism:
the schema is offered as a single strict tool, forced on the models that accept
that and asked for in the system prompt on the others, and the tool input is
validated back through Pydantic.
"""

from __future__ import annotations

import base64
import logging
import os
from collections.abc import Iterator
from typing import Any

import anthropic
from pydantic import BaseModel, ValidationError

from gaik.observability.tracing import record_request, record_response
from gaik.software_components.endpoints import (
    ANTHROPIC_URL,
    check_endpoint,
    foundry_host,
    log_endpoint,
)
from gaik.software_components.env_file import load_env_file
from gaik.software_components.llm.base import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT_SECONDS,
    ChatMessage,
    ChatResponse,
    UsageCounter,
)
from gaik.software_components.llm.blocked import (
    blocked_request_error,
    check_anthropic_response,
)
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
from gaik.software_components.llm.content import image_data

logger = logging.getLogger(__name__)


def _record_request(params: dict[str, Any]) -> None:
    """Report the request's settings to an open gaik span; effort is in ``output_config``."""
    effort = (params.get("output_config") or {}).get("effort")
    record_request({**params, "reasoning_effort": effort})


def _is_schema_rejection(error: anthropic.BadRequestError) -> bool:
    message = str(getattr(error, "message", error)).lower()
    return "strict" in message or "schema" in message


def _usage(response) -> dict[str, int]:
    if not getattr(response, "usage", None):
        return {}
    return {
        "prompt_tokens": getattr(response.usage, "input_tokens", 0),
        "completion_tokens": getattr(response.usage, "output_tokens", 0),
    }


class AnthropicProvider:
    def __init__(self, config: dict):
        self.provider = config.get("provider", "anthropic")
        self.model = config["model"]
        self.max_tokens = config.get("max_tokens", DEFAULT_MAX_TOKENS)
        self._config = config
        self.raw = self._build_client(config)
        self.usage = UsageCounter()

    @staticmethod
    def _build_client(config: dict):
        load_env_file()
        options = {
            key: config[key]
            for key in ("timeout", "max_retries", "http_client")
            if config.get(key) is not None
        }
        options.setdefault("timeout", DEFAULT_TIMEOUT_SECONDS)
        options.setdefault("max_retries", DEFAULT_MAX_RETRIES)
        if config.get("provider") == "anthropic_foundry":
            log_endpoint("anthropic_foundry", foundry_host(config["resource"]))
            return anthropic.AnthropicFoundry(
                resource=config["resource"],
                api_key=config["api_key"],
                **options,
            )
        base_url = config.get("base_url")
        # Without a base_url the SDK itself reads ANTHROPIC_BASE_URL. Either address
        # receives the key, so both are checked: the variable's host is trusted, but
        # plain http to a public host is logged and a user name or password refused.
        url = base_url or os.getenv("ANTHROPIC_BASE_URL", "").strip() or ANTHROPIC_URL
        host = check_endpoint(
            url,
            provider="anthropic",
            allowed_hosts=config.get("allowed_endpoint_hosts"),
            what="base_url" if base_url else "ANTHROPIC_BASE_URL",
        )
        if base_url:
            options["base_url"] = base_url
        log_endpoint("anthropic", host)
        return anthropic.Anthropic(api_key=config["api_key"], **options)

    @staticmethod
    def _split_system(messages: list[ChatMessage]) -> tuple[str | None, list[ChatMessage]]:
        system_parts = []
        for message in messages:
            if message.get("role") != "system":
                continue
            content = message["content"]
            if isinstance(content, str):
                system_parts.append(content)
            elif isinstance(content, list) and all(
                isinstance(part, dict)
                and part.get("type") == "text"
                and isinstance(part.get("text"), str)
                for part in content
            ):
                system_parts.extend(part["text"] for part in content)
            else:
                raise ValueError("AnthropicProvider system messages require text content")
        rest = []
        for message in messages:
            if message.get("role") == "system":
                continue
            if message.get("role") not in {"user", "assistant"} or message.get("tool_calls"):
                raise ValueError("AnthropicProvider supports user, assistant and system messages")
            content = message["content"]
            if isinstance(content, list):
                parts = []
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "image_url":
                        mime_type, data = image_data(part)
                        parts.append(
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": mime_type,
                                    "data": base64.b64encode(data).decode("ascii"),
                                },
                            }
                        )
                    elif isinstance(part, dict) and part.get("type") == "text":
                        parts.append(part)
                    else:
                        raise ValueError("AnthropicProvider supports text and inline image parts")
                content = parts
            rest.append({"role": message["role"], "content": content})
        system = "\n\n".join(system_parts) if system_parts else None
        return system, rest

    def _options(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        options = dict(kwargs)
        # The Messages API rejects `reasoning_effort`; its equivalent is
        # `output_config.effort`. Map it for models that take effort and drop it
        # for the rest (Haiku 4.5, Sonnet 4.5 and older error on it, a level a
        # model lacks errors too, and "none" is OpenAI's). Dropping it everywhere
        # made a component's thinking setting silently do nothing on Claude.
        effort = options.pop("reasoning_effort", None)
        model = str(options.get("model", self.model))
        if _accepts_effort(model, effort):
            options["output_config"] = {**options.get("output_config", {}), "effort": effort}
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
        return options

    def _blocked(self, error: BaseException, params: dict[str, Any]) -> None:
        """Raise ContentBlockedError for a content-filter refusal of the request
        (Azure Foundry filters Claude too); return for any other error."""
        blocked = blocked_request_error(error, provider=self.provider, model=str(params["model"]))
        if blocked is not None:
            raise blocked from error

    def _create(self, params: dict[str, Any]) -> Any:
        try:
            return self.raw.messages.create(**params)
        except Exception as error:
            self._blocked(error, params)
            raise

    def chat(self, messages: list[ChatMessage], **kwargs: Any) -> ChatResponse:
        kwargs = self._options(kwargs)
        system, rest = self._split_system(messages)
        params: dict[str, Any] = {
            "model": kwargs.pop("model", self.model),
            "max_tokens": kwargs.pop("max_tokens", self.max_tokens),
            "messages": rest,
        }
        if system is not None:
            params["system"] = system
        params.update(kwargs)
        _record_request(params)
        response = self._create(params)
        text_blocks = [b.text for b in response.content if getattr(b, "type", None) == "text"]
        usage = _usage(response)
        self.usage.add(usage)
        record_response(response)
        check_anthropic_response(response, provider=self.provider, model=str(params["model"]))
        return ChatResponse(
            text="".join(text_blocks),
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
        kwargs = self._options(kwargs)
        schema = response_format.model_json_schema()
        tool_name = response_format.__name__
        tool = {
            "name": tool_name,
            "description": (
                response_format.__doc__ or f"Return data matching {tool_name}."
            ).strip(),
            "input_schema": schema,
        }
        system, rest = self._split_system(messages)
        model = kwargs.pop("model", self.model)
        if _is_family(str(model), _STRICT_TOOL_MODELS):
            # Without strict, Claude Sonnet 5 sometimes wraps the arguments in an
            # extra key, and Pydantic rejects the whole response.
            tool["input_schema"] = _strict_schema(schema)
            tool["strict"] = True
        tool_choice: dict[str, Any] = {"type": "tool", "name": tool_name}
        if _is_family(str(model), _NO_FORCED_TOOL_MODELS):
            # These models reject a forced tool, so offer it and ask for it; a
            # reply without the call still raises below.
            tool_choice = {"type": "auto"}
            ask = f"Answer only by calling the {tool_name} tool."
            system = f"{system}\n\n{ask}" if system else ask
        params: dict[str, Any] = {
            "model": model,
            "max_tokens": kwargs.pop("max_tokens", self.max_tokens),
            "messages": rest,
            "tools": [tool],
            "tool_choice": tool_choice,
        }
        if system is not None:
            params["system"] = system
        params.update(kwargs)
        _record_request(params)
        try:
            response = self.raw.messages.create(**params)
        except anthropic.BadRequestError as error:
            self._blocked(error, params)
            # A schema strict mode cannot express (an open dict field, say) is
            # still worth sending as a plain forced tool.
            if "strict" not in tool or not _is_schema_rejection(error):
                raise
            tool.pop("strict")
            tool["input_schema"] = schema
            response = self._create(params)
        self.usage.add(_usage(response))
        record_response(response)
        check_anthropic_response(response, provider=self.provider, model=str(model))
        if getattr(response, "stop_reason", None) == "max_tokens":
            raise ValueError(
                f"Anthropic response for '{tool_name}' was cut off at "
                f"max_tokens={params['max_tokens']}; raise max_tokens or ANTHROPIC_MAX_TOKENS."
            )
        if getattr(response, "stop_reason", None) == "schema_enforcement_failed":
            # Claude 5.6 and later: a 200 whose tool input is missing or unfinished.
            raise ValueError(
                f"Claude could not produce output matching the schema of '{tool_name}'; "
                "allow null for values the source may lack, or raise max_tokens."
            )
        for block in response.content:
            if getattr(block, "type", None) == "tool_use" and block.name == tool_name:
                try:
                    return response_format.model_validate(block.input)
                except ValidationError as error:
                    # The model saw the dropped bounds only as words in the
                    # descriptions, so an answer that breaks only those is fitted.
                    fitted = (
                        _within_dropped_bounds(response_format, error, block.input)
                        if "strict" in tool
                        else None
                    )
                    if fitted is None:
                        raise
                    data, changed = fitted
                    result = response_format.model_validate(data)
                    logger.warning(
                        "Claude's answer for '%s' broke bounds its strict tool schema could "
                        "not hold; fitted to them: %s",
                        tool_name,
                        ", ".join(changed),
                    )
                    return result
        raise ValueError(f"Anthropic response did not return tool_use for '{tool_name}'.")

    def chat_stream(self, messages: list[ChatMessage], **kwargs: Any) -> Iterator[str]:
        kwargs = self._options(kwargs)
        system, rest = self._split_system(messages)
        params: dict[str, Any] = {
            "model": kwargs.pop("model", self.model),
            "max_tokens": kwargs.pop("max_tokens", self.max_tokens),
            "messages": rest,
        }
        if system is not None:
            params["system"] = system
        params.update(kwargs)
        try:
            with self.raw.messages.stream(**params) as stream:
                for text in stream.text_stream:
                    if text:
                        yield text
                check_anthropic_response(
                    stream.get_final_message(), provider=self.provider, model=str(params["model"])
                )
        except Exception as error:
            self._blocked(error, params)
            raise

    def embed(self, texts: list[str], **kwargs: Any) -> list[list[float]]:
        raise NotImplementedError(
            "Anthropic does not provide a native embeddings API. "
            "Anthropic recommends Voyage AI (https://docs.voyageai.com/) for embeddings."
        )
