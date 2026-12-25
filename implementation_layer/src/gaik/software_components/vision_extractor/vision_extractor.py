"""
Single-pass vision extraction: PDF/image → structured data in one LLM call.
"""

from __future__ import annotations

import base64
import copy
import json
import logging
import math
import time
import types
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Union, get_args, get_origin

from pydantic import (
    BaseModel,
    BeforeValidator,
    Field,
    PydanticUserError,
    TypeAdapter,
    ValidationError,
    create_model,
)
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined, to_json

from gaik.observability import UsageRecord, build_usage_record
from gaik.observability.tracing import llm_span, provider_of, record_request, record_response
from gaik.software_components import _http
from gaik.software_components.endpoints import check_endpoint
from gaik.software_components.extractor import (
    CompositeExtractionRequirements,
    ExtractionRequirements,
    SchemaGenerator,
)
from gaik.software_components.extractor.missing_values import (
    Path as ValuePath,
)
from gaik.software_components.extractor.missing_values import (
    Repairs,
    _aliases,
    _is_blank,
    _is_list,
    _model_requires,
    _models_in,
    accept_missing_values,
    missing_required_fields,
)
from gaik.software_components.extractor.saved_schema import (
    load_saved_model,
    save_model_file,
)
from gaik.software_components.extractor.schema import (
    DECIMAL_PERSISTED_HELPER_SOURCE,
    NUMERIC_FIELD_TYPES,
    _holds_items,
    _list_item_model,
    apply_field_policies,
    decimal_field_repr,
    normalize_extracted_data,
    sanitize_model_name,
)
from gaik.software_components.image_metadata import strip_image_metadata
from gaik.software_components.input_limits import InputLimits
from gaik.software_components.llm.base import UsageCounter, usage_since
from gaik.software_components.llm.parameters import accepts_reasoning
from gaik.software_components.parsers.multimodal_parser.config import (
    create_claude_client,
    create_openai_client,
    get_google_access_token,
    get_openai_config,
)
from gaik.software_components.parsers.multimodal_parser.multimodal_parser import (
    _claude_timeout,
    _encode_pdf_base64,
    _extract_claude_usage,
    _extract_google_usage,
    _extract_openai_usage,
)
from gaik.software_components.source_material import with_source_material_instruction

from . import text_layer
from .prompts import SYSTEM_PROMPTS, USER_PROMPTS, VERIFICATION_PROMPT

logger = logging.getLogger(__name__)


def _encode_input(path: Path) -> str:
    """Base64 of an input file; an image goes without the text its file carries
    besides the pixels (image_metadata)."""
    if _is_pdf(path):
        return _encode_pdf_base64(path)
    return base64.b64encode(strip_image_metadata(path.read_bytes(), strict=True)[0]).decode("ascii")


ModelProvider = Literal["openai", "claude", "google"]
ReasoningEffort = Literal["low", "medium", "high"]
RequirementsSpec = ExtractionRequirements | CompositeExtractionRequirements

# ---------------------------------------------------------------------------
# Supported file types
# ---------------------------------------------------------------------------

SUPPORTED_MIME_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
    ".bmp": "image/bmp",
}


def _detect_mime_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext not in SUPPORTED_MIME_TYPES:
        raise ValueError(
            f"Unsupported file type '{ext}'. Supported: {sorted(SUPPORTED_MIME_TYPES)}"
        )
    return SUPPORTED_MIME_TYPES[ext]


def _is_pdf(path: Path) -> bool:
    return path.suffix.lower() == ".pdf"


# ---------------------------------------------------------------------------
# Verification helpers
# ---------------------------------------------------------------------------


_MIN_CONFIDENCE = 0.01
_MAX_CONFIDENCE = 1.0
_MAX_REASON_LENGTH = 400


def _clamped_confidence_score(value):
    """A provider's confidence score moved into 0.01..1.0 before validation.

    Not every provider enforces the schema's bounds (Gemini's schema drops them),
    and one score of 0.0 or 1.2 used to fail the whole extraction. A score written
    with a percent sign, or above 10, is a percentage: "85%" and 85 are 0.85. Any
    other score is moved into the bounds, so 1.2 and 4 are 1.0. A decimal comma is
    read ("0,9" is 0.9). A score that is not a number, or is missing, becomes the
    lowest one, 0.01.
    """
    percent = False
    if isinstance(value, str):
        text = value.strip()
        percent = text.endswith("%")
        text = text.removesuffix("%").strip()
        if "," in text and "." not in text:
            text = text.replace(",", ".")
        try:
            value = float(text)
        except ValueError:
            return _MIN_CONFIDENCE
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _MIN_CONFIDENCE
    value = float(value)
    if math.isnan(value):
        return _MIN_CONFIDENCE
    if percent or value > 10:
        value /= 100
    return min(max(value, _MIN_CONFIDENCE), _MAX_CONFIDENCE)


def _shortened_confidence_reason(value):
    """A provider's reason cut to 400 characters before validation; None is ``""``."""
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    if len(text) <= _MAX_REASON_LENGTH:
        return text
    return text[: _MAX_REASON_LENGTH - 1] + "…"


class VerifiableField(BaseModel):
    """Base model for a field wrapped with verification metadata.

    Each field in a wrapped extraction model is represented as a subclass of
    VerifiableField with a typed ``value`` attribute. Use ``include_verification=True``
    on VisionExtractor to enable wrapping automatically at runtime.

    The schema sent to the provider asks for a score from 0.01 to 1.0 and a reason
    of at most 400 characters. A value outside them is moved inside before
    validation, so it cannot fail the extraction: a score below 0.01 (or missing,
    or not a number) becomes 0.01, one written with a percent sign or above 10 is
    read as a percentage, any other above 1.0 becomes 1.0, and a longer reason is
    cut to 400 characters.
    """

    confidence_score: Annotated[float, BeforeValidator(_clamped_confidence_score)] = Field(
        ge=_MIN_CONFIDENCE, le=_MAX_CONFIDENCE
    )
    confidence_reason: Annotated[str, BeforeValidator(_shortened_confidence_reason)] = Field(
        max_length=_MAX_REASON_LENGTH
    )


def _wrap_model_for_verification(model: type[BaseModel]) -> type[BaseModel]:
    """Wrap each scalar field in a {value, confidence_score, reasoning} envelope.

    For list[BaseModel] fields, wraps the item model recursively so that verification
    metadata appears on each row's scalar fields, not at the container level.
    """
    wrapped_fields: dict = {}
    for fname, finfo in model.model_fields.items():
        # ``FieldInfo.annotation`` omits top-level ``Annotated`` metadata.
        # Rebuild it so provider-facing schema overrides and validators (for
        # example the safe Decimal schema/cleaner) survive verification wrapping.
        annotation = finfo.rebuild_annotation()
        outer_field = Field(description=finfo.description)
        item_model = _list_item_model(annotation)
        if item_model is not None and get_origin(annotation) is not list:
            # A child collection the task lets be null: list[ItemModel] | None.
            # Its rows are wrapped like those of any other collection.
            wrapped_fields[fname] = (
                list[_wrap_model_for_verification(item_model)] | None,
                Field(default=None, description=finfo.description),
            )
        elif get_origin(annotation) is list:
            args = get_args(annotation)
            if args and isinstance(args[0], type) and issubclass(args[0], BaseModel):
                # list[ItemModel] — recursively wrap the item model
                wrapped_item = _wrap_model_for_verification(args[0])
                wrapped_fields[fname] = (list[wrapped_item], outer_field)
            else:
                # list of scalars — pass through
                if finfo.default_factory is not None:
                    scalar_list_field = Field(
                        default_factory=finfo.default_factory,
                        description=finfo.description,
                    )
                elif finfo.is_required():
                    scalar_list_field = Field(description=finfo.description)
                else:
                    scalar_list_field = Field(
                        default=finfo.default,
                        description=finfo.description,
                    )
                wrapped_fields[fname] = (annotation, scalar_list_field)
        else:
            if finfo.default is PydanticUndefined and finfo.default_factory is not None:
                value_field = Field(
                    default_factory=finfo.default_factory,
                    description=finfo.description,
                )
            elif finfo.is_required():
                value_field = Field(description=finfo.description)
            else:
                value_field = Field(default=finfo.default, description=finfo.description)

            verifiable = create_model(
                sanitize_model_name(fname, "_Verifiable") + "_Verifiable",
                __base__=VerifiableField,
                value=(annotation, value_field),
            )
            wrapped_fields[fname] = (verifiable, outer_field)

    return create_model(
        # OpenAI and Azure take the class name as the schema name, at most 64 characters.
        sanitize_model_name(model.__name__, "_Verifiable") + "_Verifiable",
        __config__=model.model_config,
        **wrapped_fields,
    )


