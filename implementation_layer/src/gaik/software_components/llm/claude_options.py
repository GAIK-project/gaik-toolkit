"""Claude's request rules, shared by gaik's Claude connector and LiteLLM.

Which models take an effort level or sampling options, the default output limit,
and the strict structured-output schema with the bounds it cannot carry. Imports
neither the Anthropic SDK nor LiteLLM, so either connector can use it alone.
"""

from __future__ import annotations

import copy
import math
import types
import typing
from typing import Any

from pydantic import BaseModel, ValidationError

from gaik.software_components.llm.base import FitToBounds

# The `output_config.effort` levels each model accepts (Foundry deployments use
# the same ids). A model or level not listed here is not sent the option.
_ALL_EFFORTS = ("low", "medium", "high", "xhigh", "max")
_EFFORT_BY_MODEL: dict[str, tuple[str, ...]] = {
    "claude-opus-4-5": ("low", "medium", "high"),
    "claude-opus-4-6": ("low", "medium", "high", "max"),
    "claude-sonnet-4-6": ("low", "medium", "high", "max"),
    "claude-opus-4-7": _ALL_EFFORTS,
    "claude-opus-4-8": _ALL_EFFORTS,
    "claude-opus-5": _ALL_EFFORTS,
    "claude-sonnet-5": _ALL_EFFORTS,
    "claude-fable": _ALL_EFFORTS,
    "claude-mythos": _ALL_EFFORTS,
}


def _is_family(model: str, prefixes: tuple[str, ...]) -> bool:
    """Match a model id to a family with a version boundary.

    ``claude-opus-5`` covers ``claude-opus-5`` and ``claude-opus-5-5`` but not
    ``claude-opus-50``.
    """
    return any(model == p or model.startswith(p + "-") for p in prefixes)


def _accepts_effort(model: str, effort: object) -> bool:
    levels = next((v for k, v in _EFFORT_BY_MODEL.items() if _is_family(model, (k,))), ())
    return effort in levels


# Models that answer 400 to `temperature`, `top_p` or `top_k` ("deprecated for
# this model"). Components such as DataExtractor send temperature=0 for
# determinism; on these models the only choice is not to send it.
_NO_SAMPLING_MODELS = (
    "claude-opus-4-7",
    "claude-opus-4-8",
    "claude-opus-5",
    "claude-sonnet-5",
    "claude-haiku-5",
    "claude-fable",
    "claude-mythos",
)
_SAMPLING_KEYS = ("temperature", "top_p", "top_k")

# Models that answer 400 to a forced tool_choice (`tool` or `any`).
_NO_FORCED_TOOL_MODELS = (
    "claude-opus-5-5",
    "claude-opus-5-6",
    "claude-sonnet-5-5",
    "claude-sonnet-5-6",
    "claude-fable-5-1",
    "claude-fable-5-2",
    "claude-mythos-5-1",
    "claude-mythos-5-2",
)

# Models that take `strict: true` on a tool. Others get the plain forced tool.
_STRICT_TOOL_MODELS = (
    "claude-fable",
    "claude-mythos",
    "claude-opus-5",
    "claude-opus-4-8",
    "claude-opus-4-5",
    "claude-opus-4-1",
    "claude-sonnet-5",
    "claude-haiku-5",
    "claude-haiku-4-5",
)

# Large structured outputs (a report section's facts and quotes) do not fit in
# 4096 tokens; 16000 stays under the SDK's limit for non-streaming requests.
DEFAULT_MAX_TOKENS = 16000


