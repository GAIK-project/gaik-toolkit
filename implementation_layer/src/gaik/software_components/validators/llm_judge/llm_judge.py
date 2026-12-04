"""Multi-provider LLM-as-judge validator for structured-extraction outputs."""

from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
from typing import Any, Literal

from gaik.observability.tracing import llm_span, record_request, record_response
from gaik.software_components.env_file import load_env_file
from gaik.software_components.image_metadata import strip_image_metadata
from gaik.software_components.llm import create_llm_client, get_llm_config, resolve_provider
from gaik.software_components.llm.parameters import normalize_chat_kwargs
from gaik.software_components.source_material import SourceMaterial

from .pricing import compute_judge_cost_usd
from .prompts import (
    TEXT_PAIR_SYSTEM_PROMPT,
    build_hallucination_prompt,
    build_hallucination_system_prompt,
    build_system_prompt,
    build_text_pair_prompt,
    build_user_prompt,
)
from .schema import (
    HallucinationFlag,
    HallucinationReport,
    JudgeUsage,
    Severity,
    TextJudgement,
    ValidationFlag,
    ValidationResult,
    ValidationRubric,
)

logger = logging.getLogger(__name__)

# Guards building a judge's Vertex AI provider (see _vertex_provider).
_VERTEX_PROVIDER_LOCK = threading.Lock()

ModelProvider = Literal["openai", "azure", "anthropic", "google"]

DEFAULT_MODELS: dict[str, str] = {
    "openai": "gpt-6-luna",
    "azure": "gpt-6-luna",
    "anthropic": "claude-haiku-4-5-20251001",
    "google": "gemini-3-flash-preview",
}