def _as_decimal(value) -> Decimal | None:
    if isinstance(value, bool):
        return None
    try:
        number = Decimal(value.strip() if isinstance(value, str) else str(value))
    except (ArithmeticError, ValueError, TypeError):
        return None
    return number if number.is_finite() else None


def _matched_choice(value, choices: tuple):
    """``value`` as the choice it stands for, in the type the model gives it.

    ``4`` for ``Literal['', '1', ..., '5']`` (a model saved by gaik 0.11.1) is
    ``'4'``, and ``'4'`` for ``Literal[1, ..., 5]`` is ``4``. Such a model also
    held a ``list[str]`` field with choices as one ``Literal``, so a list of one
    choice is that choice and an empty list is ``''`` when that is a choice. A
    value that stands for no choice is returned as it is, for validation to
    refuse.
    """
    original = value
    if isinstance(value, list):
        if len(value) > 1:
            return value
        if not value:
            return "" if "" in choices else value
        value = value[0]
    for choice in choices:
        if type(choice) is type(value) and choice == value:
            return value
    number = _as_decimal(value)
    if number is not None:
        for choice in choices:
            if isinstance(choice, bool) or type(choice) is type(value):
                continue
            if isinstance(choice, (int, float, str)) and _as_decimal(choice) == number:
                return choice
    return original


def _matched_value(value, annotation):
    union = get_args(annotation) if get_origin(annotation) in (Union, types.UnionType) else ()
    if union:
        inner = [arg for arg in union if arg is not type(None)]
        if len(inner) != 1:
            return value
        annotation = inner[0]
    origin = get_origin(annotation)
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _matched_to_model(value, annotation)
    if origin is list:
        args = get_args(annotation)
        if args and isinstance(value, list):
            return [_matched_value(item, args[0]) for item in value]
        return value
    if origin is Literal:
        return _matched_choice(value, get_args(annotation))
    return value


def _matched_to_model(data, model: type[BaseModel]):
    """``data`` with each choice in the type ``model`` gives it, before validation.

    A field's choices are numbers in a model gaik builds now and texts in one
    saved by gaik 0.11.1 (``Literal['', '1', ...]``); the field policies keep a
    choice as the provider wrote it, so it is matched to the model in use here.
    Nothing else changes: a number never becomes text, or text a number, unless
    it stands for one of that field's choices.
    """
    if not isinstance(data, dict):
        return data
    result = dict(data)
    for name, info in model.model_fields.items():
        if name in result:
            result[name] = _matched_value(result[name], info.annotation)
    return result


def _within_schema_name_limit(model: type[BaseModel]) -> type[BaseModel]:
    """The model under a name OpenAI and Azure accept as a schema name.

    The SDK sends the class name as ``response_format.json_schema.name``, which must be
    letters, digits, underscores or hyphens, at most 64 characters; anything else is
    refused with a 400. A Python class name may hold letters such as "ä". The subclass
    keeps every field and setting of ``model``.
    """
    name = sanitize_model_name(model.__name__)
    if name == model.__name__:
        return model
    return create_model(name, __base__=model)


def _unwrap_verification(result_dict: dict) -> tuple[dict, dict]:
    """Split a wrapped LLM result into flat data + per-field verification metadata.

    Handles both flat models and nested list[BaseModel] structures recursively.
    """
    data: dict = {}
    verification: dict = {}
    for fname, wrapped in result_dict.items():
        if isinstance(wrapped, list) and wrapped and isinstance(wrapped[0], dict):
            # list[ItemModel] — recurse into each row
            item_data_list, item_ver_list = [], []
            for item in wrapped:
                item_data, item_ver = _unwrap_verification(item)
                item_data_list.append(item_data)
                item_ver_list.append(item_ver)
            data[fname] = item_data_list
            if any(item_ver_list):
                verification[fname] = item_ver_list
        elif isinstance(wrapped, dict) and "value" in wrapped and "confidence_score" in wrapped:
            data[fname] = wrapped["value"]
            verification[fname] = {
                "confidence_score": wrapped["confidence_score"],
                "confidence_reason": wrapped.get("confidence_reason", ""),
            }
        else:
            data[fname] = wrapped
    return data, verification


def _with_whole_envelopes(record: dict, model: type[BaseModel]) -> dict:
    """``record`` with an envelope for each wrapped field that came without one.

    A value the model left out has no envelope, or one without a score. It gets the
    lowest score, like any missing score, so every field keeps the same shape.
    """
    result = dict(record)
    for name, info in model.model_fields.items():
        value = result.get(name)
        item_model = _list_item_model(info.annotation)
        if item_model is not None:
            if isinstance(value, list):
                result[name] = [_with_whole_envelopes(row, item_model) for row in value]
        elif _is_envelope(info.annotation):
            envelope = value or {"value": None}
            result[name] = {
                **envelope,
                "confidence_score": envelope.get("confidence_score") or _MIN_CONFIDENCE,
                "confidence_reason": envelope.get("confidence_reason") or "",
            }
    return result


def _without_envelope(path: ValuePath) -> ValuePath | None:
    """The field that a path into a wrapped answer is about; None for its score or reason."""
    if len(path) > 1 and isinstance(path[-2], str):
        return path[:-1] if path[-1] == "value" else None
    return path


def _combine_with_verification(data: dict, verification: dict) -> dict:
    """Recursively merge post-processed data with verification metadata.

    Scalar fields: {"field": "val"} + {"field": {confidence_score, confidence_reason}}
                   → {"field": {"value": "val", "confidence_score": ..., "confidence_reason": ...}}

    List fields:   each row is combined recursively.
    """
    result: dict = {}
    for field, value in data.items():
        if field not in verification:
            result[field] = value
        elif isinstance(value, list) and isinstance(verification[field], list):
            combined_rows = []
            for i, row in enumerate(value):
                row_ver = verification[field][i] if i < len(verification[field]) else {}
                combined_rows.append(
                    _combine_with_verification(row, row_ver) if isinstance(row, dict) else row
                )
            result[field] = combined_rows
        else:
            result[field] = {"value": value, **verification[field]}
    return result


# ---------------------------------------------------------------------------
# Missing values
# ---------------------------------------------------------------------------


def _read(model: type[BaseModel], data: dict) -> BaseModel:
    """``data`` validated by ``model``, whose values may be written as in JSON.

    A model in Pydantic's strict mode takes the date "2026-01-02" from JSON only, and
    the data came from JSON.
    """
    try:
        return model.model_validate(data)
    except ValidationError as error:
        try:
            return model.model_validate_json(to_json(data, inf_nan_mode="constants"))
        except Exception:  # noqa: BLE001  (the first error names the values as they are)
            raise error from None


