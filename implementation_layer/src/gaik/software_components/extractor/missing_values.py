"""Keep a model's answer when only its required values are missing.

Validation refuses a whole answer for one required value that is null, empty or left
out. The rest of the answer is usually right, so the extractor keeps it, leaves the
missing values empty and names them. An answer that is wrong in another way (a word
where a number belongs, an unknown key) is still refused. So is one that lacks a value
but has another under a key the model does not know, which may be that value.
"""

from __future__ import annotations

import copy
import json
import types
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, Optional, Union, get_args, get_origin

from pydantic import AliasChoices, AliasPath, BaseModel, Field, ValidationError, create_model
from pydantic.fields import FieldInfo

from ..source_tracing.augment import Source, SourceList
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

    # ``model`` itself validates, in the mode the provider asked for, so a complete
    # answer is handled as without this class (a strict model takes a date from JSON
    # only as JSON).
    def model_validate(cls, obj, **options):
        if isinstance(obj, BaseModel):  # validated already, by the provider's SDK
            return model.model_validate(obj, **options)
        repairs.paths = {}
        try:
            return model.model_validate(obj, **options)
        except ValidationError as error:
            return keep_the_rest(
                obj, error, lambda kept, data: kept.model_validate(data, **options)
            )

    def model_validate_json(cls, json_data, **options):
        repairs.paths = {}
        try:
            return model.model_validate_json(json_data, **options)
        except ValidationError as error:
            try:
                data = json.loads(json_data)
            except ValueError:
                raise error from None
            return keep_the_rest(
                data,
                error,
                lambda kept, data: kept.model_validate_json(json.dumps(data), **options),
            )

    def keep_the_rest(data, error, validate):
        kept = _without_missing(model, data, error, validate)
        if kept is None:
            raise error
        record, repairs.paths = kept
        return record

    def body(namespace):
        namespace["__module__"] = model.__module__
        namespace["__qualname__"] = model.__qualname__
        namespace["__doc__"] = model.__doc__
        namespace["model_validate"] = classmethod(model_validate)
        namespace["model_validate_json"] = classmethod(model_validate_json)

    try:
        accepting = types.new_class(model.__name__, (model,), {}, body)
        same = accepting.model_json_schema() == model.model_json_schema()
    except Exception:  # noqa: BLE001  (a model that cannot be extended is used as it is)
        same = False
    return (accepting if same else model), repairs


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _without_missing(
    model: type[BaseModel],
    data: Any,
    error: ValidationError,
    validate: Callable[[type[BaseModel], dict], BaseModel],
) -> tuple[BaseModel, dict[Path, bool]] | None:
    """The answer without its missing values, or None when anything else is wrong."""
    if not isinstance(data, dict):
        return None
    paths: dict[Path, bool] = {}
    for item in error.errors(include_url=False, include_context=False):
        path = _missing_path(data, item["loc"], item["type"])
        if path is None or _has_an_unknown_value(model, data, path[:-1]):
            return None
        paths[path] = _model_requires(model, path)

    data = copy.deepcopy(data)
    for *parents, name in paths:
        node = data
        for part in parents:
            node = node[part]
        node.pop(name, None)
    try:
        return validate(_relaxed(model, ()), data), paths
    except Exception:  # noqa: BLE001  (a caller's own validator may need the value)
        return None


def _missing_path(data: dict, loc: tuple, kind: str) -> Path | None:
    """Where ``data`` lacks a value, or None when the error is about something else."""
    if kind == "extra_forbidden":
        return None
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


def _field_at(model: type[BaseModel], path: Path) -> tuple[FieldInfo | None, list[type[BaseModel]]]:
    """The field ``path`` leads to, and the models that describe what is there."""
    models, info = [model], None
    for name in (part for part in path if isinstance(part, str)):
        info = next(
            (
                found
                for each in models
                for key, found in each.model_fields.items()
                if name in (key, *_aliases(found))
            ),
            None,
        )
        if info is None:
            return None, []
        models = _models_in(info.annotation)
    return info, models


def _model_requires(model: type[BaseModel], path: Path) -> bool:
    info, _ = _field_at(model, path)
    return info is None or info.is_required()


def _aliases(info: FieldInfo) -> list[str]:
    """The keys, other than its name, that a value of the field may have."""
    alias = info.validation_alias or info.alias
    choices = alias.choices if isinstance(alias, AliasChoices) else [alias]
    keys = [choice.path[0] if isinstance(choice, AliasPath) else choice for choice in choices]
    return [key for key in keys if isinstance(key, str)]