class LLMJudge:
    """LLM-as-judge validator.

    Feeds page images plus an extractor's JSON output to a chosen vision-capable
    LLM and asks it to flag fields that don't match the document. Returns a
    structured result so the caller can render UI badges, gate downstream
    confirmations, etc.

    The judge is provider-agnostic but reuses the configuration helpers from
    :mod:`gaik.software_components.parsers.multimodal_parser.config` so consumers
    only need to set up provider env-vars once.

    Scoring modes are controlled per-call via ``rubric.scoring_mode``:

    - ``"severity"`` (default): three-class flagging only (ok/suspect/wrong),
      no integer Likert score. Backward-compatible with v1.
    - ``"likert_1_5"``: integer Likert 1-5 + severity. ~30 % better
      human-correlation than continuous scales (HuggingFace cookbook).
    - ``"additive"``: 1 point per ``rubric.evaluation_aspect`` satisfied.

    Args:
        model_provider: ``"openai"`` | ``"azure"`` | ``"anthropic"`` | ``"google"``.
            Default ``"google"`` (best F1 in our internal judge benchmark).
        model: Model id (or Azure deployment name). Defaults to a
            sensible per-provider value.
        use_azure: Only meaningful when ``model_provider == "openai"`` — switches
            the OpenAI client between standard OpenAI (``False``) and Azure
            OpenAI (``True``).
        use_vertexai: Only meaningful when ``model_provider == "google"`` —
            switches the Google client between Vertex AI (``True``, recommended)
            and Generative Language API (``False``).
        max_tokens: Upper bound on the judge's response length.
        reasoning_effort: Optional ``"low" | "medium" | "high"`` for reasoning
            models (gpt-5.4, gpt-5.5). Ignored for non-reasoning models.
        config: Optional shared provider configuration from ``get_llm_config``.
            Selects the shared client for text and image judging; the configured
            model must support images when calling ``validate``.
    """

    def __init__(
        self,
        model_provider: ModelProvider = "google",
        model: str | None = None,
        use_azure: bool = True,
        use_vertexai: bool = True,
        max_tokens: int = 4096,
        reasoning_effort: str | None = None,
        *,
        config: dict | None = None,
    ) -> None:
        if config is not None:
            self.config = dict(config)
            model_provider = resolve_provider(config=config)
        elif model_provider not in DEFAULT_MODELS:
            self.config = get_llm_config(model_provider)
            model_provider = self.config["provider"]
        else:
            self.config = None
        self.model_provider = model_provider
        self.model = model or (
            self.config["model"] if self.config is not None else DEFAULT_MODELS[model_provider]
        )
        self.use_azure = True if model_provider == "azure" else use_azure
        self.use_vertexai = use_vertexai
        self.max_tokens = max_tokens
        self.reasoning_effort = reasoning_effort
        self._shared_client = None

    # ── Public API ────────────────────────────────────────────────

    def validate(
        self,
        source_pages: list[bytes],
        extracted: list[dict] | dict,
        rubric: ValidationRubric | None = None,
    ) -> ValidationResult:
        """Run one judge pass and return parsed flags + usage.

        Args:
            source_pages: PNG-encoded page images (one entry per page).
            extracted: The extractor's structured output. Free-form JSON;
                the toolkit does not enforce a schema. Lists of items work
                naturally with ``item_index`` flags.
            rubric: Optional rubric. ``rubric.scoring_mode`` selects between
                severity-only, integer Likert, and additive scoring.

        Returns:
            :class:`ValidationResult` with flags, raw text, and usage.
        """
        if not source_pages:
            raise ValueError("source_pages must contain at least one page image")

        rubric = rubric or ValidationRubric()
        # The rubric is the caller's instruction and goes in the system message;
        # the extractor output is judged material and goes in a block.
        system_prompt = build_system_prompt(rubric.scoring_mode, rubric=rubric)
        user_prompt = build_user_prompt(extracted, material=SourceMaterial())

        t0 = time.perf_counter()
        raw_text, input_tokens, output_tokens = self._dispatch(
            source_pages, user_prompt, system_prompt
        )
        duration_s = time.perf_counter() - t0

        flags, judge_error = _judge_flags_and_error(raw_text)
        usage = JudgeUsage(
            provider=self.model_provider,
            model=self.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            duration_s=duration_s,
            cost_usd=compute_judge_cost_usd(self.model, input_tokens, output_tokens),
        )
        return ValidationResult(
            flags=flags, raw_judge_text=raw_text, usage=usage, judge_error=judge_error
        )

    def detect_hallucinations(
        self,
        source_text: str,
        extracted: dict,
        *,
        field_descriptions: dict[str, str] | None = None,
    ) -> HallucinationReport:
        """Identify fields in ``extracted`` whose values are not supported by ``source_text``.

        A schema-agnostic post-extraction scrub for text-input pipelines
        (audio transcripts, parsed documents). The judge inspects the JSON
        as a whole and returns one :class:`HallucinationFlag` per problem
        field — empty fields are never flagged. Designed to replace
        bespoke keyword post-validators (which are tied to a specific
        schema) with one provider call that scales to any field set.

        Args:
            source_text: The grounding text (typically a transcript or
                parsed document body). The model decides hallucination by
                checking whether each extracted value is implied by this
                text.
            extracted: The extractor's output, JSON-serialisable. Empty
                fields are silently skipped — they cannot hallucinate.
            field_descriptions: Optional ``{field_name: description}`` map
                used to teach the judge per-field rules (e.g. "this
                enum defaults to 'turvallisuus' when type is unclear" so
                a documented soft default is not misflagged).

        Returns:
            :class:`HallucinationReport` with the list of flagged fields,
            the raw model response, and per-call usage.

        Raises:
            ValueError: when ``source_text`` is empty (callers should not
                run hallucination detection without a grounding source).
        """
        if not source_text:
            raise ValueError(
                "source_text is empty; cannot detect hallucinations without a "
                "grounding source — short-circuit this case in the caller."
            )

        # Drop empty fields before showing to the judge — they are noise
        # and can only ever be "ok".
        non_empty = {k: v for k, v in extracted.items() if v not in ("", None)}
        if not non_empty:
            usage = JudgeUsage(provider=self.model_provider, model=self.model)
            return HallucinationReport(flags=[], raw_judge_text="", usage=usage)

        user_prompt = build_hallucination_prompt(
            source_text=source_text,
            extracted=non_empty,
            material=SourceMaterial(),
        )
        system_prompt = build_hallucination_system_prompt(field_descriptions)

        t0 = time.perf_counter()
        raw_text, input_tokens, output_tokens = self._dispatch_text(user_prompt, system_prompt)
        duration_s = time.perf_counter() - t0

        flags, judge_error = _hallucination_flags_and_error(raw_text)
        usage = JudgeUsage(
            provider=self.model_provider,
            model=self.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            duration_s=duration_s,
            cost_usd=compute_judge_cost_usd(self.model, input_tokens, output_tokens),
        )
        return HallucinationReport(
            flags=flags, raw_judge_text=raw_text, usage=usage, judge_error=judge_error
        )

    def judge_text_pair(
        self,
        extracted_text: str,
        expected_text: str,
        field_name: str | None = None,
        context: str | None = None,
    ) -> TextJudgement:
        """Judge two short texts for semantic equivalence (no source document).

        Use case: scoring an extractor where free-text fields paraphrase the
        same fact as the hand-annotated ground truth (e.g. Finnish audio
        transcripts where ``"Kärsätrukista puuttui pultti"`` and
        ``"kärsätrukin kärsästä puuttuu pultti"`` mean the same thing). No
        page images are required — pure text-to-text.

        Args:
            extracted_text: The extractor's free-text value (any length).
            expected_text: The reference / ground-truth value.
            field_name: Optional field name to give the judge domain hints
                (e.g. ``"Päivämäärä"``, ``"Tarkkailijan nimi"``).
            context: Optional extra context (e.g. the surrounding transcript).

        Returns:
            :class:`TextJudgement` with ``equivalent`` (bool), ``severity``,
            Likert ``score``, ``reason``, and per-call ``usage``.

        Raises:
            ValueError: when both inputs are empty (caller should not need
                a judge for the trivial both-empty case).
        """
        if not extracted_text and not expected_text:
            raise ValueError(
                "Both extracted_text and expected_text are empty; "
                "callers should short-circuit this case before invoking the judge."
            )

        user_prompt = build_text_pair_prompt(
            extracted_text=extracted_text,
            expected_text=expected_text,
            field_name=field_name,
            context=context,
            material=SourceMaterial(),
        )

        t0 = time.perf_counter()
        raw_text, input_tokens, output_tokens = self._dispatch_text(
            user_prompt, TEXT_PAIR_SYSTEM_PROMPT
        )
        duration_s = time.perf_counter() - t0

        equivalent, severity, score, reason = parse_text_judgement(raw_text)
        usage = JudgeUsage(
            provider=self.model_provider,
            model=self.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            duration_s=duration_s,
            cost_usd=compute_judge_cost_usd(self.model, input_tokens, output_tokens),
        )
        return TextJudgement(
            equivalent=equivalent,
            severity=severity,
            score=score,
            reason=reason,
            usage=usage,
        )

    # ── Provider callers ──────────────────────────────────────────

    def _dispatch(
        self,
        source_pages: list[bytes],
        user_prompt: str,
        system_prompt: str,
    ) -> tuple[str, int, int]:
        """Route to the right ``_call_*`` for ``self.model_provider``."""
        # Every path sends the pages without the text their files carry besides
        # the pixels (image_metadata): a caller may pass a photo or a scan.
        source_pages = [strip_image_metadata(page, strict=True)[0] for page in source_pages]
        with llm_span("LLMJudge", provider=self._span_provider(), model=self.model) as call:
            if self.config is not None:
                result = self._call_shared(user_prompt, system_prompt, source_pages)
            else:
                provider_call = {
                    "openai": self._call_openai,
                    "azure": self._call_openai,
                    "anthropic": self._call_anthropic,
                    "google": self._call_google,
                }[self.model_provider]
                result = provider_call(source_pages, user_prompt, system_prompt)
            call.record_text([system_prompt, user_prompt], _answer_of(result))
        return result

    def _dispatch_text(
        self,
        user_prompt: str,
        system_prompt: str,
    ) -> tuple[str, int, int]:
        """Route a text-only call (no source images) to the right provider."""
        return self._dispatch([], user_prompt, system_prompt)

    def _span_provider(self) -> str:
        """gaik's provider name for this judge's calls, for its trace spans."""
        if self.config is None and self.model_provider == "openai" and self.use_azure:
            return "azure"
        if self.config is None and self.model_provider == "google" and self.use_vertexai:
            return "vertex"
        return str(self.model_provider)

    def _call_shared(
        self,
        user_prompt: str,
        system_prompt: str,
        source_pages: list[bytes] | None = None,
    ) -> tuple[str, int, int]:
        if self._shared_client is None:
            self._shared_client = create_llm_client({**self.config, "model": self.model})
        content: str | list[dict] = user_prompt
        if source_pages:
            content = [{"type": "text", "text": user_prompt}]
            content.extend(
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/png;base64,{base64.b64encode(page).decode()}"
                    },
                }
                for page in source_pages
            )
        options: dict[str, Any] = {"max_tokens": self.max_tokens}
        effort = self.reasoning_effort or self.config.get("reasoning_effort")
        if effort is not None:
            options["reasoning_effort"] = effort
        response = self._shared_client.chat(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content},
            ],
            model=self.model,
            **options,
        )
        return (
            response.text,
            response.usage.get("prompt_tokens", response.usage.get("input_tokens", 0)) or 0,
            response.usage.get("completion_tokens", response.usage.get("output_tokens", 0)) or 0,
        )

    def _call_openai(
        self,
        source_pages: list[bytes],
        user_prompt: str,
        system_prompt: str,
    ) -> tuple[str, int, int]:
        # Use the multimodal_parser config helpers — single source of truth
        # for env-var parsing across the toolkit.
        from gaik.software_components.parsers.multimodal_parser.config import (
            create_openai_client,
            get_openai_config,
        )

        config = get_openai_config(use_azure=self.use_azure)
        client = create_openai_client(config)

        image_parts = [
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/png;base64,{base64.b64encode(p).decode()}",
                },
            }
            for p in source_pages
        ]
        # Without pages the prompt goes as plain text, as a text-only call.
        content: str | list[dict] = user_prompt
        if image_parts:
            content = [{"type": "text", "text": user_prompt}, *image_parts]
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content},
        ]
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_completion_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
        }
        if self.reasoning_effort:
            kwargs["reasoning_effort"] = self.reasoning_effort

        request = normalize_chat_kwargs(self.model, kwargs, config=config)
        record_request(request)
        resp = client.chat.completions.create(**request)
        record_response(resp)
        text = resp.choices[0].message.content or ""
        usage = resp.usage
        return (
            text,
            getattr(usage, "prompt_tokens", 0) or 0,
            getattr(usage, "completion_tokens", 0) or 0,
        )

    def _call_anthropic(
        self,
        source_pages: list[bytes],
        user_prompt: str,
        system_prompt: str,
    ) -> tuple[str, int, int]:
        # Reuse the toolkit's existing claude client (Foundry on Azure or direct API).
        from gaik.software_components.parsers.multimodal_parser.config import (
            create_claude_client,
            get_claude_config,
        )

        config = get_claude_config(use_azure=self.use_azure)
        client = create_claude_client(config)
        image_parts = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": base64.b64encode(p).decode(),
                },
            }
            for p in source_pages
        ]
        content: str | list[dict] = user_prompt
        if image_parts:
            content = [*image_parts, {"type": "text", "text": user_prompt}]
        record_request({"max_tokens": self.max_tokens})
        resp = client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system_prompt,
            messages=[{"role": "user", "content": content}],
        )
        record_response(resp)
        text = "".join(block.text for block in resp.content if getattr(block, "type", "") == "text")
        return text, resp.usage.input_tokens, resp.usage.output_tokens

    def _call_google(
        self,
        source_pages: list[bytes],
        user_prompt: str,
        system_prompt: str,
    ) -> tuple[str, int, int]:
        load_env_file()
        from google import genai
        from google.genai import types

        from gaik.software_components.llm.base import DEFAULT_MAX_RETRIES, DEFAULT_TIMEOUT_SECONDS

        # The SDK waits without a limit unless it is given one.
        limited = types.HttpOptions(
            timeout=int(DEFAULT_TIMEOUT_SECONDS * 1000),
            retry_options=types.HttpRetryOptions(attempts=DEFAULT_MAX_RETRIES + 1),
        )
        if self.use_vertexai:
            return _call_vertex(self, source_pages, user_prompt, system_prompt)
        else:
            api_key = os.environ.get("GOOGLE_GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
            if not api_key:
                raise RuntimeError(
                    "No Google credentials. Set GOOGLE_VERTEXAI_PROJECT (+ "
                    "GOOGLE_APPLICATION_CREDENTIALS) and use_vertexai=True, "
                    "or set GOOGLE_GEMINI_API_KEY."
                )
            client = genai.Client(api_key=api_key, http_options=limited)

        parts: list[Any] = [user_prompt]
        for page in source_pages:
            parts.append(types.Part.from_bytes(data=page, mime_type="image/png"))

        def generate(with_client):
            return with_client.models.generate_content(
                model=self.model,
                contents=parts,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    response_mime_type="application/json",
                    max_output_tokens=self.max_tokens,
                ),
            )

        record_request({"max_tokens": self.max_tokens})
        resp = generate(client)
        record_response(resp)
        # The provider's count, which holds the thinking tokens Gemini bills as output.
        from gaik.software_components.llm.google_provider import _usage as google_usage

        usage = google_usage(resp)
        return (
            resp.text or "",
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
        )