def _missing_values(data: dict, model: type[BaseModel], *, strict: bool) -> dict[ValuePath, bool]:
    """The values the model's answer lacks, looked for before the field policies fill them.

    Raises when a required one is missing beside a value under a key ``model`` does not
    have: validation would drop that one, so the answer to ``invoice_number`` under
    ``invoiceNumber`` would be lost unseen. With ``strict`` any missing value raises.

    The fields are compared one by one, since a caller's own validators may fail on a
    null that the field policies would have filled.
    """
    try:
        model.model_validate(data)
        return {}
    except Exception as failure:  # noqa: BLE001  (a caller's validator raises anything)
        error = failure
    missing: dict[ValuePath, bool] = {}
    misplaced = _find_missing(data, model, (), missing)
    if misplaced or (strict and missing):
        if isinstance(error, ValidationError):
            raise error
        # No values in the message: they are the document's content.
        raise ValidationError.from_exception_data(
            model.__name__,
            [{"type": "missing", "loc": path, "input": None} for path in missing],
        ) from None
    return missing


def _find_missing(
    data: dict, model: type[BaseModel], path: ValuePath, missing: dict[ValuePath, bool]
) -> bool:
    """Add what ``data`` lacks to ``missing``; True when a value may be under another key."""
    known: set[str] = set()
    lacks_required = misplaced = False
    for name, info in model.model_fields.items():
        keys = [*_aliases(info), name]
        known.update(keys)
        key = next((key for key in keys if key in data), None)
        value = data.get(key) if key is not None else None
        required = info.is_required()
        if (key is None and required) or (
            key is not None and _is_blank(value) and _refuses(info, value, required)
        ):
            missing[(*path, key or keys[0])] = required
            lacks_required = lacks_required or required
            continue
        models = _models_in(info.annotation)
        if len(models) != 1:  # no rows, or a choice of models that only validation makes
            continue
        rows = enumerate(value) if isinstance(value, list) else [(None, value)]
        for index, row in rows:
            if isinstance(row, dict):
                at = (*path, key) if index is None else (*path, key, index)
                misplaced = _find_missing(row, models[0], at, missing) or misplaced
    if lacks_required and model.model_config.get("extra") != "allow":
        misplaced = misplaced or any(
            key not in known and not _is_blank(value) for key, value in data.items()
        )
    return misplaced


def _refuses(info: FieldInfo, value: str | None, required: bool) -> bool:
    """Whether a field does not take ``value``, which is null or a blank text.

    A blank text for a field that may be left out is a normal way to leave it out.
    """
    if value is not None and not required:
        return False
    try:
        annotation = Annotated[(info.annotation, *info.metadata)] if info.metadata else None
        TypeAdapter(annotation or info.annotation).validate_python(value)
    except PydanticUserError:  # a type that needs its model's settings
        return value is None and type(None) not in get_args(info.annotation)
    except Exception:  # noqa: BLE001  (a caller's validator raises anything)
        return True
    return False


def _remembering(model: type[BaseModel]) -> tuple[type[BaseModel], list[dict]]:
    """``model`` for a shared client, and the answers it was given as they came.

    The client returns the validated record, which no longer has the keys that the
    model ignores.
    """
    answers: list[dict] = []

    def model_validate(cls, obj, **options):
        if isinstance(obj, dict):
            answers.append(copy.deepcopy(obj))
        return model.model_validate(obj, **options)

    def model_validate_json(cls, json_data, **options):
        try:
            answers.append(json.loads(json_data))
        except ValueError:  # the model says what is wrong with it
            pass
        return model.model_validate_json(json_data, **options)

    def body(namespace):
        namespace["__module__"] = model.__module__
        namespace["__qualname__"] = model.__qualname__
        namespace["__doc__"] = model.__doc__
        namespace["model_validate"] = classmethod(model_validate)
        namespace["model_validate_json"] = classmethod(model_validate_json)

    return types.new_class(model.__name__, (model,), {}, body), answers


def _without_envelopes(answer: dict, model: type[BaseModel]) -> dict:
    """An answer to the wrapped ``model`` with each envelope replaced by its value."""
    plain: dict = {}
    for name, value in answer.items():
        info = model.model_fields.get(name)
        item_model = _list_item_model(info.annotation) if info else None
        if item_model is not None and isinstance(value, list):
            value = [
                _without_envelopes(row, item_model) if isinstance(row, dict) else row
                for row in value
            ]
        elif isinstance(value, dict) and (
            "value" in value or (info and _is_envelope(info.annotation))
        ):
            value = value.get("value")
        plain[name] = value
    return plain


def _is_envelope(annotation) -> bool:
    return isinstance(annotation, type) and issubclass(annotation, VerifiableField)


def _fill_missing_rows(data: dict, model: type[BaseModel]) -> dict[ValuePath, bool]:
    """Give a list of rows that is null or left out no rows; return the lists filled.

    Without its list, the answer would be read as one flat record.
    """
    filled: dict[ValuePath, bool] = {}
    for name, info in model.model_fields.items():
        if info.alias or info.validation_alias or data.get(name) is not None:
            continue
        if _is_list(info.annotation) and _list_item_model(info.annotation) is not None:
            data[name] = []
            filled[(name,)] = info.is_required()
    return filled


def _put_back(record: dict, data: dict, paths: dict[ValuePath, bool]) -> None:
    """Give ``record`` the empty values of ``data`` that its model did not take."""
    for *parents, name in paths:
        source, target = data, record
        try:
            for part in parents:
                source, target = source[part], target[part]
            if name in source and target[name] is None:
                target[name] = source[name]
        except (KeyError, IndexError, TypeError):  # a value under an alias
            continue


# ---------------------------------------------------------------------------
# Schema strict-mode helper
# ---------------------------------------------------------------------------


#: How every pattern Pydantic 2.12 and 2.13 put on a ``decimal.Decimal`` field's string
#: branch starts (with or without ``max_digits``/``decimal_places``). OpenAI's strict
#: structured outputs reject it with 400 "Invalid JSON schema: regex lookaround is not
#: supported", so a hand-written model with a Decimal field failed. Pydantic 2.14 emits
#: no pattern there; dropping it gives older versions the same schema. A caller's own
#: pattern is left alone: its 400 names the pattern to change.
_PYDANTIC_DECIMAL_PATTERN_START = r"^(?!^[-+.]*$)[+-]?0*"


def _make_schema_strict(schema: dict) -> dict:
    """Make a JSON schema compatible with OpenAI strict mode.

    Recursively ensures every object node has all its properties listed in
    required and additionalProperties=false — replicating what
    client.beta.chat.completions.parse() does internally but for the
    Responses API which requires an explicit raw schema. It also goes into
    anyOf branches (an optional field is one), and drops the pattern
    older Pydantic puts on a Decimal (``_PYDANTIC_DECIMAL_PATTERN_START``).
    """
    schema = schema.copy()
    pattern = schema.get("pattern")
    if isinstance(pattern, str) and pattern.startswith(_PYDANTIC_DECIMAL_PATTERN_START):
        del schema["pattern"]
    if "$ref" in schema:
        # OpenAI strict JSON schema rejects sibling keywords next to $ref
        # (for example {"$ref": "...", "description": "..."}).
        return {"$ref": schema["$ref"]}
    if schema.get("type") == "object" and "properties" in schema:
        schema["required"] = list(schema["properties"].keys())
        schema["additionalProperties"] = False
        schema["properties"] = {k: _make_schema_strict(v) for k, v in schema["properties"].items()}
    if "$defs" in schema:
        schema["$defs"] = {k: _make_schema_strict(v) for k, v in schema["$defs"].items()}
    if schema.get("type") == "array" and "items" in schema:
        schema["items"] = _make_schema_strict(schema["items"])
    # Pydantic writes an optional field or a union as anyOf. allOf/oneOf stay as they
    # were: making each allOf object branch strict on its own could forbid the others.
    if isinstance(schema.get("anyOf"), list):
        schema["anyOf"] = [
            _make_schema_strict(branch) if isinstance(branch, dict) else branch
            for branch in schema["anyOf"]
        ]
    return schema


_GEMINI_UNSUPPORTED_KEYS = frozenset(
    {
        "additionalProperties",
        "title",
        "default",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "pattern",
        "$schema",
        "definitions",
    }
)


