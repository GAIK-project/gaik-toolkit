"""Keep a model's answer when only its required values are missing.

Validation refuses a whole answer for one required value that is null, empty or left
out. The rest of the answer is usually right, so the extractor keeps it, leaves the
missing values empty and names them. An answer that is wrong in another way (a word
where a number belongs, an unknown key) is still refused.
"""

from __future__ import annotations

import copy
import types
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, Optional, Union, get_args, get_origin

from pydantic import BaseModel, Field, ValidationError, create_model, model_validator

from .schema import (
    _LIST_FIELD_TYPES,
    CompositeExtractionRequirements,
    ExtractionRequirements,
    FieldSpec,
    _holds_items,
    _normalize_explicit_default,
)

Path = tuple[str | int, ...]


@dataclass
class Repairs:
    """The values an answer lacked: each one's path, and whether the model requires it."""

    paths: dict[Path, bool] = field(default_factory=dict)


def accept_missing_values(model: type[BaseModel]) -> tuple[type[BaseModel], Repairs]:
    """``model`` for the request, accepting an answer whose values are only missing.

    The returned class sends the same JSON schema. After an answer is validated, the
    ``Repairs`` say what it lacked; no paths means it passed as it was. A model whose
    schema would change comes back as it is, and then a missing value still raises.
    """
    repairs = Repairs()

    def keep_the_rest(cls, data, handler):
        repairs.paths = {}
        try:
            return handler(data)
        except ValidationError as error:
            kept = _without_missing(model, data, error)
            if kept is None:
                raise
            record, repairs.paths = kept
            return record

    try:
        accepting = create_model(
            model.__name__,
            __base__=model,
            __doc__=model.__doc__,
            __module__=model.__module__,
            __validators__={"keep_the_rest": model_validator(mode="wrap")(keep_the_rest)},
        )
        same = accepting.model_json_schema() == model.model_json_schema()
    except Exception:  # noqa: BLE001  (a model that cannot be extended is used as it is)
        same = False
    return (accepting if same else model), repairs


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _without_missing(
    model: type[BaseModel], data: Any, error: ValidationError
) -> tuple[BaseModel, dict[Path, bool]] | None:
    """The answer without its missing values, or None when anything else is wrong."""
    if not isinstance(data, dict):
        return None
    paths: dict[Path, bool] = {}
    for item in error.errors(include_url=False, include_context=False):
        path = _missing_path(data, item["loc"], item["type"])
        if path is None:
            return None
        paths[path] = _model_requires(model, path)

    data = copy.deepcopy(data)
    for *parents, name in paths:
        node = data
        for part in parents:
            node = node[part]
        node.pop(name, None)
    try:
        return _relaxed(model, ()).model_validate(data), paths
    except Exception:  # noqa: BLE001  (a caller's own validator may need the value)
        return None


def _missing_path(data: dict, loc: tuple, kind: str) -> Path | None:
    """Where ``data`` lacks a value, or None when the error is about something else."""
    node: Any = data
    path: list[str | int] = []
    for position, part in enumerate(loc):
        if (isinstance(node, dict) and part in node) or (
            isinstance(node, list) and isinstance(part, int) and part < len(node)
        ):
            node = node[part]
            path.append(part)
        elif kind == "missing" and position == len(loc) - 1 and isinstance(node, dict):
            return (*path, part)
        # Any other part names a branch of a union, which the data does not have.
    if kind == "missing" or not path or isinstance(path[-1], int):
        return None
    return tuple(path) if _is_blank(node) else None


def _models_in(annotation: Any) -> list[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    if get_origin(annotation) is Literal:
        return []
    return [model for arg in get_args(annotation) for model in _models_in(arg)]


def _model_requires(model: type[BaseModel], path: Path) -> bool:
    models = [model]
    info = None
    for name in (part for part in path if isinstance(part, str)):
        info = next(
            (
                found
                for each in models
                for key, found in each.model_fields.items()
                if name in (key, found.alias, found.validation_alias)
            ),
            None,
        )
        if info is None:
            return True
        models = _models_in(info.annotation)
    return info is None or info.is_required()


def _relaxed(model: type[BaseModel], outer: tuple[type, ...]) -> type[BaseModel]:
    """``model`` with None for a required value that is absent; the others keep their rules."""
    if model in outer:  # a model that holds itself
        return model
    fields: dict[str, Any] = {}
    for name, info in model.model_fields.items():
        annotation = _with_relaxed_models(info.annotation, (*outer, model))
        if not info.is_required() and annotation is info.annotation:
            continue
        if info.metadata:
            annotation = Annotated[(annotation, *info.metadata)]  # type: ignore[assignment]
        options: dict[str, Any] = {
            "alias": info.alias,
            "validation_alias": info.validation_alias,
            "serialization_alias": info.serialization_alias,
            "discriminator": info.discriminator,
            "exclude": info.exclude,
        }
        if info.is_required():
            annotation = Optional[annotation]  # noqa: UP045  (annotation is a value here)
            options.update(default=None, validate_default=False)
        elif info.default_factory is not None:
            options["default_factory"] = info.default_factory
        else:
            options["default"] = info.default
        fields[name] = (annotation, Field(**options))
    return create_model(model.__name__, __base__=model, **fields)


def _with_relaxed_models(annotation: Any, outer: tuple[type, ...]) -> Any:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _relaxed(annotation, outer)
    if not _models_in(annotation):
        return annotation
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin is Annotated:
        return Annotated[(_with_relaxed_models(args[0], outer), *args[1:])]  # type: ignore[return-value]
    args = tuple(_with_relaxed_models(arg, outer) for arg in args)
    return Union[args] if origin in (Union, types.UnionType) else origin[args]  # noqa: UP007


def _name(path: Path) -> str:
    """``("items", 1, "price")`` as ``items[1].price``."""
    text = ""
    for part in path:
        text += f"[{part}]" if isinstance(part, int) else f".{part}" if text else part
    return text


def _wants_a_value(spec: FieldSpec) -> bool:
    return spec.required and not _normalize_explicit_default(spec)[0]


def missing_required_fields(
    record: dict,
    requirements: ExtractionRequirements | CompositeExtractionRequirements,
    repaired: dict[Path, bool],
) -> list[str]:
    """The required fields without a value in a finished record, as ``items[1].price``.

    A field with a default stated in the task is not one of them. Nor is an empty list,
    which can be the right answer, unless the model gave no list at all.
    """
    parts: list[tuple[Path, Any, ExtractionRequirements]] = []
    if isinstance(requirements, CompositeExtractionRequirements):
        parts.append(((), record, requirements.parent_requirements))
        rows = {child.container_name: child.requirements for child in requirements.children}
    else:
        rows = {
            key: requirements
            for key, value in record.items()
            if _holds_items(key, value, requirements, record)
        }
        if not rows:
            parts.append(((), record, requirements))
    for key, specs in rows.items():
        value = record.get(key)
        if isinstance(value, list):
            parts.extend(((key, i), row, specs) for i, row in enumerate(value))

    found: list[Path] = []
    spec_at: dict[Path, FieldSpec] = {}
    for prefix, row, specs in parts:
        if not isinstance(row, dict):
            continue
        for spec in specs.fields:
            path = (*prefix, spec.field_name)
            spec_at[path] = spec
            if (
                _wants_a_value(spec)
                and spec.field_type not in _LIST_FIELD_TYPES
                and _is_blank(row.get(spec.field_name))
            ):
                found.append(path)
    for path, model_requires in repaired.items():
        spec = spec_at.get(path)
        if path not in found and (_wants_a_value(spec) if spec else model_requires):
            found.append(path)
    return [_name(path) for path in found]