def _vertex_provider(judge: Any) -> Any:
    """The judge's :class:`GoogleProvider` for the current Vertex AI settings.

    The EU multi-region unless ``GOOGLE_VERTEXAI_LOCATION`` is set. Requests stay
    there unless ``GOOGLE_CLOUD_LOCATION_FALLBACK`` names a fallback location.
    The provider is built once per project and location and kept on the judge, so
    its clients are not built again for each call; what the EU was found not to
    serve is shared by every provider in the process. Threads that share a judge
    get the one provider published under a lock; it is built outside the lock, so
    building one (which may load credentials) does not hold up other judges, and
    a thread that loses the race closes the one it built. A provider replaced
    after the settings changed is not closed, since another thread may still be
    using it; it is collected once unused.
    """
    from gaik.software_components.llm.google_provider import GoogleProvider

    settings = (
        os.environ["GOOGLE_VERTEXAI_PROJECT"],
        os.environ.get("GOOGLE_VERTEXAI_LOCATION") or None,
    )

    def published():
        provider = getattr(judge, "_vertex_provider", None)
        same = provider is not None and getattr(judge, "_vertex_settings", None) == settings
        return provider if same else None

    with _VERTEX_PROVIDER_LOCK:
        provider = published()
    if provider is not None:
        return provider
    built = GoogleProvider(
        {
            "provider": "vertex",
            "project_id": settings[0],
            "location": settings[1],
            "model": judge.model,
            "_location_env": "GOOGLE_VERTEXAI_LOCATION",
        }
    )
    with _VERTEX_PROVIDER_LOCK:
        provider = published()
        if provider is None:
            judge._vertex_provider, judge._vertex_settings = built, settings
            return built
    # Another thread published first; this one was never used.
    built.close()
    return provider


