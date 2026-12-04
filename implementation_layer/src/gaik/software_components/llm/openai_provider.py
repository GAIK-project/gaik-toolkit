"""OpenAI / Azure OpenAI adapter for the multi-provider interface."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel

from gaik.observability.tracing import record_request, record_response
from gaik.software_components.config import create_openai_client
from gaik.software_components.llm.base import ChatMessage, ChatResponse, UsageCounter
from gaik.software_components.llm.blocked import (
    blocked_request_error,
    check_openai_choice,
    close_stream,
)
from gaik.software_components.llm.parameters import normalize_chat_kwargs
from gaik.software_components.llm.providers import Provider, resolve_provider


def _usage(completion) -> dict[str, int]:
    # Top-level counts only, as ChatResponse.usage declares; the dump also holds
    # nested *_tokens_details dicts or None.
    if not completion.usage:
        return {}
    return {k: v for k, v in completion.usage.model_dump().items() if isinstance(v, int)}


class OpenAIProvider:
    def __init__(self, config: dict):
        self.provider = resolve_provider(config=config)
        self.model = config["model"]
        self.transcription_model = config.get("transcription_model")
        default_embedding = (
            "text-embedding-3-small"
            if self.provider in {Provider.OPENAI.value, Provider.AZURE.value}
            else ""
        )
        self.embedding_model = config.get("embedding_model", default_embedding)
        self._config = {**config, "provider": self.provider}
        self.raw = self._build_client(self._config)
        self.usage = UsageCounter()

    @staticmethod
    def _build_client(config: dict):
        return create_openai_client(config)

    def _send(self, create: Any, model: str, **params: Any) -> Any:
        """``create(**params)``, with a content-filter refusal raised as
        ContentBlockedError."""
        try:
            return create(model=model, **params)
        except Exception as error:
            blocked = blocked_request_error(error, provider=self.provider, model=model)
            if blocked is not None:
                raise blocked from error
            raise

    def chat(self, messages: list[ChatMessage], **kwargs: Any) -> ChatResponse:
        model = kwargs.pop("model", self.model)
        kwargs = normalize_chat_kwargs(model, kwargs, config=self._config)
        record_request(kwargs)
        completion = self._send(
            self.raw.chat.completions.create, model, messages=messages, **kwargs
        )
        usage = _usage(completion)
        self.usage.add(usage)
        record_response(completion)
        check_openai_choice(completion.choices[0], provider=self.provider, model=model)
        choice = completion.choices[0].message
        return ChatResponse(
            text=choice.content or "",
            model=completion.model,
            provider=self.provider,
            raw=completion,
            usage=usage,
        )

    def chat_parsed(
        self,
        messages: list[ChatMessage],
        response_format: type[BaseModel],
        **kwargs: Any,
    ) -> BaseModel:
        model = kwargs.pop("model", self.model)
        kwargs = normalize_chat_kwargs(model, kwargs, config=self._config)
        record_request(kwargs)
        completion = self._send(
            self.raw.beta.chat.completions.parse,
            model,
            messages=messages,
            response_format=response_format,
            **kwargs,
        )
        self.usage.add(_usage(completion))
        record_response(completion)
        check_openai_choice(completion.choices[0], provider=self.provider, model=model)
        parsed = completion.choices[0].message.parsed
        if parsed is None:
            raise ValueError("OpenAI parse() returned None — check the model/schema.")
        return parsed

    def chat_stream(self, messages: list[ChatMessage], **kwargs: Any) -> Iterator[str]:
        model = kwargs.pop("model", self.model)
        kwargs = normalize_chat_kwargs(model, kwargs, config=self._config)
        stream = self._send(
            self.raw.chat.completions.create, model, messages=messages, stream=True, **kwargs
        )
        try:
            for chunk in stream:
                if not chunk.choices:
                    continue
                check_openai_choice(chunk.choices[0], provider=self.provider, model=model)
                delta = chunk.choices[0].delta
                if delta and delta.content:
                    yield delta.content
        finally:
            # Also when a filtered chunk or the caller stops it early: the HTTP
            # response is released, as when the stream runs to its end.
            close_stream(stream)

    def embed(self, texts: list[str], **kwargs: Any) -> list[list[float]]:
        model = kwargs.pop("model", self.embedding_model)
        if not model:
            raise ValueError(
                f"Provider {self.provider!r} requires an explicit embedding_model "
                "supported by the endpoint, or embed(..., model=...)."
            )
        response = self.raw.embeddings.create(model=model, input=texts, **kwargs)
        record_response(response)
        return [item.embedding for item in sorted(response.data, key=lambda item: item.index)]
