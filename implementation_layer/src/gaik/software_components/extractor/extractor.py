"""
Data Extractor for extracting structured data from documents using generated Pydantic schemas.

This module provides the DataExtractor class for extracting data from documents
using pre-generated Pydantic models.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from gaik.observability import (
    UsageRecord,
    build_usage_record,
    llm_span,
    measure_duration,
    openai_usage_to_dict,
)
from gaik.software_components._log_names import file_tag
from gaik.software_components.llm.factory import build_compat_client
from gaik.software_components.llm.providers import resolve_provider
from gaik.software_components.source_material import (
    SourceMaterial,
    source_material_messages,
)

from .missing_values import accept_missing_values, missing_required_fields
from .schema import (
    SYSTEM_PARSER,
    CompositeExtractionRequirements,
    ExtractionRequirements,
    _holds_items,
    _parse_with,
    _pricing_provider,
    apply_composite_field_policies,
    apply_field_policies,
    normalize_composite_extracted_data,
    normalize_extracted_data,
)

logger = logging.getLogger(__name__)

#: Changes when the extractor's system prompt changes; part of its spans' config version.
_PROMPT_VERSION = hashlib.sha256(SYSTEM_PARSER.encode("utf-8")).hexdigest()[:12]


@dataclass
class ExtractionResult:
    """Structured return value from :meth:`DataExtractor.extract_with_usage`.

    Attributes:
        data: Extracted records, one per input document. Same shape as the
            list returned by :meth:`DataExtractor.extract`.
        usage: Aggregated token usage across all per-document calls.
            ``None`` when the LLM response did not carry a usage payload.
        duration_s: Wall-clock seconds spent in the extraction loop
            (does not include schema generation).
        model: Resolved model identifier the calls used.
        documents_processed: Convenience mirror of ``len(data)``.
        missing_required: For each record in ``data``, the required fields that
            have no value, as ``"invoice_number"`` or ``"items[1].price"``.
            A field with a default stated in the task is not listed.
    """

    data: list[dict] = field(default_factory=list)
    usage: UsageRecord | None = None
    duration_s: float = 0.0
    model: str = ""
    documents_processed: int = 0
    missing_required: list[list[str]] = field(default_factory=list)


def save_to_json(results: list[dict], json_path: str) -> None:
    """
    Save extraction results to JSON file.

    Args:
        results: List of extraction results (dicts)
        json_path: Output JSON file path
    """
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, default=str)
    print(f"OK Results saved to: {file_tag(json_path)}")


class DataExtractor:
    """
    Extractor for structured data from documents using Pydantic schemas.

    Takes a pre-generated Pydantic model and extracts data from documents
    according to that schema.

    Features:
    - Type-safe extraction with Pydantic validation
    - Data normalization (dates, lists, decimals)
    - Support for Azure OpenAI and OpenAI
    - Optional JSON export

    Usage:
        # Create config once
        config = get_openai_config(use_azure=True)  # or use_azure=False for standard OpenAI

        # Create extractor with config
        extractor = DataExtractor(config=config)

        # Extract data with pre-generated schema
        results = extractor.extract(
            extraction_model=MyPydanticModel,
            requirements=requirements,
            user_requirements="Extract...",
            documents=["doc1", "doc2"]
        )

        # Or extract and save to JSON
        results = extractor.extract(
            extraction_model=MyPydanticModel,
            requirements=requirements,
            user_requirements="Extract...",
            documents=["doc1", "doc2"],
            save_json=True,
            json_path="output.json"
        )
    """

    #: See ``__init__``.
    strict: bool = False

    def __init__(
        self,
        config: dict,
        model: str | None = None,
        *,
        temperature: float | None = 0.0,
        reasoning_effort: str | None = None,
        strict: bool = False,
    ):
        """
        Initialize the DataExtractor.

        Args:
            config: OpenAI configuration dict from get_openai_config()
            model: Optional model name override
            temperature: Sampling temperature for every extraction call.
                Defaults to ``0.0`` so the same document yields the same
                record. ``None`` omits the parameter from the request.
            reasoning_effort: Reasoning effort for a gpt-5.x reasoning
                deployment; not sent by default, since the non-reasoning models
                reject it. The two settings are coupled — a reasoning
                deployment accepts an explicit temperature only at effort
                ``"none"``, so run it either as ``reasoning_effort="none"``
                (determinism kept) or as an active effort with
                ``temperature=None``.
            strict: What to do when the model gives no value for a field that
                the extraction model requires. By default it is asked once more;
                then the rest of the answer is kept, the missing values are left
                empty (or get their default) and a warning names them.
                ``True`` raises the ``ValidationError`` instead, which also ends
                the run for the documents after it. An answer that is wrong in
                another way always raises.
        """
        self.config = config
        self.model = model if model else self.config["model"]
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self.strict = strict
        self.client = build_compat_client(self.config)

    def _extract_one(
        self,
        doc: str,
        extraction_model: type[BaseModel],
        requirements: ExtractionRequirements | CompositeExtractionRequirements,
        user_requirements: str,
        missing: list[str] | None = None,
    ) -> tuple[dict, UsageRecord | None]:
        """Run extraction on a single document.

        The required fields left without a value are added to ``missing``.

        Returns the normalized record dict and a UsageRecord describing the
        LLM call's token / latency / cost — or ``None`` when the response
        carried no usage payload.
        """
        # The document is material, apart from the task: it cannot change the
        # task, the schema or the rules.
        material = SourceMaterial()
        messages = source_material_messages(
            SYSTEM_PARSER,
            f"EXTRACTION TASK:\n{user_requirements}\n\nDocument:\n"
            + material.wrap(doc, label="document"),
        )

        # The settings reach the span from where the request is sent
        # (record_request), after the provider's own adjustments.
        with llm_span(
            "DataExtractor",
            provider=_provider_name(getattr(self, "config", None) or {}),
            model=self.model,
            prompt_version=_PROMPT_VERSION,
        ) as call:
            with measure_duration() as elapsed:
                resp, usage_dict, repaired = self._ask(messages, extraction_model)
            duration_s = elapsed()

            usage = (
                build_usage_record(
                    _pricing_provider(self.client), self.model, usage_dict, duration_s
                )
                if usage_dict["total_tokens"] > 0
                else None
            )

            parsed = resp.choices[0].message.parsed
            if call.recording:
                # Tokens reach the span from where each response arrives
                # (record_response), retries included.
                call.record(
                    None,
                    input_length=sum(len(m["content"]) for m in messages),
                    output_length=_output_length(parsed),
                )
        result_dict = self._finish(parsed.model_dump(), requirements)
        if isinstance(result_dict, dict):
            empty = missing_required_fields(result_dict, requirements, repaired, extraction_model)
            if missing is not None:
                missing.extend(empty)
            if repaired and empty:
                # Field names only: the values are the document's content.
                logger.warning(
                    "The model gave no value for required fields, which are left empty: %s",
                    ", ".join(empty),
                )
        return result_dict, usage

    def _ask(
        self, messages: list[dict], extraction_model: type[BaseModel]
    ) -> tuple[Any, dict[str, int], dict]:
        """The model's answer, its tokens and the values it lacked.

        An answer that lacks required values is asked for once more, and the more
        complete of the two is used.
        """

        def ask(response_format: type[BaseModel]):
            return _parse_with(
                client=self.client,
                config=self.config,
                model=self.model,
                messages=messages,
                response_format=response_format,
                temperature=self.temperature,
                reasoning_effort=self.reasoning_effort,
            )

        if self.strict:
            resp = ask(extraction_model)
            return resp, openai_usage_to_dict(resp), {}

        accepting, repairs = accept_missing_values(extraction_model)
        resp = ask(accepting)
        usage, lacked = openai_usage_to_dict(resp), repairs.paths
        if lacked:
            try:
                second = ask(accepting)
            except Exception as error:  # noqa: BLE001  (a busy provider, or a worse answer)
                logger.info("The second try gave no answer (%s)", type(error).__name__)
                return resp, usage, lacked
            more = openai_usage_to_dict(second)
            usage = {name: count + more[name] for name, count in usage.items()}
            if len(repairs.paths) <= len(lacked):
                resp, lacked = second, repairs.paths
        return resp, usage, lacked

    @staticmethod
    def _finish(
        result_dict: dict,
        requirements: ExtractionRequirements | CompositeExtractionRequirements,
    ) -> dict:
        """Apply the field policies and normalize the values of one record."""
        if isinstance(result_dict, dict) and isinstance(
            requirements, CompositeExtractionRequirements
        ):
            # parent_with_nested_list: parent and each child collection carry
            # their own field specs, so they must be policed separately. The
            # shape-sniffing below cannot do this — it would apply one flat spec
            # set to both halves.
            result_dict = apply_composite_field_policies(result_dict, requirements)
            result_dict = normalize_composite_extracted_data(result_dict, requirements)
            return result_dict

        # Apply field policies (fix nulls, missing keys, out-of-enum values)
        if isinstance(result_dict, dict):
            has_nested = False
            for key, value in list(result_dict.items()):
                if _holds_items(key, value, requirements, result_dict):
                    has_nested = True
                    result_dict[key] = [apply_field_policies(item, requirements) for item in value]
            if not has_nested:
                result_dict = apply_field_policies(result_dict, requirements)

        # Normalize extracted data (dates, lists, etc.). The rows of a flat
        # record's own list[dict] field are not records of this schema.
        if isinstance(result_dict, dict):
            for key, value in list(result_dict.items()):
                if _holds_items(key, value, requirements, result_dict):
                    result_dict[key] = [
                        normalize_extracted_data(item, requirements) for item in value
                    ]
            result_dict = normalize_extracted_data(result_dict, requirements)

        return result_dict

    def extract(
        self,
        extraction_model: type[BaseModel],
        requirements: ExtractionRequirements | CompositeExtractionRequirements,
        user_requirements: str,
        documents: list[str],
        save_json: bool = False,
        json_path: str = "extraction_results.json",
    ) -> list[dict]:
        """
        Extract structured data from documents using a pre-generated Pydantic model.

        Args:
            extraction_model: Pre-generated Pydantic model class
            requirements: ExtractionRequirements with field specifications
            user_requirements: Original natural language requirements (for context)
            documents: List of document texts to extract from
            save_json: If True, save results to JSON file
            json_path: Output JSON file path (used if save_json=True)

        Returns:
            List of extraction results (dicts).

        See also:
            :meth:`extract_with_usage` returns the same data alongside
            aggregated token usage, latency, and cost.
        """
        print("\n" + "=" * 80)
        print("EXTRACTION PHASE")
        print("=" * 80)
        results: list[dict] = []

        for i, doc in enumerate(documents, start=1):
            print(f"\nProcessing document {i}/{len(documents)}...")
            result_dict, usage = self._extract_one(
                doc=doc,
                extraction_model=extraction_model,
                requirements=requirements,
                user_requirements=user_requirements,
            )
            if usage is not None:
                print(f"  [extraction] tokens={usage.total_tokens}")
            results.append(result_dict)

        print(f"\nOK Completed extraction from {len(documents)} document(s)")

        if save_json:
            save_to_json(results, json_path)

        return results

    def extract_with_usage(
        self,
        extraction_model: type[BaseModel],
        requirements: ExtractionRequirements | CompositeExtractionRequirements,
        user_requirements: str,
        documents: list[str],
        save_json: bool = False,
        json_path: str = "extraction_results.json",
    ) -> ExtractionResult:
        """
        Extract structured data and report token usage + latency + cost.

        Same parameters as :meth:`extract`. Returns an
        :class:`ExtractionResult` whose ``data`` attribute holds the same
        list a plain ``extract()`` call would return; ``usage`` aggregates
        token counts across every per-document call (``None`` when the
        response objects carried no usage payload), ``duration_s`` is the
        wall-clock seconds for the extraction loop, ``model`` is the
        resolved model identifier, and ``documents_processed`` mirrors
        ``len(data)``. ``missing_required`` names, for each document, the
        required fields that have no value.
        """
        print("\n" + "=" * 80)
        print("EXTRACTION PHASE")
        print("=" * 80)
        results: list[dict] = []
        aggregated: UsageRecord | None = None
        missing_required: list[list[str]] = []

        with measure_duration() as elapsed_total:
            for i, doc in enumerate(documents, start=1):
                print(f"\nProcessing document {i}/{len(documents)}...")
                missing: list[str] = []
                result_dict, usage = self._extract_one(
                    doc=doc,
                    extraction_model=extraction_model,
                    requirements=requirements,
                    user_requirements=user_requirements,
                    missing=missing,
                )
                missing_required.append(missing)
                if usage is not None:
                    print(f"  [extraction] tokens={usage.total_tokens}")
                    aggregated = usage if aggregated is None else aggregated + usage
                results.append(result_dict)
        total_duration_s = round(elapsed_total(), 3)

        print(f"\nOK Completed extraction from {len(documents)} document(s)")

        if save_json:
            save_to_json(results, json_path)

        return ExtractionResult(
            data=results,
            usage=aggregated,
            duration_s=total_duration_s,
            model=self.model,
            documents_processed=len(results),
            missing_required=missing_required,
        )


def _provider_name(config: dict) -> str:
    """The provider the extractor's client talks to, as named in its span."""
    try:
        # A bare legacy config means standard OpenAI, as in build_compat_client().
        return resolve_provider(config={"use_azure": False, **config})
    except ValueError:
        return "unknown"


def _output_length(parsed: BaseModel | None) -> int | None:
    """Length of the parsed record as JSON, for the span; never its content."""
    try:
        return len(parsed.model_dump_json()) if parsed is not None else None
    except Exception:
        return None