# Strict tool use rejects these with a 400 (Claude Sonnet 5.5: "For 'number'
# type, properties maximum, minimum are not supported").
_STRICT_UNSUPPORTED_KEYWORDS = frozenset(
    {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"}
    | {"minLength", "maxLength"}
)

# How a dropped bound is stated in the field's description instead.
_BOUND_NOTES = {
    "minLength": "At least {} characters.",
    "maxLength": "At most {} characters.",
    "minimum": "At least {}.",
    "exclusiveMinimum": "Greater than {}.",
    "maximum": "At most {}.",
    "exclusiveMaximum": "Less than {}.",
    "multipleOf": "A multiple of {}.",
}


_LITERAL_KEYWORDS = frozenset({"default", "const", "enum", "examples"})


def _bound_note(keyword: str, value: int | float) -> str:
    note = _BOUND_NOTES[keyword].format(value)
    return note.replace(" 1 characters.", " 1 character.")


def _strict_schema(node: Any) -> Any:
    """Copy a JSON schema into the shape strict tool use accepts.

    Strict mode needs every object closed (`additionalProperties: false`) with
    all its properties required. Optional fields stay nullable through their
    `anyOf` with null, so Pydantic still validates the answer. Numeric and
    string bounds are dropped and stated in the field's description instead;
    :func:`_within_dropped_bounds` fits an answer that still breaks one on a
    field marked :data:`FIT_TO_BOUNDS`, and any other field raises as before.
    """
    if isinstance(node, list):
        return [_strict_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    copied = {}
    for key, value in node.items():
        if key in ("properties", "$defs") and isinstance(value, dict):
            # Field and model names, not keywords: keep a field called "maximum".
            copied[key] = {name: _strict_schema(sub) for name, sub in value.items()}
        elif key in _LITERAL_KEYWORDS:
            # Values, not schemas: a default such as {"maximum": 5} stays as it is.
            copied[key] = value
        elif key not in _STRICT_UNSUPPORTED_KEYWORDS:
            copied[key] = _strict_schema(value)
    notes = [
        _bound_note(key, node[key])
        for key in _BOUND_NOTES
        if isinstance(node.get(key), int | float) and not isinstance(node.get(key), bool)
    ]
    node = copied
    if notes:
        description = node.get("description")
        node["description"] = " ".join(
            [description, *notes] if isinstance(description, str) and description else notes
        )
    if node.get("type") == "object" and "properties" in node:
        node["additionalProperties"] = False
        node["required"] = list(node["properties"])
    return node


def _fit(value: Any, kind: str, bound: Any) -> tuple[bool, Any]:
    """``value`` brought within a bound the strict schema could not carry.

    A string is cut to its maximum length and a number is moved to the nearest
    allowed value: the next integer for an integer bound (an ``int`` field), the
    next float otherwise. A minimum length or a multiple cannot be met without
    inventing data, so those are left to fail.
    """
    if kind == "string_too_long" and isinstance(value, str) and isinstance(bound, int):
        return True, value[:bound]
    if not isinstance(value, int | float) or isinstance(value, bool) or isinstance(bound, bool):
        return False, value
    if kind in ("greater_than_equal", "less_than_equal"):
        return True, bound
    if kind in ("greater_than", "less_than"):
        # Pydantic reports a float field's bound as a float, so an int bound
        # belongs to an int field, also when the answer was 0.0.
        if isinstance(bound, int):
            return True, bound + (1 if kind == "greater_than" else -1)
        toward = math.inf if kind == "greater_than" else -math.inf
        return True, math.nextafter(float(bound), toward)
    return False, value


_BOUND_ERRORS = {
    "string_too_long": "max_length",
    "greater_than_equal": "ge",
    "less_than_equal": "le",
    "greater_than": "gt",
    "less_than": "lt",
}


def _without_none(annotation: Any) -> Any:
    """``X`` for ``X | None`` (or ``Optional[X]``); anything else as it is."""
    if typing.get_origin(annotation) in (typing.Union, types.UnionType):
        members = [arg for arg in typing.get_args(annotation) if arg is not type(None)]
        if len(members) == 1:
            return members[0]
    return annotation


def _fits_to_bounds(model: type[BaseModel], loc: tuple) -> bool:
    """Whether ``loc`` names a field marked :data:`FIT_TO_BOUNDS`.

    The field is one of the model's own or of a model held directly (or as
    ``Model | None``) in one of its fields; a place in a list, a dict or another
    union is never fitted.
    """
    current: Any = model
    field = None
    for part in loc:
        current = _without_none(current)
        if not (
            isinstance(part, str) and isinstance(current, type) and issubclass(current, BaseModel)
        ):
            return False
        field = next(
            (info for name, info in current.model_fields.items() if part in (name, info.alias)),
            None,
        )
        if field is None:
            return False
        current = field.annotation
    return field is not None and any(isinstance(item, FitToBounds) for item in field.metadata)


def _within_dropped_bounds(
    response_format: type[BaseModel], error: ValidationError, data: Any
) -> tuple[Any, list[str]] | None:
    """``data`` with the values that break a dropped bound fitted to it, or None.

    The strict tool schema could not hold these bounds. Only a field marked
    :data:`FIT_TO_BOUNDS` (gaik's own explanation fields) is fitted: a caller's
    field, such as an invoice number or an amount, is never changed. Returns the
    fitted copy and the paths changed, or None when any error is another kind
    or on a field that is not marked.
    """
    errors = error.errors()
    if not isinstance(data, dict) or not all(
        e["type"] in _BOUND_ERRORS and _fits_to_bounds(response_format, e["loc"]) for e in errors
    ):
        return None
    fitted = copy.deepcopy(data)
    changed = []
    for e in errors:
        parent, node = None, fitted
        for part in e["loc"]:
            if not isinstance(node, dict) or part not in node:
                return None
            parent, node = node, node[part]
        bound = (e.get("ctx") or {}).get(_BOUND_ERRORS[e["type"]])
        ok, value = _fit(node, e["type"], bound)
        if parent is None or not ok:
            return None
        parent[e["loc"][-1]] = value
        changed.append(".".join(str(part) for part in e["loc"]))
    return fitted, changed
