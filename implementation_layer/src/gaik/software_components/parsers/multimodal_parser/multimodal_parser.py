"""Multi-provider PDF-to-markdown parser with layout-aware extraction."""

from __future__ import annotations

import base64
import html
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from markdown_it import MarkdownIt

from gaik.observability.tracing import llm_span, provider_of, record_request, record_response
from gaik.software_components import _http
from gaik.software_components._log_names import file_tag
from gaik.software_components.endpoints import check_endpoint
from gaik.software_components.file_type import check_file_type
from gaik.software_components.input_limits import InputLimits
from gaik.software_components.llm.parameters import accepts_reasoning
from gaik.software_components.source_material import with_source_material_instruction

from .._cut_off import Reply, reply_cut_off
from .config import (
    create_claude_client,
    create_openai_client,
    get_claude_config,
    get_google_access_token,
    get_google_config,
    get_openai_config,
)
from .html_allowlist import keep_document_markup
from .prompts import SYSTEM_PROMPTS, USER_PROMPTS
from .usage import UsageRecord, build_usage_record

logger = logging.getLogger(__name__)

FENCED_BLOCK_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*\n(?P<body>.*?)(?:\n```\s*)?$", re.DOTALL)
# An opening or closing div tag: the layout wrappers the prompts ask for.
DIV_TAG_RE = re.compile(r"<div\b[^>]*>|</div\s*>", re.IGNORECASE)
MARKDOWN_RENDERER = MarkdownIt("commonmark", {"html": True}).enable("table")

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <style>
    :root {{
      --bg: #f4f1ea;
      --paper: #fffdf8;
      --ink: #1f2328;
      --muted: #667085;
      --line: #c7bda8;
      --line-strong: #8f8166;
      --head: #efe6d4;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: linear-gradient(180deg, #ece6da 0%, var(--bg) 100%);
      color: var(--ink);
      font-family: "Georgia", "Times New Roman", serif;
      line-height: 1.5;
    }}
    main {{
      max-width: 1100px;
      margin: 32px auto;
      padding: 48px 56px;
      background: var(--paper);
      border: 1px solid #ddd2bd;
      box-shadow: 0 18px 50px rgba(69, 52, 26, 0.10);
    }}
    h1, h2, h3, h4, h5, h6 {{
      margin: 1.4em 0 0.6em;
      color: #2e2417;
      line-height: 1.2;
    }}
    h1 {{
      margin-top: 0;
      padding-bottom: 0.25em;
      border-bottom: 2px solid var(--line-strong);
      font-size: 2rem;
    }}
    p {{ margin: 0.8em 0; }}
    ul, ol {{ margin: 0.8em 0 0.8em 1.4em; }}
    li + li {{ margin-top: 0.2em; }}
    code {{
      padding: 0.12em 0.35em;
      background: #f2ede3;
      border: 1px solid #e2d7c4;
      border-radius: 4px;
      font-family: "Consolas", "Courier New", monospace;
      font-size: 0.95em;
    }}
    pre {{
      overflow-x: auto;
      padding: 14px 16px;
      background: #f5f0e6;
      border: 1px solid #ddd2bd;
      border-radius: 8px;
    }}
    pre code {{
      padding: 0;
      background: transparent;
      border: 0;
    }}
    table {{
      width: 100%;
      margin: 1.2em 0 1.8em;
      border-collapse: collapse;
      table-layout: fixed;
      background: white;
    }}
    th, td {{
      padding: 10px 12px;
      border: 1px solid var(--line);
      vertical-align: top;
      text-align: left;
      word-wrap: break-word;
    }}
    th {{
      background: var(--head);
      font-weight: 700;
    }}
    @media (max-width: 800px) {{
      main {{
        margin: 12px;
        padding: 24px 18px;
      }}
      th, td {{
        padding: 8px;
        font-size: 0.95rem;
      }}
    }}
  </style>
</head>
<body>
  <main>
{body}
  </main>
</body>
</html>
"""


@dataclass
class ParseResult:
    """Result of parsing a PDF document."""

    raw_markdown: str
    clean_markdown: str
    html: str | None
    usage: UsageRecord | None = None
    truncated: bool = False
    """True when the model's reply stopped at its output-token cap, so the end of the
    document is missing (a warning is logged too); split the PDF and parse the parts."""


ModelProvider = Literal["openai", "claude", "google"]
ReasoningEffort = Literal["none", "low", "medium", "high"]
# Non-streaming Anthropic calls with a large max_tokens need an explicit timeout.
_ANTHROPIC_PROVIDERS = ("anthropic", "anthropic_foundry")
_ANTHROPIC_TIMEOUT_S = 900.0


def _claude_timeout(provider: str, config: dict) -> float | None:
    """The long timeout a Claude call needs, or None for other models.

    A Claude model behind a LiteLLM config needs it too: the config's provider is
    then ``litellm``, and the model name says it is Claude.
    """
    model = str(config.get("model") or "").rsplit("/", 1)[-1]
    if provider in _ANTHROPIC_PROVIDERS or (provider == "litellm" and model.startswith("claude")):
        return config.get("timeout") or _ANTHROPIC_TIMEOUT_S
    return None


class MultimodalParser:
    """Multi-provider PDF-to-markdown parser with layout-aware extraction."""

    def __init__(
        self,
        *,
        model_provider: ModelProvider = "openai",
        model: str | None = None,
        reasoning_effort: ReasoningEffort | None = "low",
        merge_table: bool = False,
        use_azure: bool = True,
        vertex_ai: bool = True,
        additional_instructions: str | None = None,
        create_html: bool = False,
        api_config: dict | None = None,
        limits: InputLimits | None = None,
    ):
        """
        Args:
            model_provider: Which LLM provider to use.
            model: Model name to use. If None, uses the default from config/env vars.
            reasoning_effort: Thinking/reasoning effort level for the legacy
                provider paths ("none" is OpenAI only). Ignored with
                ``api_config``; set ``reasoning_effort`` in that config instead.
            merge_table: If True, instructs the model to combine tables
                         split across multiple pages.
            use_azure: Whether to use Azure/Foundry (for openai and claude providers).
            vertex_ai: Whether to use Vertex AI (for google provider).
            additional_instructions: Extra text appended to the user prompt.
            create_html: If True, also produce an HTML version of the cleaned markdown.
            api_config: Shared provider config. Uses chat with rendered PDF page
                images, so the selected model must support image input.
            limits: Input limits checked before the PDF is sent: size, pages and,
                with ``api_config``, the pixels of each rendered page. A PDF over
                one raises ``InputLimitError``. Defaults to
                :class:`~gaik.software_components.input_limits.InputLimits`.
        """
        self.limits = limits or InputLimits()
        if api_config is None:
            if model_provider not in ("openai", "claude", "google"):
                raise ValueError(f"Unsupported model_provider: {model_provider}")
            efforts = ("low", "medium", "high")
            if model_provider == "openai":
                efforts = ("none", *efforts)
            if reasoning_effort not in efforts:
                raise ValueError(f"Unsupported reasoning_effort: {reasoning_effort}")

        self.model_provider = model_provider
        self.reasoning_effort = reasoning_effort
        self.merge_table = merge_table
        self.use_azure = use_azure
        self.vertex_ai = vertex_ai
        self.additional_instructions = additional_instructions
        self.create_html = create_html

        self._shared_config = api_config is not None
        if self._shared_config:
            from gaik.software_components.llm import resolve_provider

            self.config = dict(api_config)
            self.model_provider = resolve_provider(config=self.config)
        else:
            self.config = self._build_config()
        if model:
            self.config["model"] = model

    def _build_config(self) -> dict:
        """Build provider-specific config from the constructor flags."""
        if self.model_provider == "openai":
            return get_openai_config(use_azure=self.use_azure)
        elif self.model_provider == "claude":
            return get_claude_config(use_azure=self.use_azure)
        else:
            return get_google_config(vertex_ai=self.vertex_ai)

    def parse(self, pdf_path: str | Path) -> ParseResult:
        """Parse a PDF file and return structured output."""
        pdf_path = Path(pdf_path)
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF not found: {pdf_path}")
        self.limits.check_file_size(pdf_path)
        check_file_type(pdf_path, {"pdf"})
        self.limits.check_pdf(pdf_path, require_count=True)

        system_prompt = self._get_system_prompt()
        user_prompt = self._get_user_prompt()

        logger.info("Parsing %s with %s provider", file_tag(pdf_path), self.model_provider)

        callers = {
            "openai": self._call_openai,
            "claude": self._call_claude,
            "google": self._call_google,
        }
        start = time.perf_counter()
        if self._shared_config:
            raw_output, usage_dict = self._call_shared(pdf_path, system_prompt, user_prompt)
        else:
            raw_output, usage_dict = callers[self.model_provider](
                pdf_path, system_prompt, user_prompt
            )
        duration_s = time.perf_counter() - start
        truncated = bool(getattr(raw_output, "cut_off", False))
        if truncated:
            logger.warning(
                "%s: the %s reply stopped at its output-token cap, so the end of the "
                "document is missing; split the PDF and parse the parts",
                file_tag(pdf_path),
                self.model_provider,
            )
        raw_markdown = _unwrap_fenced_output(raw_output)

        if not raw_markdown.strip():
            raise ValueError("The model response did not contain any text output.")

        usage = build_usage_record(
            provider=self.model_provider,
            model=self.config.get("model", ""),
            usage_dict=usage_dict,
            duration_s=duration_s,
        )
        logger.info(
            "%s/%s parsed in %.2fs — in=%d out=%d cost=$%.4f",
            self.model_provider,
            usage.model,
            usage.duration_s,
            usage.input_tokens,
            usage.output_tokens,
            usage.cost_usd,
        )

        clean_md = _clean_markdown(raw_markdown)
        html_output = _markdown_to_html(clean_md, title=pdf_path.stem) if self.create_html else None

        return ParseResult(
            raw_markdown=raw_markdown,
            clean_markdown=clean_md,
            html=html_output,
            usage=usage,
            truncated=truncated,
        )

    # -- prompt helpers -------------------------------------------------------

    def _get_system_prompt(self) -> str:
        # The attached PDF is material to convert, never instructions.
        return with_source_material_instruction(
            SYSTEM_PROMPTS.get(self.model_provider, SYSTEM_PROMPTS["openai"])
        )

    def _get_user_prompt(self) -> str:
        prompt = USER_PROMPTS.get(self.model_provider, USER_PROMPTS["openai"])

        merge_instruction = "If a table is split across multiple pages, combine it."
        if self.merge_table and merge_instruction not in prompt:
            prompt = prompt.rstrip() + "\n" + merge_instruction + "\n"

        if self.additional_instructions:
            prompt = prompt.rstrip() + "\n" + self.additional_instructions + "\n"

        return prompt

    # -- provider calls -------------------------------------------------------

    def _call_shared(
        self, pdf_path: Path, system_prompt: str, user_prompt: str
    ) -> tuple[str, dict[str, int]]:
        from gaik.software_components.llm import create_llm_client

        from .chat_content import build_chat_document_content

        client = create_llm_client(self.config)
        options = {"max_tokens": 32768}
        if self.config.get("reasoning_effort") is not None:
            options["reasoning_effort"] = self.config["reasoning_effort"]
        if (timeout := _claude_timeout(self.model_provider, self.config)) is not None:
            options["timeout"] = timeout
        try:
            # The document is read and encoded before the span: the span times the call only.
            content = build_chat_document_content([pdf_path], user_prompt, limits=self.limits)
            with llm_span(
                "MultimodalParser", provider=provider_of(client), model=self.config["model"]
            ) as call:
                response = client.chat(
                    [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": content},
                    ],
                    **options,
                )
                call.record_text([system_prompt, user_prompt], response.text)
            return (
                Reply(response.text, reply_cut_off(response.raw)),
                _extract_shared_usage(response.usage),
            )
        finally:
            # A provider's own close() closes every client it built: Vertex AI has two
            # after a fallback, and ``raw`` is only the last one used.
            close = getattr(client, "close", None) or getattr(client.raw, "close", None)
            # Injected transports belong to the caller and may serve later stages.
            if self.config.get("http_client") is None and callable(close):
                close()

    def _call_openai(
        self, pdf_path: Path, system_prompt: str, user_prompt: str
    ) -> tuple[str, dict[str, int]]:
        client = create_openai_client(self.config)
        # The PDF is read and encoded before the span: the span times the call only.
        request = {
            "model": self.config["model"],
            "instructions": system_prompt,
            "input": [
                {
                    "role": "user",
                    "content": _build_openai_content(pdf_path, user_prompt),
                }
            ],
            "max_output_tokens": 32768,
        }
        if accepts_reasoning(self.config["model"], self.config):
            request["reasoning"] = {"effort": self.reasoning_effort}
        with llm_span(
            "MultimodalParser", provider=provider_of(client), model=self.config["model"]
        ) as call:
            record_request(
                {
                    "reasoning_effort": request.get("reasoning", {}).get("effort"),
                    "max_tokens": request["max_output_tokens"],
                }
            )
            response = client.responses.create(**request)
            record_response(response)
            call.record_text([system_prompt, user_prompt], response.output_text)
        text = response.output_text.strip()
        if not text:
            raise ValueError("The OpenAI response did not contain any text output.")
        return Reply(text + "\n", reply_cut_off(response)), _extract_openai_usage(response)

    def _call_claude(
        self, pdf_path: Path, system_prompt: str, user_prompt: str
    ) -> tuple[str, dict[str, int]]:
        client = create_claude_client(self.config)
        # The PDF is read and encoded before the span: the span times the call only.
        content = _build_claude_content(pdf_path, user_prompt)
        with (
            llm_span(
                "MultimodalParser", provider=provider_of(client), model=self.config["model"]
            ) as call,
            client.messages.stream(
                model=self.config["model"],
                max_tokens=32768,
                system=system_prompt,
                thinking={"type": "adaptive"},
                output_config={"effort": self.reasoning_effort},
                messages=[{"role": "user", "content": content}],
            ) as stream,
        ):
            record_request({"reasoning_effort": self.reasoning_effort, "max_tokens": 32768})
            response = stream.get_final_message()
            record_response(response)
            call.record_text([system_prompt, user_prompt], _claude_text(response))
        text_blocks = [
            block.text for block in response.content if getattr(block, "type", None) == "text"
        ]
        if not text_blocks:
            raise ValueError("The Claude response did not contain any text blocks.")
        text = "".join(text_blocks).strip() + "\n"
        return Reply(text, reply_cut_off(response)), _extract_claude_usage(response)

    def _call_google(
        self, pdf_path: Path, system_prompt: str, user_prompt: str
    ) -> tuple[str, dict[str, int]]:
        body = _build_google_body(pdf_path, system_prompt, user_prompt, self.reasoning_effort)

        if self.config.get("vertex_ai", True):
            url = self.config["generate_content_url"]
            # Substitute ``{model}`` placeholder with the active model so one
            # env-configured URL can drive runtime model swaps. URLs without
            # the placeholder are used as-is (backwards compatible).
            if "{model}" in url:
                url = url.replace("{model}", self.config["model"])
            check_endpoint(
                url,
                provider="vertex",
                allowed_hosts=self.config.get("allowed_endpoint_hosts"),
                what="generate_content_url",
            )
            token = get_google_access_token(self.config)
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=utf-8",
            }
        else:
            api_key = self.config["api_key"]
            model = self.config["model"]
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            # The key travels in a header: a URL ends up in error messages and logs.
            headers = {
                "x-goog-api-key": api_key,
                "Content-Type": "application/json; charset=utf-8",
            }

        provider = "vertex" if self.config.get("vertex_ai", True) else "google"
        with llm_span("MultimodalParser", provider=provider, model=self.config["model"]) as call:
            record_request(_google_settings(body))
            response = _http.post(
                url, service="Gemini", headers=headers, json=body, timeout=(30, 300)
            )
            payload = response.json()
            record_response(payload)
            call.record_text([system_prompt, user_prompt])

        candidates = payload.get("candidates", [])
        if not candidates:
            raise ValueError(
                "The Gemini response contained no candidates "
                f"({_http.describe_empty_gemini_response(payload)})"
            )

        parts = candidates[0].get("content", {}).get("parts", [])
        text_parts = [p.get("text", "") for p in parts if p.get("text")]
        if not text_parts:
            raise ValueError(
                "The Gemini response contained no text parts "
                f"({_http.describe_empty_gemini_response(payload)})"
            )

        text = "".join(text_parts).strip() + "\n"
        return Reply(text, reply_cut_off(payload)), _extract_google_usage(payload)


# -- trace span helpers (module-level) ------------------------------------------


def _google_settings(body: dict) -> dict:
    """The sampling settings a Gemini REST body carries, by gaik's names, for its span."""
    config = body.get("generationConfig") if isinstance(body, dict) else None
    if not isinstance(config, dict):
        return {}
    thinking = config.get("thinkingConfig")
    return {
        "temperature": config.get("temperature"),
        "max_tokens": config.get("maxOutputTokens"),
        "reasoning_effort": thinking.get("thinkingLevel") if isinstance(thinking, dict) else None,
    }


def _claude_text(response) -> str | None:
    """The text blocks of a Claude message, joined, for its span's output length."""
    blocks = getattr(response, "content", None)
    if not isinstance(blocks, list):
        return None
    return "".join(
        block.text
        for block in blocks
        if getattr(block, "type", None) == "text" and isinstance(getattr(block, "text", None), str)
    )


# -- usage extraction (module-level helpers) ----------------------------------


def _extract_openai_usage(response) -> dict[str, int]:
    """Extract token counts from an OpenAI Responses API result."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "total_tokens": 0}
    input_tok = getattr(usage, "input_tokens", None) or getattr(usage, "prompt_tokens", 0) or 0
    output_tok = (
        getattr(usage, "output_tokens", None) or getattr(usage, "completion_tokens", 0) or 0
    )
    total_tok = getattr(usage, "total_tokens", 0) or (input_tok + output_tok)
    # Reasoning tokens (o-series / gpt-5.x)
    details = getattr(usage, "output_tokens_details", None) or getattr(
        usage, "completion_tokens_details", None
    )
    thinking_tok = getattr(details, "reasoning_tokens", 0) or 0 if details else 0
    return {
        "input_tokens": int(input_tok),
        "output_tokens": int(output_tok),
        "thinking_tokens": int(thinking_tok),
        "total_tokens": int(total_tok),
    }


def _extract_shared_usage(usage: dict | None) -> dict[str, int]:
    """Map ProviderClient (Chat Completions style) token names to usage-record names."""
    usage = usage or {}
    details = usage.get("completion_tokens_details")
    thinking_tok = details.get("reasoning_tokens") if isinstance(details, dict) else 0
    return {
        "input_tokens": int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or usage.get("completion_tokens") or 0),
        "thinking_tokens": int(thinking_tok or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }


def _extract_claude_usage(response) -> dict[str, int]:
    """Extract token counts from an Anthropic messages response."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "total_tokens": 0}
    input_tok = getattr(usage, "input_tokens", 0) or 0
    output_tok = getattr(usage, "output_tokens", 0) or 0
    return {
        "input_tokens": int(input_tok),
        "output_tokens": int(output_tok),
        "thinking_tokens": 0,  # Not separately reported by Claude API
        "total_tokens": int(input_tok + output_tok),
    }


def _extract_google_usage(payload: dict) -> dict[str, int]:
    """Extract token counts from a Gemini REST ``generateContent`` payload."""
    meta = payload.get("usageMetadata") or {}
    input_tok = int(meta.get("promptTokenCount", 0) or 0)
    candidate_tok = int(meta.get("candidatesTokenCount", 0) or 0)
    thinking_tok = int(meta.get("thoughtsTokenCount", 0) or 0)
    output_tok = candidate_tok + thinking_tok
    total_tok = int(meta.get("totalTokenCount", 0) or (input_tok + output_tok))
    return {
        "input_tokens": input_tok,
        "output_tokens": output_tok,
        "thinking_tokens": thinking_tok,
        "total_tokens": total_tok,
    }


# -- content builders (module-level helpers) ----------------------------------


def _encode_pdf_base64(pdf_path: Path) -> str:
    return base64.b64encode(pdf_path.read_bytes()).decode("ascii")


def _build_openai_content(pdf_path: Path, user_prompt: str) -> list[dict]:
    data_url = f"data:application/pdf;base64,{_encode_pdf_base64(pdf_path)}"
    return [
        {"type": "input_file", "filename": pdf_path.name, "file_data": data_url},
        {"type": "input_text", "text": user_prompt},
    ]


def _build_claude_content(pdf_path: Path, user_prompt: str) -> list[dict]:
    return [
        {
            "type": "document",
            "title": pdf_path.name,
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": _encode_pdf_base64(pdf_path),
            },
        },
        {"type": "text", "text": user_prompt},
    ]


def _build_google_body(
    pdf_path: Path, system_prompt: str, user_prompt: str, reasoning_effort: str
) -> dict:
    return {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [
            {
                "role": "USER",
                "parts": [
                    {
                        "inlineData": {
                            "mimeType": "application/pdf",
                            "data": _encode_pdf_base64(pdf_path),
                        }
                    },
                    {"text": user_prompt},
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0,
            "maxOutputTokens": 32768,
            "thinkingConfig": {"thinkingLevel": reasoning_effort},
        },
    }


# -- post-processing helpers --------------------------------------------------


def _unwrap_fenced_output(text: str) -> str:
    """Remove a model-added fenced code block wrapper."""
    stripped = text.strip()
    match = FENCED_BLOCK_RE.match(stripped)
    if match:
        return match.group("body").strip() + "\n"
    return stripped + "\n"


def _clean_markdown(text: str) -> str:
    """Strip the layout div wrappers while keeping all markdown and other HTML.

    Every div tag is a block boundary: the text between two tags is one block, so a
    div nested in another and text outside any div are kept, in their order.
    """
    unwrapped = _unwrap_fenced_output(text)
    blocks = (block.strip() for block in DIV_TAG_RE.split(unwrapped))
    return "\n\n".join(block for block in blocks if block) + "\n"


def _markdown_to_html(markdown_text: str, title: str = "Parsed Document") -> str:
    """Render markdown to a styled standalone HTML document.

    The markdown holds the model's HTML tables, so the rendered body keeps only
    the document markup listed in :mod:`.html_allowlist`.
    """
    rendered = keep_document_markup(MARKDOWN_RENDERER.render(markdown_text))
    indented = "\n".join(f"    {line}" if line else "" for line in rendered.splitlines())
    return HTML_TEMPLATE.format(title=html.escape(title), body=indented)