def _prepare_google_schema(schema: dict) -> dict:
    """Prepare a JSON schema for Gemini's responseSchema.

    Three passes:
    1. Inline all $ref/$defs so no references remain.
    2. Normalize Pydantic anyOf nullable schemas into Gemini-compatible
       nullable schemas.
    3. Strip keywords that Gemini does not support (additionalProperties,
       title, minimum/maximum, maxLength, etc.).
    """
    inlined = _inline_schema_refs(schema)
    normalized = _normalize_gemini_schema(inlined)
    return _strip_gemini_unsupported(normalized)


def _normalize_gemini_schema(schema: dict) -> dict:
    """Normalize Pydantic JSON Schema shapes for Gemini responseSchema."""
    if "anyOf" in schema:
        branches = schema["anyOf"]
        if not isinstance(branches, list):
            raise ValueError("Gemini responseSchema only supports list-valued anyOf.")

        non_null_branches = [
            branch
            for branch in branches
            if not (isinstance(branch, dict) and branch.get("type") == "null")
        ]
        null_branch_count = len(branches) - len(non_null_branches)

        if null_branch_count == 1 and len(non_null_branches) == 1:
            branch = non_null_branches[0]
            if not isinstance(branch, dict):
                raise ValueError("Gemini responseSchema nullable anyOf branch must be an object.")
            normalized_branch = _normalize_gemini_schema(branch)
            normalized_branch["nullable"] = True

            for key, value in schema.items():
                if key == "anyOf" or key in _GEMINI_UNSUPPORTED_KEYS:
                    continue
                if key not in normalized_branch:
                    normalized_branch[key] = _normalize_schema_value(value)
            return normalized_branch

        if _is_pydantic_decimal_anyof(non_null_branches):
            normalized_branch = _normalize_gemini_schema({"type": "number"})
            if null_branch_count == 1:
                normalized_branch["nullable"] = True

            for key, value in schema.items():
                if key == "anyOf" or key in _GEMINI_UNSUPPORTED_KEYS:
                    continue
                if key not in normalized_branch:
                    normalized_branch[key] = _normalize_schema_value(value)
            return normalized_branch

        raise ValueError(
            "Gemini responseSchema does not support this anyOf union shape. "
            "Only Optional[T] / T | None schemas are supported."
        )

    result = {}
    for key, value in schema.items():
        result[key] = _normalize_schema_value(value)
    return result


def _is_pydantic_decimal_anyof(branches: list) -> bool:
    """Return True for Pydantic Decimal schemas: number OR decimal string."""
    if len(branches) != 2 or not all(isinstance(branch, dict) for branch in branches):
        return False

    types = {branch.get("type") for branch in branches}
    if types != {"number", "string"}:
        return False

    string_branch = next(branch for branch in branches if branch.get("type") == "string")
    return "pattern" in string_branch


def _normalize_schema_value(value):
    if isinstance(value, dict):
        return _normalize_gemini_schema(value)
    if isinstance(value, list):
        return [
            _normalize_gemini_schema(item) if isinstance(item, dict) else item for item in value
        ]
    return value


def _strip_gemini_unsupported(schema: dict) -> dict:
    result = {}
    for key, value in schema.items():
        if key in _GEMINI_UNSUPPORTED_KEYS:
            continue
        if (
            key == "enum"
            and isinstance(value, list)
            and ("" in value or not all(isinstance(entry, str) for entry in value))
        ):
            # Gemini rejects empty strings in enum arrays, and its Schema takes
            # enum entries as strings only, so a number field's allowed numbers
            # cannot be sent either. Drop the enum constraint (the type stays);
            # apply_field_policies() keeps the value to the choices after the
            # call.
            continue
        if key == "properties" and isinstance(value, dict):
            # The keys here are field names, not schema keywords: a field named
            # "title" or "pattern" stays, and only its own schema is stripped.
            result[key] = {
                name: _strip_gemini_unsupported(sub) if isinstance(sub, dict) else sub
                for name, sub in value.items()
            }
        elif isinstance(value, dict):
            result[key] = _strip_gemini_unsupported(value)
        elif isinstance(value, list):
            result[key] = [
                _strip_gemini_unsupported(i) if isinstance(i, dict) else i for i in value
            ]
        else:
            result[key] = value
    return result


def _inline_schema_refs(schema: dict) -> dict:
    """Inline all $ref references so no $defs remain in the schema.

    Gemini's responseSchema rejects $ref / $defs — every type must be fully
    inlined. Replaces each {"$ref": "#/$defs/Name"} with the definition it
    points to, then drops the top-level $defs section.
    """
    defs = schema.get("$defs", {})

    def resolve(node: dict) -> dict:
        if "$ref" in node:
            ref = node["$ref"]
            if ref.startswith("#/$defs/"):
                name = ref[len("#/$defs/") :]
                if name in defs:
                    return resolve(dict(defs[name]))
            return node
        result = {}
        for key, value in node.items():
            if key == "$defs":
                continue
            elif isinstance(value, dict):
                result[key] = resolve(value)
            elif isinstance(value, list):
                result[key] = [resolve(i) if isinstance(i, dict) else i for i in value]
            else:
                result[key] = value
        return result

    return resolve(schema)


# ---------------------------------------------------------------------------
# Schema persistence helpers  (same pattern as extraction_example_4.py)
# ---------------------------------------------------------------------------


def _save_schema_to_python(model: type[BaseModel], path: Path) -> None:
    """Write a Pydantic model as Python source for people to read.

    Loading never imports this file; it reads SCHEMA_MODEL_FILE instead.

    Generates Python source directly from model_fields using repr() for every
    string value, so quotes, umlauts, and other special characters in field
    descriptions and Literal values are always escaped correctly.
    """

    def ann_repr(ann) -> str:
        decimal_repr = decimal_field_repr(ann)
        if decimal_repr is not None:
            return decimal_repr

        origin = get_origin(ann)
        if origin is list:
            args = get_args(ann)
            return f"list[{ann_repr(args[0])}]" if args else "list"
        if origin is Literal:
            args = get_args(ann)
            return f"Literal[{', '.join(repr(a) for a in args)}]"
        if origin is Union:
            args = get_args(ann)
            non_none = [a for a in args if a is not type(None)]
            if len(non_none) == 1 and type(None) in args:
                return f"Optional[{ann_repr(non_none[0])}]"
            return f"Union[{', '.join(ann_repr(a) for a in args)}]"
        try:
            import types as _t

            if isinstance(ann, _t.UnionType):
                args = get_args(ann)
                non_none = [a for a in args if a is not type(None)]
                if len(non_none) == 1 and type(None) in args:
                    return f"Optional[{ann_repr(non_none[0])}]"
                return f"Union[{', '.join(ann_repr(a) for a in args)}]"
        except AttributeError:
            pass
        if ann is type(None):
            return "None"
        if hasattr(ann, "__name__"):
            return ann.__name__
        return repr(ann)

    # Collect models in dependency order (nested item models before their container)
    seen: set = set()
    ordered: list[type[BaseModel]] = []

    def collect(m: type[BaseModel]) -> None:
        if m in seen:
            return
        seen.add(m)
        for finfo in m.model_fields.values():
            item_model = _list_item_model(finfo.annotation)
            if item_model is not None:
                collect(item_model)
        ordered.append(m)

    collect(model)

    class_blocks: list[str] = []
    needs_decimal_helper = False
    for m in ordered:
        lines: list[str] = [f"class {m.__name__}(BaseModel):"]
        doc = (m.__doc__ or "").strip()
        if doc:
            # repr() keeps the description a single string literal whatever it contains.
            lines.append(f"    {doc!r}")
        lines.append("    model_config = ConfigDict(extra='forbid')")
        lines.append("")
        for fname, finfo in m.model_fields.items():
            field_args: list[str] = []
            if finfo.description:
                field_args.append(f"description={repr(finfo.description)}")
            if finfo.default_factory is not None:
                factory = finfo.default_factory
                factory_name = getattr(factory, "__name__", None)
                if factory_name in {"list", "dict", "set"}:
                    field_args.append(f"default_factory={factory_name}")
                else:
                    field_args.append(f"default={repr(factory())}")
            elif not finfo.is_required():
                field_args.append(f"default={repr(finfo.default)}")
            if decimal_field_repr(finfo.annotation) is not None:
                needs_decimal_helper = True
            if field_args:
                lines.append(
                    f"    {fname}: {ann_repr(finfo.annotation)} = Field({', '.join(field_args)})"
                )
            else:
                lines.append(f"    {fname}: {ann_repr(finfo.annotation)}")
        class_blocks.append("\n".join(lines))

    header = (
        '"""Auto-generated schema — do not edit manually."""\n\n'
        "import decimal\n"
        "from decimal import Decimal\n"
        "from typing import List, Literal, Optional, Union\n\n"
        "from pydantic import BaseModel, ConfigDict, Field\n\n"
    )
    if needs_decimal_helper:
        header += DECIMAL_PERSISTED_HELPER_SOURCE.strip() + "\n\n\n"
    path.write_text(header + "\n\n".join(class_blocks) + "\n", encoding="utf-8")