def _call_vertex(
    judge: Any, source_pages: list[bytes], user_prompt: str, system_prompt: str
) -> tuple[str, int, int]:
    """The judge's call on Vertex AI, through its :func:`_vertex_provider`."""
    provider = _vertex_provider(judge)
    content: list[dict] = [{"type": "text", "text": user_prompt}]
    content.extend(
        {
            "type": "image_url",
            "image_url": {"url": f"data:image/png;base64,{base64.b64encode(page).decode()}"},
        }
        for page in source_pages
    )
    response = provider.chat(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content},
        ],
        model=judge.model,
        response_mime_type="application/json",
        max_output_tokens=judge.max_tokens,
    )
    return (
        response.text,
        response.usage.get("prompt_tokens", 0),
        response.usage.get("completion_tokens", 0),
    )


def _answer_of(result: Any) -> str | None:
    """The answer text of a ``_call_*`` result, for its span's length."""
    return result[0] if isinstance(result, tuple) and result else None


def _strip_json_fences(raw_text: str) -> str:
    """Strip stray ```json``` markdown fences from a model response."""
    text = raw_text.strip()
    if text.startswith("```"):
        text = text.lstrip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.rstrip("`").strip()
    return text


def _flag_entries(raw_text: str, what: str) -> tuple[list | None, str | None]:
    """The ``flags`` list of a judge response, or ``(None, reason)`` when there is none.

    The reason gives the size only: the response can quote the judged content.
    """
    text = _strip_json_fences(raw_text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("Could not decode %s response as JSON (%d characters)", what, len(text))
        return None, f"response is not JSON ({len(text)} characters)"
    flags = data.get("flags") if isinstance(data, dict) else data
    if not isinstance(flags, list):
        logger.warning("The %s response has no flags list", what)
        return None, "response has no flags list"
    return flags, None


def parse_judge_flags(raw_text: str) -> list[ValidationFlag]:
    """Parse ``{"flags": [...]}`` JSON into typed :class:`ValidationFlag`\\ s.

    Tolerant of stray markdown fences. Returns an empty list when the response
    is unparseable; :meth:`LLMJudge.validate` reports that case in
    ``ValidationResult.judge_error``, so an empty list here is not a pass.

    Reads both the ``score`` (Likert 1-5) and ``severity`` fields. ``score``
    defaults to 0 when the judge omits it (severity-mode behaviour).
    """
    return _judge_flags_and_error(raw_text)[0]


def _judge_flags_and_error(raw_text: str) -> tuple[list[ValidationFlag], str | None]:
    flags, error = _flag_entries(raw_text, "judge")
    if flags is None:
        return [], error

    parsed: list[ValidationFlag] = []
    unreadable = 0
    for entry in flags:
        if not isinstance(entry, dict):
            unreadable += 1
            continue
        try:
            severity_raw = str(entry.get("severity", "")).lower()
            if severity_raw not in ("ok", "suspect", "wrong"):
                unreadable += 1
                continue
            severity: Severity = severity_raw  # type: ignore[assignment]
            parsed.append(
                ValidationFlag(
                    item_index=int(entry.get("item_index", -1)),
                    field=str(entry.get("field", "")),
                    severity=severity,
                    score=_clamp_score(entry.get("score", 0)),
                    reason=str(entry.get("reason", "")),
                    suggested_value=(
                        str(entry["suggested_value"])
                        if entry.get("suggested_value") is not None
                        else None
                    ),
                )
            )
        except (TypeError, ValueError):
            unreadable += 1
            continue
    return parsed, _unreadable_entries_error(unreadable, len(flags), "judge")


def parse_hallucination_flags(raw_text: str) -> list[HallucinationFlag]:
    """Parse ``{"flags": [...]}`` JSON into typed :class:`HallucinationFlag`\\ s.

    Tolerant of stray markdown fences. Returns an empty list when the
    response is unparseable; :meth:`LLMJudge.detect_hallucinations` reports
    that case in ``HallucinationReport.judge_error``.
    Severity-only entries (no ``score``) are accepted.
    """
    return _hallucination_flags_and_error(raw_text)[0]


def _hallucination_flags_and_error(raw_text: str) -> tuple[list[HallucinationFlag], str | None]:
    flags, error = _flag_entries(raw_text, "hallucination judge")
    if flags is None:
        return [], error

    parsed: list[HallucinationFlag] = []
    unreadable = 0
    for entry in flags:
        if not isinstance(entry, dict):
            unreadable += 1
            continue
        severity_raw = str(entry.get("severity", "")).lower()
        if severity_raw not in ("ok", "suspect", "wrong"):
            unreadable += 1
            continue
        # Drop entries the judge marked "ok" — by definition the report
        # only carries fields the caller may want to clear.
        if severity_raw == "ok":
            continue
        severity: Severity = severity_raw  # type: ignore[assignment]
        field = str(entry.get("field", "")).strip()
        if not field:
            unreadable += 1
            continue
        parsed.append(
            HallucinationFlag(
                field=field,
                value=str(entry.get("value", "")),
                severity=severity,
                reason=str(entry.get("reason", "")).strip(),
            )
        )
    return parsed, _unreadable_entries_error(unreadable, len(flags), "hallucination judge")


def _unreadable_entries_error(unreadable: int, total: int, what: str) -> str | None:
    """An error when any flag entry could not be read, so the verdict is not a pass.

    The readable flags are still returned; the error says how many were not,
    without their content.
    """
    if not unreadable:
        return None
    logger.warning("%d of %d %s flags could not be read", unreadable, total, what)
    return f"{unreadable} of {total} flags could not be read"


def parse_text_judgement(raw_text: str) -> tuple[bool, Severity, int, str]:
    """Parse the judge's text-pair JSON response.

    Returns ``(equivalent, severity, score, reason)``. Tolerant of stray
    markdown fences and minor JSON-shape variation. Falls back to
    ``(False, "wrong", 0, "<unparseable: N characters>")`` when the response
    cannot be parsed — callers that want strictness can check ``score == 0``.
    The reason gives the size only: the answer can quote the judged text.
    """
    text = _strip_json_fences(raw_text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        logger.warning(
            "Could not decode text-pair judge response as JSON (%d characters)", len(text)
        )
        return False, "wrong", 0, f"<unparseable: {len(text)} characters>"

    if not isinstance(data, dict):
        return False, "wrong", 0, "<judge response was not a JSON object>"

    severity_raw = str(data.get("severity", "")).lower()
    severity: Severity = (
        severity_raw if severity_raw in ("ok", "suspect", "wrong") else "wrong"  # type: ignore[assignment]
    )
    score = _clamp_score(data.get("score", 0))
    equivalent = bool(data.get("equivalent", severity == "ok"))
    reason = str(data.get("reason", "")).strip()
    return equivalent, severity, score, reason


def _clamp_score(raw: Any) -> int:
    """Coerce a raw score to a 0..5 integer (0 = unspecified)."""
    try:
        score = int(round(float(raw)))
    except (TypeError, ValueError):
        return 0
    if score < 0:
        return 0
    if score > 5:
        return 5
    return score
