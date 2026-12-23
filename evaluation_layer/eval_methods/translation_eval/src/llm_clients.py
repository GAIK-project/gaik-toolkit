"""One call function for the three providers used in this evaluation.

The model name picks the provider: ``gpt*`` uses Azure OpenAI, ``claude*`` uses
Claude on Microsoft Foundry and ``gemini*`` uses Vertex AI. Each model runs with
its provider's default reasoning and sampling settings.

Environment variables:
    AZURE_API_KEY, AZURE_ENDPOINT, AZURE_API_VERSION (optional)
    ANTHROPIC_FOUNDRY_API_KEY, ANTHROPIC_FOUNDRY_RESOURCE
    GOOGLE_PROJECT_ID, GOOGLE_CLOUD_LOCATION (optional, default "eu"),
    GOOGLE_SERVICE_ACCOUNT_JSON (path or JSON; otherwise default credentials)
"""

from __future__ import annotations

import json
import os
from functools import cache
from pathlib import Path


def provider_of(model: str) -> str:
    for prefix, provider in (("gpt", "openai"), ("claude", "anthropic"), ("gemini", "google")):
        if model.lower().startswith(prefix):
            return provider
    raise ValueError(f"Unknown model family: {model}")


@cache
def _azure():
    from openai import AzureOpenAI

    return AzureOpenAI(
        api_key=os.environ["AZURE_API_KEY"],
        azure_endpoint=os.environ["AZURE_ENDPOINT"],
        api_version=os.getenv("AZURE_API_VERSION", "2025-03-01-preview"),
        max_retries=6,
        timeout=600,
    )


@cache
def _foundry():
    from anthropic import AnthropicFoundry

    return AnthropicFoundry(
        api_key=os.environ["ANTHROPIC_FOUNDRY_API_KEY"],
        resource=os.environ["ANTHROPIC_FOUNDRY_RESOURCE"],
        max_retries=6,
        timeout=600,
    )


@cache
def _vertex():
    from google import genai
    from google.genai import types

    credentials = None
    account = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if account:
        from google.oauth2 import service_account

        text = account if account.startswith("{") else Path(account).read_text(encoding="utf-8")
        credentials = service_account.Credentials.from_service_account_info(
            json.loads(text), scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
    return genai.Client(
        vertexai=True,
        project=os.environ["GOOGLE_PROJECT_ID"],
        location=os.getenv("GOOGLE_CLOUD_LOCATION", "eu"),
        credentials=credentials,
        http_options=types.HttpOptions(
            timeout=600_000, retry_options=types.HttpRetryOptions(attempts=6)
        ),
    )


def call(model: str, system: str, user: str, schema: dict | None = None) -> str:
    """Return the model's text, or raise if the reply did not finish normally."""
    provider = provider_of(model)
    if provider == "openai":
        extra = {}
        if schema:
            extra["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "result", "strict": True, "schema": schema},
            }
        choice = (
            _azure()
            .chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                **extra,
            )
            .choices[0]
        )
        text, finished = choice.message.content or "", choice.finish_reason == "stop"
    elif provider == "anthropic":
        extra = {}
        if schema:
            extra["output_config"] = {"format": {"type": "json_schema", "schema": schema}}
        with _foundry().messages.stream(
            model=model,
            max_tokens=32000,
            system=system,
            messages=[{"role": "user", "content": user}],
            **extra,
        ) as stream:
            message = stream.get_final_message()
        text = "".join(block.text for block in message.content if block.type == "text")
        finished = message.stop_reason == "end_turn"
    else:
        from google.genai import types

        extra = {}
        if schema:
            extra = {"response_mime_type": "application/json", "response_json_schema": schema}
        # hold the client: an unreferenced genai client closes itself mid-request
        client = _vertex()
        response = client.models.generate_content(
            model=model,
            contents=user,
            config=types.GenerateContentConfig(system_instruction=system, **extra),
        )
        text = response.text or ""
        finished = response.candidates[0].finish_reason.name == "STOP"
    if not finished or not text.strip():
        raise RuntimeError(f"{model} did not return a complete answer")
    return text.strip()