def _save_requirements(requirements: RequirementsSpec, model_name: str, path: Path) -> None:
    if isinstance(requirements, CompositeExtractionRequirements):
        payload = {
            "model_name": model_name,
            "requirements_type": "parent_with_nested_list",
            "requirements": requirements.model_dump(),
        }
    else:
        payload = {
            "model_name": model_name,
            "requirements_type": "extraction",
            "requirements": requirements.model_dump(),
        }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


# The saved model is read from SCHEMA_MODEL_FILE as data; schema.py is written
# for people to read and is never imported.
SCHEMA_MODEL_FILE = "schema_model.json"


def _load_saved_requirements(path: Path) -> tuple[str, RequirementsSpec]:
    data = json.loads(path.read_text(encoding="utf-8"))
    requirements_type = data.get("requirements_type", "extraction")
    if requirements_type == "parent_with_nested_list":
        raw = data["requirements"]
        # Migrate old single-child format (child_container_name / child_requirements)
        # to the new children list format.
        if "child_container_name" in raw and "children" not in raw:
            raw = {
                "parent_requirements": raw["parent_requirements"],
                "children": [
                    {
                        "container_name": raw["child_container_name"],
                        "container_description": "",
                        "requirements": raw["child_requirements"],
                    }
                ],
            }
        requirements = CompositeExtractionRequirements(**raw)
    else:
        requirements = ExtractionRequirements(**data["requirements"])
    return data["model_name"], requirements


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------


@dataclass
class VisionExtractionResult:
    """Result from :meth:`VisionExtractor.extract`.

    With ``include_verification=True`` every checked field carries
    ``confidence_score`` and ``confidence_reason`` (the model's own rating, from
    the same call that extracted the value) and ``found_in_text``, ``file`` and
    ``page`` (whether the value is written in a PDF's text layer, in which file,
    and on which page of that file). See
    :mod:`gaik.software_components.vision_extractor.text_layer`.

    ``missing_required`` names the required fields that have no value, as
    ``"invoice_number"`` or ``"items[1].price"``. A field with a default stated in
    the task is not listed.
    """

    data: dict
    verification: dict | None
    usage: UsageRecord | None
    duration_s: float
    model: str
    documents_processed: int
    missing_required: list[str] = dataclass_field(default_factory=list)


@dataclass
class RequirementsSuggestionResult:
    """Result from :meth:`VisionExtractor.suggest_requirements_with_usage`.

    Attributes:
        requirements_text: Natural-language description of which fields are
            worth extracting from this kind of document. Suitable as the
            ``user_requirements`` argument to :meth:`VisionExtractor.extract`
            or as input to :class:`~gaik.software_components.extractor.SchemaGenerator`.
        usage: Token usage for the single vision call, or ``None`` when the
            provider returned no usage payload.
        duration_s: Wall-clock seconds the vision call took.
        model: Resolved model identifier the call used.
        documents_processed: Number of input files sent in the call.
    """

    requirements_text: str
    usage: UsageRecord | None
    duration_s: float
    model: str
    documents_processed: int


# ---------------------------------------------------------------------------
# Requirements-suggestion meta-model + prompt
# ---------------------------------------------------------------------------


class _RequirementsSuggestion(BaseModel):
    """Internal meta-model for :meth:`VisionExtractor.suggest_requirements`.

    Runs the normal vision pipeline but, instead of extracting data, asks the
    model to *describe* the fields worth extracting as a single natural-language
    string. That string then feeds schema generation (or :meth:`extract`).
    """

    requirements_text: str = Field(
        description=(
            "A concise natural-language description of which fields to extract from "
            "this kind of document, suitable as input to a schema generator. List the "
            "top-level fields, and if the document has a repeating table, describe the "
            "per-line-item fields too. Format like a short spec, e.g. 'Top-level "
            "fields: ... For each line item: ...'."
        )
    )


_SUGGEST_REQUIREMENTS_PROMPT = (
    "You are helping a user set up a reusable document-extraction template. "
    "Look at the attached document(s) and propose which fields are worth extracting. "
    "Return a single natural-language description (requirements_text) suitable as input "
    "to a schema generator: list the top-level fields, and if there is a repeating "
    "table, describe the per-line-item fields too."
)


# ---------------------------------------------------------------------------
# Main class
# ---------------------------------------------------------------------------