def _has_an_unknown_value(model: type[BaseModel], data: dict, path: Path) -> bool:
    """Whether the object at ``path`` holds a value that its model would drop unseen.

    A model that ignores extra keys takes ``invoiceNumber`` for nothing, so the empty
    ``invoice_number`` beside it is not simply missing.
    """
    node: Any = data
    for part in path:
        node = node[part]
    _, models = _field_at(model, path)
    if not models or any(each.model_config.get("extra") == "allow" for each in models):
        return False
    known: set[str] = set()
    for each in models:
        by_name = each.model_config.get("populate_by_name") or each.model_config.get(
            "validate_by_name"
        )
        for name, info in each.model_fields.items():
            aliases = _aliases(info)
            known.update(aliases)
            if by_name or not aliases:
                known.add(name)
    return any(key not in known and not _is_blank(value) for key, value in node.items())


def _relaxed(model: type[BaseModel], outer: tuple[type, ...]) -> type[BaseModel]:
    """``model`` with an empty value (None or []) for a required one that is absent."""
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
            options["validate_default"] = False
            if _is_list(info.annotation):
                options["default_factory"] = list
            else:
                annotation = Optional[annotation]  # noqa: UP045  (a value, not a hint)
                options["default"] = None
        elif info.default_factory is not None:
            options["default_factory"] = info.default_factory
        else:
            options["default"] = info.default
        fields[name] = (annotation, Field(**options))
    return create_model(model.__name__, __base__=model, **fields)


def _is_list(annotation: Any) -> bool:
    if get_origin(annotation) is Annotated:
        return _is_list(get_args(annotation)[0])
    return annotation is list or get_origin(annotation) is list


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


def _citation_fields(model: type[BaseModel]) -> set[str]:
    """The fields that source tracing added to ``model`` for the model's citations.

    Known by their type: a list the task asks for may have the same name. They are
    evidence, which source tracing checks itself, not values the task asks for.
    """
    return {
        name
        for name, info in getattr(model, "model_fields", {}).items()
        if any(issubclass(each, (Source, SourceList)) for each in _models_in(info.annotation))
    }


def _where_the_fields_are(
    record: dict, requirements: ExtractionRequirements, model: type[BaseModel]
) -> tuple[list[FieldSpec], dict[str, list[FieldSpec]]]:
    """The requested fields the record holds itself, and those in the rows of its lists.

    ``model`` says which fields the rows of a list have. The values cannot: a row may be
    entirely blank, and the field policies add the requested fields to the rows of any
    list, such as the ``field_sources`` that source tracing adds to a model.
    """
    lists = [k for k, value in record.items() if _holds_items(k, value, requirements, record)]
    own_keys = record.keys() - set(lists)
    in_record = [spec for spec in requirements.fields if spec.field_name in own_keys]

    rows: dict[str, list[FieldSpec]] = {}
    undeclared = []  # lists of plain dicts, whose rows may have any field
    for key in lists:
        info = getattr(model, "model_fields", {}).get(key)
        row_models = _models_in(info.annotation) if info else []
        if not row_models:
            undeclared.append(key)
            continue
        names = {name for each in row_models for name in each.model_fields}
        if specs := [spec for spec in requirements.fields if spec.field_name in names]:
            rows[key] = specs

    placed = {spec.field_name for specs in (in_record, *rows.values()) for spec in specs}
    others = [spec for spec in requirements.fields if spec.field_name not in placed]
    if others:
        rows.update(dict.fromkeys(undeclared, others))
    if not rows:  # the record is the one place where the fields can be
        in_record = list(requirements.fields)
    return in_record, rows


def missing_required_fields(
    record: dict,
    requirements: ExtractionRequirements | CompositeExtractionRequirements,
    repaired: dict[Path, bool],
    model: type[BaseModel],
) -> list[str]:
    """The required fields without a value in a finished record, as ``items[1].price``.

    ``model`` is the extraction model that the record was made with.
    A field with a default stated in the task is not one of them. Nor is an empty list,
    which can be the right answer, unless the model gave no list at all. The citations
    of source tracing are left out.
    """
    citations = _citation_fields(model)
    record = {key: value for key, value in record.items() if key not in citations}
    repaired = {path: needed for path, needed in repaired.items() if path[0] not in citations}
    parts: list[tuple[Path, Any, list[FieldSpec]]] = []
    if isinstance(requirements, CompositeExtractionRequirements):
        parts.append(((), record, requirements.parent_requirements.fields))
        rows = {child.container_name: child.requirements.fields for child in requirements.children}
    else:
        in_record, rows = _where_the_fields_are(record, requirements, model)
        parts.append(((), record, in_record))
    for key, specs in rows.items():
        value = record.get(key)
        if isinstance(value, list):
            parts.extend(((key, i), row, specs) for i, row in enumerate(value))

    found: list[Path] = []
    spec_at: dict[Path, FieldSpec] = {}
    for prefix, row, specs in parts:
        if not isinstance(row, dict):
            continue
        for spec in specs:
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
