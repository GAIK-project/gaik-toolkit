"""The JSON schema Gemini takes for a structured reply, from a Pydantic model."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


def gemini_schema(model_cls: type[BaseModel]) -> dict[str, Any]:
    """Convert a Pydantic model to a Gemini-compatible JSON schema.

    Strips fields that Gemini's ``response_schema`` rejects
    (``additionalProperties``, ``title``, ``$defs``/``$ref``) and inlines
    any references the Pydantic generator emits for nested models.
    """

    raw = model_cls.model_json_schema()
    defs = raw.get("$defs") or raw.get("definitions") or {}

    def clean(node: Any, resolving: frozenset[str] = frozenset()) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                ref = node["$ref"].split("/")[-1]
                if ref in resolving:
                    raise ValueError(
                        "Recursive schemas are not supported by GoogleProvider: " + ref
                    )
                if ref not in defs:
                    raise ValueError("Unresolved GoogleProvider schema reference: " + ref)
                return clean(defs[ref], resolving | {ref})
            result: dict[str, Any] = {}
            for key, value in node.items():
                if key in {"additionalProperties", "$defs", "definitions"}:
                    continue
                # Pydantic emits a metadata "title" string in every schema node.
                # A user field literally named ``title`` is a dict subschema,
                # not a string — keep those untouched.
                if key == "title" and isinstance(value, str):
                    continue
                result[key] = clean(value, resolving)
            return result
        if isinstance(node, list):
            return [clean(item, resolving) for item in node]
        return node

    return clean(raw)