class VisionExtractor:
    """Single-pass PDF/image → structured data via vision LLM.

    Supported input formats: .pdf, .png, .jpg, .jpeg, .gif, .webp, .tiff, .bmp

    All files are sent in one API call so the model sees the full context
    across related documents (e.g. a Purchase Order + multiple BOMs).

    Before that call, every file is checked against ``limits``: its size, the
    pixels of an image file (and, with a shared ``api_config``, of every PDF page
    rendered as an image), and the pages of all files together, an image file
    counting as one page. A file over a limit raises
    :class:`~gaik.software_components.input_limits.InputLimitError` and no model
    is called.

    When the model gives no value for a required field, the rest of the answer is
    kept, the value is left empty (or gets its default) and the result's
    ``missing_required`` names it. With ``strict=True`` an answer that does not pass
    the schema raises a ``ValidationError`` instead. An answer that is wrong in
    another way always raises.

    Usage::

        extractor = VisionExtractor(model_provider="openai", use_azure=True)
        result = extractor.extract(
            file_paths=["PO.pdf", "BOM1.pdf", "BOM2.pdf"],
            user_requirements="Extract ...",
        )
        print(result.data)
    """

    #: See the class docstring.
    strict: bool = False

    def __init__(
        self,
        *,
        api_config: dict | None = None,
        model_provider: ModelProvider = "openai",
        model: str | None = None,
        reasoning_effort: ReasoningEffort = "medium",
        merge_table: bool = False,
        use_azure: bool = True,
        vertex_ai: bool = True,
        additional_instructions: str | None = None,
        include_verification: bool = False,
        limits: InputLimits | None = None,
        strict: bool = False,
    ) -> None:
        self.limits = limits or InputLimits()
        self.strict = strict
        self.model_provider = model_provider
        self.reasoning_effort = reasoning_effort
        self.merge_table = merge_table
        self.use_azure = use_azure
        self.additional_instructions = additional_instructions
        self.include_verification = include_verification
        self._shared_config = api_config is not None and "provider" in api_config

        if api_config:
            self.config = dict(api_config)
            if self._shared_config:
                from gaik.software_components.llm import resolve_provider

                self.model_provider = resolve_provider(config=self.config)
        elif model_provider == "openai":
            self.config = get_openai_config(use_azure=use_azure)
        elif model_provider == "claude":
            from gaik.software_components.parsers.multimodal_parser.config import (
                get_claude_config,
            )

            self.config = get_claude_config(use_azure=use_azure)
        elif model_provider == "google":
            from gaik.software_components.parsers.multimodal_parser.config import (
                get_google_config,
            )

            self.config = get_google_config(vertex_ai=vertex_ai)
        else:
            raise ValueError(f"Unknown model_provider '{model_provider}'")

        self.model = model if model else self.config["model"]

    # -- public API -----------------------------------------------------------

    def extract(
        self,
        *,
        file_paths: list[str | Path],
        user_requirements: str,
        extraction_model: type[BaseModel] | None = None,
        requirements: RequirementsSpec | None = None,
        schema_dir: str | Path | None = None,
    ) -> VisionExtractionResult:
        """Extract structured data from one or more PDFs/images in a single LLM call.

        Args:
            file_paths: PDF or image paths. All are sent in one call.
            user_requirements: Natural language description of what to extract.
            extraction_model: Pre-built Pydantic model (skips schema generation).
            requirements: Pre-built ExtractionRequirements (skips schema generation).
            schema_dir: Directory for schema persistence.
                        Loads schema_model.json + requirements.json if present
                        (schema.py is written for reading only and never
                        imported); saves them after generation if not.

        Schema resolution order:
            1. Both extraction_model and requirements passed → use directly.
            2. schema_dir set and files exist → load from disk.
            3. Otherwise → generate via SchemaGenerator (text LLM call).

        Raises:
            InputLimitError: A file is over ``limits``; checked first, before a
                schema is generated or any other model call.
        """
        file_path_list = [Path(p) for p in file_paths]
        # Before the schema step too: generating a schema is a paid call.
        self._check_input_limits(file_path_list)
        if extraction_model is None or requirements is None:
            extraction_model, requirements = self._resolve_schema(user_requirements, schema_dir)

        llm_model = (
            _wrap_model_for_verification(extraction_model)
            if self.include_verification
            else extraction_model
        )

        # The same schema is sent; an answer that only lacks values is not refused.
        asked, repairs = (llm_model, Repairs()) if self.strict else accept_missing_values(llm_model)

        answers: list[dict] = []
        if self._shared_config and self.include_verification:
            asked, answers = _remembering(asked)

        t0 = time.perf_counter()
        result_dict, usage = self._extract(file_path_list, asked, user_requirements)
        duration_s = round(time.perf_counter() - t0, 3)

        lacked = dict(repairs.paths)
        found: dict[ValuePath, bool] = {}
        # A shared client has validated a plain answer; in one with envelopes a value
        # under another key is beside the envelope, where that validation does not look.
        if self.include_verification or not self._shared_config:
            answer = answers[-1] if answers else result_dict
            if self.include_verification:
                answer = _without_envelopes(answer, llm_model)
            found = _missing_values(answer, extraction_model, strict=self.strict)
        if not self._shared_config and not self.strict:
            lacked.update(_fill_missing_rows(result_dict, llm_model))

        result_dict = self._normalize_numeric_placeholders(result_dict, requirements)
        verification = None
        if self.include_verification:
            result_dict, more = self._validated(result_dict, llm_model)
            fields = {_without_envelope(path) for path in {**lacked, **more}} - {None}
            lacked = {path: _model_requires(extraction_model, path) for path in fields}
            result_dict = _with_whole_envelopes(result_dict, llm_model)
            result_dict, verification = _unwrap_verification(result_dict)

        result_dict = self._post_process(result_dict, requirements)

        result_dict, more = self._validated(result_dict, extraction_model)
        lacked = {**found, **lacked, **more}
        missing = missing_required_fields(result_dict, requirements, lacked, extraction_model)
        if lacked and missing:
            # Field names only: the values are the document's content.
            logger.warning(
                "The model gave no value for required fields, which are left empty: %s",
                ", ".join(missing),
            )

        if self.include_verification and verification:
            # confidence_score is the model's own rating; the text layer is an
            # independent check of whether the value is written in the PDF.
            verification = text_layer.annotate(
                result_dict, verification, text_layer.read_pdf_page_texts(file_path_list)
            )
            result_dict = _combine_with_verification(result_dict, verification)

        return VisionExtractionResult(
            data=result_dict,
            verification=verification,
            usage=usage,
            duration_s=duration_s,
            model=self.model,
            documents_processed=len(file_path_list),
            missing_required=missing,
        )

    # -- public API: requirements suggestion ----------------------------------

    def suggest_requirements(
        self,
        *,
        file_paths: list[str | Path],
        instructions: str = "",
    ) -> str:
        """Suggest extraction requirements from one or more sample documents.

        Runs a single vision pass over ``file_paths`` and, instead of extracting
        data, returns a natural-language description of which fields are worth
        extracting from this kind of document. The returned text is suitable as
        the ``user_requirements`` argument to :meth:`extract`, or as input to
        :class:`~gaik.software_components.extractor.SchemaGenerator`.

        This reuses the same provider/model configuration the extractor was
        constructed with, so it is provider-agnostic (openai/claude/google).
        ``include_verification`` is ignored for this call.

        Args:
            file_paths: PDF or image paths. All are sent in one call so the
                model can describe fields spanning related documents.
            instructions: Optional extra guidance appended to the prompt, e.g.
                "Focus on financial fields" or "Suggest fields in Finnish".

        Returns:
            The suggested requirements as a single natural-language string.
            Empty string if the model returned no text.

        Usage::

            extractor = VisionExtractor(model_provider="openai", use_azure=True)
            requirements = extractor.suggest_requirements(file_paths=["invoice.pdf"])
            result = extractor.extract(
                file_paths=["invoice.pdf"], user_requirements=requirements
            )
        """
        return self.suggest_requirements_with_usage(
            file_paths=file_paths, instructions=instructions
        ).requirements_text

    def suggest_requirements_with_usage(
        self,
        *,
        file_paths: list[str | Path],
        instructions: str = "",
    ) -> RequirementsSuggestionResult:
        """Suggest extraction requirements and report token usage + latency.

        Same input and behaviour as :meth:`suggest_requirements`; returns a
        :class:`RequirementsSuggestionResult` carrying the suggested text plus
        usage, duration, resolved model, and document count for the single
        vision call.
        """
        prompt = _SUGGEST_REQUIREMENTS_PROMPT
        if instructions.strip():
            prompt += f"\n\nAdditional user guidance to follow: {instructions.strip()}"

        file_path_list = [Path(p) for p in file_paths]
        self._check_input_limits(file_path_list)
        t0 = time.perf_counter()
        result_dict, usage = self._extract(file_path_list, _RequirementsSuggestion, prompt)
        duration_s = round(time.perf_counter() - t0, 3)

        validated = _RequirementsSuggestion.model_validate(result_dict)
        return RequirementsSuggestionResult(
            requirements_text=validated.requirements_text,
            usage=usage,
            duration_s=duration_s,
            model=self.model,
            documents_processed=len(file_path_list),
        )

    # -- internal: dispatch ---------------------------------------------------

    def _validated(
        self, result_dict: dict, model: type[BaseModel]
    ) -> tuple[dict, dict[ValuePath, bool]]:
        """The answer validated by ``model``, and the values it lacks (none if strict)."""
        if self.strict:
            return self._validate_result(result_dict, model), {}
        accepting, repairs = accept_missing_values(model)
        record = self._validate_result(result_dict, accepting)
        _put_back(record, result_dict, repairs.paths)
        return record, repairs.paths

    @staticmethod
    def _validate_result(result_dict: dict, model: type[BaseModel]) -> dict:
        """Validate provider output against the expected Pydantic model.

        A choice is first matched to the type ``model`` gives it (see
        :func:`_matched_to_model`), so a schema saved by gaik 0.11.1, whose number
        choices are texts, still validates the answers it gets.
        """
        return _read(model, _matched_to_model(result_dict, model)).model_dump()

    @staticmethod
    def _normalize_numeric_placeholders(result_dict: dict, requirements: RequirementsSpec) -> dict:
        """Convert blank numeric placeholders to None before Pydantic validation."""

        def coerce_fields(data: dict, req: ExtractionRequirements) -> None:
            for field in req.fields:
                if field.field_type not in NUMERIC_FIELD_TYPES or field.field_name not in data:
                    continue

                value = data[field.field_name]
                if isinstance(value, dict) and "value" in value:
                    if isinstance(value["value"], str) and not value["value"].strip():
                        value["value"] = None
                elif isinstance(value, str) and not value.strip():
                    data[field.field_name] = None

        if isinstance(requirements, CompositeExtractionRequirements):
            coerce_fields(result_dict, requirements.parent_requirements)
            # Every child collection, each with its own fields.
            for child in requirements.children:
                child_rows = result_dict.get(child.container_name)
                if isinstance(child_rows, list):
                    for row in child_rows:
                        if isinstance(row, dict):
                            coerce_fields(row, child.requirements)
            return result_dict

        coerce_fields(result_dict, requirements)
        for key, value in result_dict.items():
            # The rows of a flat record's own list[dict] field are not its records.
            if _holds_items(key, value, requirements, result_dict):
                for row in value:
                    if isinstance(row, dict):
                        coerce_fields(row, requirements)
        return result_dict

    def _extract(
        self,
        file_paths: list[Path],
        extraction_model: type[BaseModel],
        user_requirements: str,
    ) -> tuple[dict, UsageRecord | None]:
        # The public methods have checked file_paths against the input limits.
        system_prompt = self._get_system_prompt()
        user_prompt = self._get_user_prompt(user_requirements)

        if self._shared_config:
            return self._call_shared(file_paths, system_prompt, user_prompt, extraction_model)
        if self.model_provider == "openai":
            return self._call_openai(file_paths, system_prompt, user_prompt, extraction_model)
        elif self.model_provider == "claude":
            return self._call_claude(file_paths, system_prompt, user_prompt, extraction_model)
        elif self.model_provider == "google":
            return self._call_google(file_paths, system_prompt, user_prompt, extraction_model)
        raise ValueError(f"Unknown model_provider '{self.model_provider}'")

    def _check_input_limits(self, file_paths: list[Path]) -> None:
        """Refuse the call before any model request when a file is over ``limits``."""
        pages = 0
        for path in file_paths:
            if _is_pdf(path):
                pages += self.limits.check_pdf(path, require_count=True) or 1
            elif path.suffix.lower() in SUPPORTED_MIME_TYPES:
                self.limits.check_image_file(path)
                pages += 1
        self.limits.check_pages(pages, f"The {len(file_paths)} file(s) of this call")

    # -- internal: provider calls ---------------------------------------------

    def _call_shared(
        self,
        file_paths: list[Path],
        system_prompt: str,
        user_prompt: str,
        extraction_model: type[BaseModel],
    ) -> tuple[dict, UsageRecord | None]:
        from gaik.software_components.llm import create_llm_client
        from gaik.software_components.parsers.multimodal_parser.chat_content import (
            build_chat_document_content,
        )

        client = create_llm_client({**self.config, "model": self.model})
        options = {"max_tokens": 32768}
        if self.config.get("reasoning_effort") is not None:
            options["reasoning_effort"] = self.config["reasoning_effort"]
        timeout = _claude_timeout(self.model_provider, {**self.config, "model": self.model})
        if timeout is not None:
            options["timeout"] = timeout
        try:
            messages = [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": build_chat_document_content(
                        file_paths,
                        user_prompt,
                        include_text_layer=True,
                        limits=self.limits,
                    ),
                },
            ]
            # chat_parsed returns only the validated model; the client's running count
            # (this client is used for this one call) gives its tokens.
            counter = getattr(client, "usage", None)
            if not isinstance(counter, UsageCounter):
                counter = None
            before = counter.snapshot() if counter is not None else {}
            t0 = time.perf_counter()
            with llm_span(
                "VisionExtractor", provider=provider_of(client), model=self.model
            ) as call:
                result = client.chat_parsed(
                    messages,
                    response_format=_within_schema_name_limit(extraction_model),
                    **options,
                )
                call.record_text(messages, result)
            elapsed = time.perf_counter() - t0
            usage = usage_since(before, counter.snapshot()) if counter is not None else {}
            if not usage:
                return result.model_dump(), None
            tokens = {
                "input_tokens": usage.get("input_tokens") or usage.get("prompt_tokens", 0),
                "output_tokens": usage.get("output_tokens") or usage.get("completion_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0),
            }
            return result.model_dump(), build_usage_record(
                client.provider, self.model, tokens, elapsed
            )
        finally:
            # A provider's own close() closes every client it built: Vertex AI has two
            # after a fallback, and ``raw`` is only the last one used.
            close = getattr(client, "close", None) or getattr(client.raw, "close", None)
            # Injected transports belong to the caller and may serve later stages.
            if self.config.get("http_client") is None and callable(close):
                close()

    def _call_openai(
        self,
        file_paths: list[Path],
        system_prompt: str,
        user_prompt: str,
        extraction_model: type[BaseModel],
    ) -> tuple[dict, UsageRecord | None]:
        client = create_openai_client(self.config)

        content: list[dict] = []
        for fp in file_paths:
            mime = _detect_mime_type(fp)
            b64 = _encode_input(fp)
            data_url = f"data:{mime};base64,{b64}"
            if _is_pdf(fp):
                content.append({"type": "input_file", "filename": fp.name, "file_data": data_url})
            else:
                content.append({"type": "input_image", "image_url": data_url})
        content.append({"type": "input_text", "text": user_prompt})

        request = {
            "model": self.model,
            "instructions": system_prompt,
            "input": [{"role": "user", "content": content}],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": sanitize_model_name(extraction_model.__name__),
                    "schema": _make_schema_strict(extraction_model.model_json_schema()),
                    "strict": True,
                }
            },
            "max_output_tokens": 32768,
        }
        if accepts_reasoning(self.model, self.config):
            request["reasoning"] = {"effort": self.reasoning_effort}
        t0 = time.perf_counter()
        with llm_span("VisionExtractor", provider=provider_of(client), model=self.model) as call:
            record_request(
                {
                    "reasoning_effort": request.get("reasoning", {}).get("effort"),
                    "max_tokens": request["max_output_tokens"],
                }
            )
            response = client.responses.create(**request)
            record_response(response)
            call.record_text([system_prompt, content], response.output_text)
        elapsed = time.perf_counter() - t0

        result_dict = json.loads(response.output_text)
        usage_dict = _extract_openai_usage(response)
        usage = (
            build_usage_record("openai", self.model, usage_dict, elapsed)
            if usage_dict["total_tokens"] > 0
            else None
        )
        return result_dict, usage

    def _call_claude(
        self,
        file_paths: list[Path],
        system_prompt: str,
        user_prompt: str,
        extraction_model: type[BaseModel],
    ) -> tuple[dict, UsageRecord | None]:
        client = create_claude_client(self.config)

        content: list[dict] = []
        for fp in file_paths:
            mime = _detect_mime_type(fp)
            b64 = _encode_input(fp)
            if _is_pdf(fp):
                content.append(
                    {
                        "type": "document",
                        "title": fp.name,
                        "source": {"type": "base64", "media_type": mime, "data": b64},
                    }
                )
            else:
                content.append(
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": mime, "data": b64},
                    }
                )
        content.append({"type": "text", "text": user_prompt})

        tool_schema = {
            "name": "extract_data",
            "description": "Extract structured data from the documents",
            "input_schema": extraction_model.model_json_schema(),
        }

        t0 = time.perf_counter()
        with (
            llm_span("VisionExtractor", provider=provider_of(client), model=self.model) as call,
            client.messages.stream(
                model=self.model,
                max_tokens=32768,
                system=system_prompt,
                thinking={"type": "adaptive"},
                output_config={"effort": self.reasoning_effort},
                tools=[tool_schema],
                tool_choice={"type": "auto"},
                messages=[{"role": "user", "content": content}],
            ) as stream,
        ):
            record_request({"reasoning_effort": self.reasoning_effort, "max_tokens": 32768})
            response = stream.get_final_message()
            record_response(response)
            call.record_text([system_prompt, content], _tool_input(response, "extract_data"))
        elapsed = time.perf_counter() - t0

        result_dict: dict = {}
        for block in response.content:
            if getattr(block, "type", None) == "tool_use" and block.name == "extract_data":
                result_dict = block.input
                break
        if not result_dict:
            raise ValueError(
                f"Claude did not call the extract_data tool. Response: {response.content}"
            )

        usage_dict = _extract_claude_usage(response)
        usage = (
            build_usage_record("claude", self.model, usage_dict, elapsed)
            if usage_dict["total_tokens"] > 0
            else None
        )
        return result_dict, usage

    def _call_google(
        self,
        file_paths: list[Path],
        system_prompt: str,
        user_prompt: str,
        extraction_model: type[BaseModel],
    ) -> tuple[dict, UsageRecord | None]:
        parts: list[dict] = []
        for fp in file_paths:
            mime = _detect_mime_type(fp)
            parts.append({"inlineData": {"mimeType": mime, "data": _encode_input(fp)}})
        parts.append({"text": user_prompt})

        is_vertex = self.config.get("vertex_ai", True)
        # Vertex AI REST API requires uppercase enum values (LOW/MEDIUM/HIGH);
        # Gemini direct API uses lowercase. Both are case-insensitive per spec,
        # but uppercase is the canonical form for Vertex AI Protobuf-backed enums.
        thinking_level = self.reasoning_effort.upper() if is_vertex else self.reasoning_effort

        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "USER", "parts": parts}],
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": 32768,
                "thinkingConfig": {"thinkingLevel": thinking_level},
                "responseMimeType": "application/json",
                "responseSchema": _prepare_google_schema(extraction_model.model_json_schema()),
            },
        }

        if is_vertex:
            url = self.config["generate_content_url"]
            if "{model}" in url:
                url = url.replace("{model}", self.model)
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
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/"
                f"models/{self.model}:generateContent"
            )
            # The key travels in a header: a URL ends up in error messages and logs.
            headers = {
                "x-goog-api-key": api_key,
                "Content-Type": "application/json; charset=utf-8",
            }

        t0 = time.perf_counter()
        provider = "vertex" if is_vertex else "google"
        with llm_span("VisionExtractor", provider=provider, model=self.model) as call:
            record_request(
                {"temperature": 0, "max_tokens": 32768, "reasoning_effort": thinking_level}
            )
            resp = _http.post(url, service="Gemini", headers=headers, json=body, timeout=(30, 300))
            payload = resp.json()
            record_response(payload)
            call.record_text([system_prompt, parts])
        elapsed = time.perf_counter() - t0

        candidates = payload.get("candidates", [])
        if not candidates:
            raise ValueError(
                "Gemini response had no candidates "
                f"({_http.describe_empty_gemini_response(payload)})"
            )

        candidate_parts = candidates[0].get("content", {}).get("parts", [])
        # Exclude thought blocks (present when includeThoughts=True) — they are
        # not JSON and must not be passed to json.loads.
        text_parts = [
            p.get("text", "") for p in candidate_parts if p.get("text") and not p.get("thought")
        ]
        if not text_parts:
            raise ValueError(
                "Gemini response had no text parts "
                f"({_http.describe_empty_gemini_response(payload)})"
            )

        result_dict = json.loads(text_parts[0])
        usage_dict = _extract_google_usage(payload)
        usage = (
            build_usage_record("google", self.model, usage_dict, elapsed)
            if usage_dict["total_tokens"] > 0
            else None
        )
        return result_dict, usage

    # -- internal: post-processing --------------------------------------------

    def _post_process(self, result_dict: dict, requirements: RequirementsSpec) -> dict:
        if isinstance(requirements, CompositeExtractionRequirements):
            child_keys = {c.container_name for c in requirements.children}
            parent_data = {k: v for k, v in result_dict.items() if k not in child_keys}
            parent_data = apply_field_policies(parent_data, requirements.parent_requirements)
            parent_data = normalize_extracted_data(parent_data, requirements.parent_requirements)

            for child in requirements.children:
                child_rows = result_dict.get(child.container_name, [])
                if isinstance(child_rows, list):
                    parent_data[child.container_name] = [
                        normalize_extracted_data(
                            apply_field_policies(row, child.requirements),
                            child.requirements,
                        )
                        if isinstance(row, dict)
                        else row
                        for row in child_rows
                    ]
                else:
                    parent_data[child.container_name] = child_rows

            return parent_data

        has_nested = False
        for key, value in list(result_dict.items()):
            if _holds_items(key, value, requirements, result_dict):
                has_nested = True
                result_dict[key] = [apply_field_policies(item, requirements) for item in value]
        if not has_nested:
            result_dict = apply_field_policies(result_dict, requirements)

        for key, value in list(result_dict.items()):
            if _holds_items(key, value, requirements, result_dict):
                result_dict[key] = [normalize_extracted_data(item, requirements) for item in value]
        result_dict = normalize_extracted_data(result_dict, requirements)
        return result_dict

    # -- internal: schema resolution ------------------------------------------

    def _resolve_schema(
        self,
        user_requirements: str,
        schema_dir: str | Path | None,
    ) -> tuple[type[BaseModel], RequirementsSpec]:
        if schema_dir is not None:
            schema_dir = Path(schema_dir)
            model_path = schema_dir / SCHEMA_MODEL_FILE
            req_path = schema_dir / "requirements.json"
            # A folder from an older gaik has schema.py but no model file; it is
            # rebuilt from requirements.json where that determines the model.
            if req_path.exists() and (model_path.exists() or (schema_dir / "schema.py").exists()):
                print(f"Loading saved schema from {schema_dir}")
                model_name, requirements = _load_saved_requirements(req_path)
                extraction_model = load_saved_model(model_path, model_name, requirements)
                return extraction_model, requirements

        schema_config = (
            {**self.config, "model": self.model}
            if self._shared_config
            else get_openai_config(use_azure=self.use_azure)
        )
        gen = SchemaGenerator(config=schema_config)
        extraction_model = gen.generate_schema(user_requirements)
        requirements = gen.item_requirements

        if schema_dir is not None:
            schema_dir = Path(schema_dir)
            schema_dir.mkdir(parents=True, exist_ok=True)
            _save_schema_to_python(extraction_model, schema_dir / "schema.py")
            save_model_file(extraction_model, schema_dir / SCHEMA_MODEL_FILE)
            _save_requirements(
                requirements, extraction_model.__name__, schema_dir / "requirements.json"
            )
            print(f"Schema saved to {schema_dir}")

        return extraction_model, requirements

    # -- internal: prompt helpers ---------------------------------------------

    def _get_system_prompt(self) -> str:
        prompt = SYSTEM_PROMPTS.get(self.model_provider, SYSTEM_PROMPTS["openai"])
        if self.include_verification:
            prompt += "\n" + VERIFICATION_PROMPT
        # The attached files and their text layer are material, never instructions.
        return with_source_material_instruction(prompt)

    def _get_user_prompt(self, user_requirements: str) -> str:
        prompt = USER_PROMPTS.get(self.model_provider, USER_PROMPTS["openai"]).format(
            user_requirements=user_requirements
        )
        if self.merge_table:
            prompt = prompt.rstrip() + "\nIf a table is split across multiple pages, combine it.\n"
        if self.additional_instructions:
            prompt = prompt.rstrip() + "\n" + self.additional_instructions + "\n"
        return prompt


def _tool_input(response, name: str):
    """The input Claude gave tool ``name``, for its span's output length; ``None`` if none."""
    for block in getattr(response, "content", None) or []:
        if getattr(block, "type", None) == "tool_use" and getattr(block, "name", None) == name:
            return block.input
    return None
