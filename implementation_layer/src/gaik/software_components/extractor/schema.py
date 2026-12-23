"""
Dynamic Schema Extraction with Structured Outputs

Schema.py extracts structured data from documents using LLMs,
automatically generates Pydantic schemas from natural language requirements, and
extracts type-safe data with validation.

Main Interface:
    from schema_generator import SchemaGenerator

    generator = SchemaGenerator(use_azure=True)
    results = generator.extract(
        user_requirements="Extract invoice number and total...",
        documents=["document text"]
    )
"""

from __future__ import annotations

import bisect
import copy
import math
import re
import time
import types
import unicodedata
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as _dc_field
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Annotated, Literal, Union, get_args, get_origin

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    WithJsonSchema,
    constr,
    create_model,
    field_validator,
    model_validator,
)

from gaik.observability import (
    UsageRecord,
    build_usage_record,
    measure_duration,
    openai_usage_to_dict,
)
from gaik.observability.tracing import llm_span, provider_of, record_request, record_response

# Import shared configuration
from gaik.software_components.config import get_openai_config
from gaik.software_components.llm.base import ProviderClient, UsageCounter, usage_since
from gaik.software_components.llm.blocked import checked_openai
from gaik.software_components.llm.factory import build_compat_client
from gaik.software_components.llm.parameters import _accepts_effort_none, normalize_chat_kwargs
from gaik.software_components.llm.retries import with_retries

# -----------------------------------------------------------------------------
# Setup
# -----------------------------------------------------------------------------

SYSTEM_PARSER = (
    "You convert text into strictly structured data according to the provided schema. "
    "Never invent values. If a value is uncertain or missing, use the field's default "
    "value (empty string for text fields, null for numeric fields). "
    "Do not include explanations or extra keys or extra fields."
)

# -----------------------------------------------------------------------------
# Retry & call helpers
# -----------------------------------------------------------------------------


def _with_retries(call, tries: int = 4):
    """Return ``call()``, trying up to ``tries`` times in all.

    A transient failure (429, 5xx, a timeout, a lost connection) is tried again by
    ``llm.retries.with_retries``; a refused request is raised at once. Strict schemas
    cannot express every local rule (e.g. a non-empty enum or unique field names), so
    a sampled answer occasionally fails them: such an answer is asked for once more.
    """
    calls = 0

    def counted():
        nonlocal calls
        calls += 1
        return call()

    try:
        return with_retries(counted, tries=tries)
    except ValidationError:
        if calls >= tries:
            raise
        # The waits go on from where they were (2, 4 s after one used try), not from 1 s.
        used = calls
        return with_retries(
            counted, tries=tries - used, sleep=lambda seconds: time.sleep(seconds * 2**used)
        )


class _ParsedMessage:
    def __init__(self, parsed: BaseModel):
        self.parsed = parsed


class _ParsedChoice:
    def __init__(self, parsed: BaseModel):
        self.message = _ParsedMessage(parsed)


class _ParsedShim:
    """OpenAI-completion-shaped wrapper around a parsed Pydantic instance.

    Lets non-OpenAI providers (Anthropic, Google) reuse the same caller code
    that does ``resp.choices[0].message.parsed``.
    """

    def __init__(self, parsed: BaseModel, usage: dict[str, int] | None = None):
        self.choices = [_ParsedChoice(parsed)]
        self.usage = _usage_object(usage) if usage else None


def _pricing_provider(client) -> str:
    """The provider a usage record is priced under: the client's own through gaik's
    LLM layer (litellm, anthropic, google, ...), "openai" for the raw OpenAI/Azure SDK."""
    return client.provider if isinstance(client, ProviderClient) else "openai"


def _usage_object(usage: dict[str, int]) -> SimpleNamespace:
    """``usage`` as the SDK's usage object, which ``openai_usage_to_dict`` reads."""
    # A provider may give both the chat names and the Responses names of one count.
    total = usage.get("total_tokens") or (
        (usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        + (usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    )
    return SimpleNamespace(**{**usage, "total_tokens": total})


def _sampling_kwargs(
    temperature: float | None, reasoning_effort: str | None
) -> dict[str, float | str]:
    """The sampling half of a ``parse`` call, with either half omittable.

    ``temperature`` and ``reasoning_effort`` are coupled on the gpt-5.x
    reasoning deployments, so they are resolved together rather than
    independently. A custom temperature is accepted only while reasoning
    effort is ``"none"``; under any active effort (``low``/``medium``/
    ``high``/``max``) the API rejects it outright::

        Unsupported value: 'temperature' does not support 0 with this model.
        Only the default (1) value is supported.

    A parameter set to ``None`` is left out of the request entirely, which is
    what the API requires — sending ``null`` is not the same as not sending it.
    """
    kwargs: dict[str, float | str] = {}
    if temperature is not None:
        kwargs["temperature"] = temperature
    if reasoning_effort is not None:
        kwargs["reasoning_effort"] = reasoning_effort
    return kwargs


def _parse_with(
    *,
    client,
    model: str,
    messages: list[dict],
    response_format: type[BaseModel],
    temperature: float | None = 0.0,
    reasoning_effort: str | None = None,
    config: dict | None = None,
):
    """
    Wraps client.beta.chat.completions.parse in a retry + deterministic settings.

    Accepts either a raw OpenAI/Azure client or a ``ProviderClient`` adapter
    (from ``gaik.software_components.llm``). Returns an object with a
    ``.choices[0].message.parsed`` shape in both cases.

    Args:
        client: OpenAI or AzureOpenAI client instance, or a ProviderClient
        model: Model name to use
        messages: Messages to send
        response_format: Pydantic model for structured output
        temperature: Sampling temperature. Defaults to ``0`` — the same
            requirements should yield the same schema. ``None`` omits it.
        reasoning_effort: Reasoning effort for a reasoning deployment.
            Defaults to ``None`` (not sent), which is required by the
            non-reasoning models that reject the parameter. See
            :func:`_sampling_kwargs` for why the two are set as a pair: to run
            a gpt-5.x reasoning deployment, either pair ``"none"`` with an
            explicit temperature to keep determinism, or pass an active effort
            with ``temperature=None``.
    """
    if isinstance(client, ProviderClient):
        # Temperature is shared by the text adapters. Reasoning effort reaches
        # the OpenAI-shaped ones and Anthropic, whose adapter maps it to
        # `output_config.effort` where the model takes it; Google has its own.
        provider_effort = (
            reasoning_effort
            if client.provider
            in {
                "openai",
                "azure",
                "openai_compatible",
                "aitta",
                "litellm",
                "anthropic",
                "anthropic_foundry",
            }
            else None
        )
        sampling = _sampling_kwargs(temperature, provider_effort)
        # chat_parsed returns only the model; the client's running count gives the
        # tokens of this call and its retries. Calls on the same client from other
        # threads at the same moment would be counted here too.
        counter = getattr(client, "usage", None)
        if not isinstance(counter, UsageCounter):
            counter = None
        before = counter.snapshot() if counter is not None else None
        parsed = _with_retries(
            lambda: client.chat_parsed(
                messages=messages,
                response_format=response_format,
                model=model,
                **sampling,
            )
        )
        usage = usage_since(before, counter.snapshot()) if counter is not None else None
        return _ParsedShim(parsed, usage)
    sampling = _sampling_kwargs(temperature, reasoning_effort)
    sampling = normalize_chat_kwargs(model, {"top_p": 1.0, **sampling}, config=config)
    record_request(sampling)

    def parse():
        response = checked_openai(client).beta.chat.completions.parse(
            model=model,
            messages=messages,
            response_format=response_format,
            timeout=(config or {}).get("timeout", 30),
            **sampling,
        )
        record_response(response)  # each attempt's tokens, on the caller's llm_span
        return response

    return _with_retries(parse)


def _schema_effort(
    *,
    client,
    model: str,
    config: dict | None,
    temperature: float | None,
    reasoning_effort: str | None,
) -> str | None:
    """The reasoning effort a requirements parse sends.

    GPT-6 and GPT-5.6 reason unless told not to, and while they reason the
    compatibility layer drops ``temperature``. Reasoning with free sampling made the
    requirements parse keep only the first field of a task, or of a child list, in
    some calls, with no error (issue #94). So when the caller asks for a temperature
    and sets no effort, in the call or in the config, a model known to accept
    ``"none"`` (GPT-6 Sol/Luna, GPT-5.6 Sol/Luna/Terra) gets ``"none"`` and the
    temperature (``0`` by default) applies. An effort the caller sets is sent as
    given, and ``temperature=None`` leaves the model's own default. Other models,
    including GPT-6 Astra, gpt-6-rosalind and gpt-6.x, which reject ``"none"``, get
    no effort, as before. Structure detection does not use this; see
    :func:`detect_structure_type`.
    """
    if reasoning_effort is not None or temperature is None:
        return reasoning_effort
    if isinstance(client, ProviderClient):
        # An adapter builds the request from its own config, which may set the
        # effort or the family of a deployment alias; decide on that config.
        adapter_config = getattr(client, "_config", None)
        settings = adapter_config if isinstance(adapter_config, dict) else config or {}
        provider = client.provider
    else:
        settings = config or {}
        provider = settings.get("provider")
    if settings.get("reasoning_effort") is not None:
        return None
    accepted = _accepts_effort_none(model, settings)
    if provider == "litellm":
        # LiteLLM also checks "none" against the routed name and refuses an alias
        # such as azure/gpt-6-luna-prod before the request: both must accept it.
        accepted = accepted and _accepts_effort_none(model)
    return "none" if accepted else None


# -----------------------------------------------------------------------------
# Fixed schema for parsing the user's extraction requirements
# -----------------------------------------------------------------------------

AllowedTypes = Literal["str", "int", "float", "bool", "list[str]", "date", "decimal", "list[dict]"]
NUMERIC_FIELD_TYPES = {"int", "float", "decimal"}
RequirementsParseMode = Literal["normal", "repeated_item"]

# Letters that Unicode does not decompose into an ASCII letter and a mark.
_LETTER_FOLDS = {
    "ß": "ss",
    "æ": "ae",
    "œ": "oe",
    "ø": "o",
    "ł": "l",
    "đ": "d",
    "ð": "d",
    "þ": "th",
    "ı": "i",
    "ħ": "h",
    "ŧ": "t",
    "ŋ": "ng",
}


def _fold_letters(text: str) -> str:
    """``text`` with each letter written in ASCII where it has an ASCII form.

    ``ä`` becomes ``a``, ``ß`` ``ss`` and ``ø`` ``o``; combining marks are dropped.
    Digits, symbols and letters without an ASCII form (``ж``, ``名``) are kept.
    """
    out: list[str] = []
    for char in text:
        if char.isascii():
            out.append(char)
        elif unicodedata.combining(char):
            continue
        elif not unicodedata.category(char).startswith("L"):
            out.append(char)
        elif char.lower() in _LETTER_FOLDS:
            folded = _LETTER_FOLDS[char.lower()]
            out.append(folded.upper() if char.isupper() else folded)
        else:
            plain = "".join(
                c for c in unicodedata.normalize("NFKD", char) if not unicodedata.combining(c)
            )
            out.append(plain if plain.isascii() else char)
    return "".join(out)


def _split_camel_case(name: str) -> str:
    """Put an underscore where a camelCase word starts: ``dueDate`` -> ``due_Date``.

    A word starts at a capital after a lowercase letter, and an acronym ends
    before a capitalized word: ``HTTPStatus`` -> ``HTTP_Status``, ``pHValue`` ->
    ``pH_Value``. No split leaves a one-letter piece, so a one-letter prefix or
    suffix stays in its word: ``iPhone``, ``pH``, ``MHz``, ``MWh`` and ``GmbH``
    are one word each, and ``USt-IdNr.`` is ``USt-Id_Nr.``.
    """

    def starts_word(index: int) -> bool:
        before, char = name[index - 1], name[index]
        after = name[index + 1 : index + 2]
        return char.isupper() and (before.islower() or (before.isupper() and after.islower()))

    # Where a word could start after each position.
    next_start = [len(name)] * len(name)
    upcoming = len(name)
    for index in range(len(name) - 1, -1, -1):
        next_start[index] = upcoming
        if index and starts_word(index):
            upcoming = index
    out: list[str] = []
    # The piece before a split runs from the last split, or from the last
    # character that is not a letter or digit; the piece after it to the next
    # place a word could start.
    piece_start = 0
    for index, char in enumerate(name):
        if not char.isalnum():
            piece_start = index + 1
        elif (
            index
            and starts_word(index)
            and index - piece_start >= 2
            and next_start[index] - index >= 2
            and name[index + 1].isalnum()
        ):
            out.append("_")
            piece_start = index
        out.append(char)
    return "".join(out)


def field_key(name: str) -> str:
    """The key a field name gets in a schema and in the extracted data.

    The key is lowercase ASCII snake_case: a camelCase name is split into its
    words (``dueDate`` -> ``due_date``, while ``iPhone`` and ``pH`` stay one
    word), letters are written in ASCII (``toimituspäivämäärä`` ->
    ``toimituspaivamaara``, ``Größe`` -> ``grosse``, ``Łódź`` -> ``lodz``), and
    every run of other characters becomes one underscore. A name that is
    already lowercase ASCII snake_case is its own key, and a key is its own key.

    Different names can share a key (``sää`` and ``saa``, ``dueDate`` and
    ``due_date``). :class:`ExtractionRequirements` refuses two fields with one
    key, so use this function to check names, or to map keys in extracted data
    back to the names they came from. The result can be empty or start with a
    digit; :class:`FieldSpec` refuses such a name.
    """
    # Composed first, so a combining accent does not hide a capital: "déjàVu"
    # gets one key however its accents are encoded.
    composed = unicodedata.normalize("NFC", name or "")
    folded = _fold_letters(_split_camel_case(composed).lower())
    return re.sub(r"[^a-z0-9]+", "_", folded).strip("_")


def _refuse_reserved_key(key: str) -> None:
    """Refuse a key Pydantic will not take as a field of the extraction model.

    Pydantic refuses "model_dump" and "model_validate" there and reads
    "model_config" as settings: say so where the name is given ("modelDump" has
    this key too), not when the model is built.
    """
    if key == "model_config" or (
        key.startswith(("model_dump", "model_validate")) and hasattr(BaseModel, key)
    ):
        raise ValueError(f"field_name {key!r} is reserved by Pydantic; rename the field")


class FieldSpec(BaseModel):
    """Specification for a single field to extract."""

    field_name: str = Field(description="Field identifier in lowercase_with_underscores format")
    field_type: AllowedTypes = Field(description="Type of the field")
    description: str
    required_in_output: bool = Field(
        default=True, description="Must this key appear in every output object?"
    )
    nullable: bool = Field(default=False, description="Is None an allowed value?")
    enum: list[str] | None = Field(default=None, description="Allowed values (if enumerated)")
    default: str | None = Field(default=None, description="Fallback value from the task")
    has_explicit_default: bool = Field(
        default=False, description="True when the task explicitly stated a default"
    )
    required: bool = True
    pattern: str | None = Field(default=None, description="Regex to validate strings (optional)")
    format: str | None = Field(
        default=None, description="Output format (e.g., date strftime format)"
    )

    @model_validator(mode="before")
    @classmethod
    def _compat_required_to_nullable(cls, data):
        if isinstance(data, dict) and "required" in data and "nullable" not in data:
            data["nullable"] = not data["required"]
        return data

    @model_validator(mode="after")
    def _sync_required_from_policy(self):
        self.required = self.required_in_output and not self.nullable
        return self

    @field_validator("field_name")
    @classmethod
    def _snake_case(cls, v: str) -> str:
        # The name becomes its key (see field_key): ASCII letters, so
        # "toimituspäivämäärä" is "toimituspaivamaara", not "toimitusp_iv_m_r",
        # and camelCase split, so "dueDate" is "due_date".
        v2 = field_key(v)
        if not re.match(r"^[a-z][a-z0-9_]*$", v2 or ""):
            raise ValueError("field_name must be snake_case and start with a letter")
        _refuse_reserved_key(v2)
        return v2

    @field_validator("enum")
    @classmethod
    def _enum_nonempty(cls, v: list[str] | None) -> list[str] | None:
        # A strict schema cannot say "omit when empty", and open models (Gemma,
        # Qwen, gpt-oss on Aitta) answer ``"enum": []`` for a field without
        # choices. That means "no enum": rejecting it cost a retry per field set.
        return v or None


class ExtractionRequirements(BaseModel):
    """Parsed extraction requirements from user input."""

    use_case_name: str
    fields: list[FieldSpec]

    @field_validator("fields")
    @classmethod
    def _unique_names(cls, fields: list[FieldSpec]) -> list[FieldSpec]:
        seen = set()
        for f in fields:
            if f.field_name in seen:
                # Two names with one key ("sää" and "saa") would write one key.
                raise ValueError(
                    f"Duplicate field_name: {f.field_name} (two fields have this key; "
                    "see field_key)"
                )
            seen.add(f.field_name)
        return fields


class ChildRequirements(BaseModel):
    """Parsed requirements for one repeated child collection."""

    container_name: str
    container_description: str
    requirements: ExtractionRequirements
    nullable: bool = Field(
        default=False,
        description=(
            "The collection may be null instead of a list, as the task allowed for the "
            "list field it was parsed from. Otherwise it is a list, empty when there are "
            "no rows."
        ),
    )


class CompositeExtractionRequirements(BaseModel):
    """Requirements for one parent record with one or more repeated child collections."""

    structure_type: Literal["parent_with_nested_list"] = "parent_with_nested_list"
    parent_requirements: ExtractionRequirements
    children: list[ChildRequirements]

    @property
    def child_container_name(self) -> str:
        """Backward-compat shim — returns the first child's container name."""
        return self.children[0].container_name if self.children else ""

    @property
    def child_requirements(self) -> ExtractionRequirements:
        """Backward-compat shim — returns the first child's requirements."""
        return (
            self.children[0].requirements
            if self.children
            else ExtractionRequirements(fields=[], use_case_name="")
        )


# -----------------------------------------------------------------------------
# Structure Detection for Nested vs Flat Schemas
# -----------------------------------------------------------------------------


class ChildContainerSpec(BaseModel):
    """Metadata for one repeated child collection identified by detect_structure_type."""

    container_name: str = Field(description="snake_case field name for the list")
    container_description: str = Field(description="Description of this child collection")


class StructureAnalysis(BaseModel):
    """Analysis of whether the extraction requires nested or flat structure."""

    structure_type: Literal["flat", "nested_list", "parent_with_nested_list"] = Field(
        description=(
            "Type of structure: 'flat' for one object, 'nested_list' for only "
            "repeated records, or 'parent_with_nested_list' for one parent "
            "object plus one or more repeated child collections"
        )
    )
    parent_container_name: str = Field(
        description="Name for the parent container (e.g., 'items', 'records', 'entries')"
    )
    parent_description: str = Field(description="Description of what the parent container holds")
    item_description: str = Field(
        description="Description of extraction requirements for each individual item (if nested)"
    )
    parent_fields_description: str = Field(
        default="",
        description=(
            "For parent_with_nested_list: extraction requirements for fields that "
            "occur once per document/entity"
        ),
    )
    child_container_name: str = Field(
        default="",
        description=(
            "For parent_with_nested_list: snake_case name of the repeated child collection field"
        ),
    )
    child_container_description: str = Field(
        default="",
        description="For parent_with_nested_list: description of the child collection",
    )
    child_fields_description: str = Field(
        default="",
        description=(
            "For parent_with_nested_list: extraction requirements for one repeated "
            "child row/item/record"
        ),
    )
    child_containers: list[ChildContainerSpec] = Field(
        default=[],
        description=(
            "For parent_with_nested_list: ALL distinct repeated child collections. "
            "Each entry names one repeated section. Must have at least one entry "
            "when structure_type is parent_with_nested_list."
        ),
    )
    reasoning: str = Field(description="Brief explanation of why this structure was chosen")


# Legacy schema classification prompt
#
# Analyze the extraction requirements and choose PARENT_WITH_NESTED_LIST when
# document-level fields are combined with one or more repeated collections of
# rows/items/entries/events/findings/records. Choose NESTED_LIST when the
# document contains repeated rows/items/records without separate common fields.
# Choose FLAT for one record or entity per document and for summary/aggregate
# extraction. Treat "for each X" as flat when X is the document and nested when
# X identifies multiple items in the document. When headings combine common or
# header fields with line items/rows/records/events/actions/findings, choose
# PARENT_WITH_NESTED_LIST and include every repeated section in child_containers.
# This prompt did not distinguish scalar lists from repeated object records, so
# newer reasoning models could incorrectly turn fields such as list[str] tasks,
# attachments, or remarks into nested child models.


def _build_structure_classification_prompt(user_description: str) -> str:
    """Build the single prompt used to classify the extraction output shape."""
    return (
        "Analyze the following extraction requirements and determine the output "
        "structure.\n\n"
        "FIRST DISTINGUISH SCALAR LISTS FROM REPEATED OBJECTS.\n\n"
        "SCALAR LIST:\n"
        "- Each element is one primitive value, such as a string, number, date, "
        "or code.\n"
        "- Examples include lists of tasks, filenames, tags, remarks, identifiers, "
        "event descriptions, work phases, or attachment names.\n"
        "- A scalar list remains a field within a FLAT object.\n"
        "- Any number of scalar-list fields may exist without making the schema "
        "nested.\n"
        "- Wording such as 'a list of tasks', 'mentioned attachments', or 'events "
        "that occurred' does not by itself imply repeated objects.\n\n"
        "REPEATED OBJECT:\n"
        "- Each element is a record with its own named properties.\n"
        "- This is normally expressed as 'For each line item, extract item number, "
        "quantity, and price' or 'For each revision, extract revision number, date, "
        "and description'.\n"
        "- Use a child model only when the task defines fields belonging to each "
        "repeated item.\n"
        "- Do not create a child object containing only a duplicate of its container, "
        "such as tasks: [{'tasks': '...'}]. Use tasks: ['...'] instead.\n\n"
        "Choose FLAT when:\n"
        "- The output represents one document or entity.\n"
        "- It contains scalar fields, scalar-list fields, or both.\n"
        "- It may contain multiple scalar lists.\n"
        "- It extracts summary or aggregate information from one document.\n\n"
        "Choose NESTED_LIST when:\n"
        "- The root output consists only of repeated objects.\n"
        "- Each repeated object has explicitly stated per-item fields.\n"
        "- There are no separate document-level or header fields.\n\n"
        "Choose PARENT_WITH_NESTED_LIST when:\n"
        "- The output contains document-level or header fields.\n"
        "- It also contains at least one repeated object collection with explicitly "
        "stated per-item fields.\n"
        "- Scalar-list fields remain parent fields and must not be added to "
        "child_containers.\n\n"
        "IMPORTANT RULES:\n"
        "- Do not infer nesting from plural field names.\n"
        "- Words such as items, events, findings, actions, attachments, tasks, or "
        "records do not alone imply repeated objects.\n"
        "- Include only genuine repeated-object collections in child_containers.\n"
        "- Keep scalar lists in parent_fields_description.\n"
        "- When structure is ambiguous and no per-item fields are explicitly stated, "
        "prefer FLAT.\n\n"
        "FLAT example:\n"
        "- Project name\n"
        "- Tasks: a list of work tasks\n"
        "- Attachments: mentioned filenames\n"
        "Result: one flat object containing tasks: list[str] and attachments: "
        "list[str].\n\n"
        "PARENT_WITH_NESTED_LIST example:\n"
        "Header fields: purchase order number and supplier.\n"
        "For each line item: item number, description, quantity, and price.\n"
        "Result: one parent object containing a list of structured line-item "
        "objects.\n\n"
        "NESTED_LIST example:\n"
        "For each inspection: inspection date, inspector, and result.\n"
        "Result: a root list of structured inspection objects.\n\n"
        "Populate parent_fields_description with all parent scalar and scalar-list "
        "fields. Populate child_containers only for repeated objects; include every "
        "genuine repeated-object collection.\n\n"
        "Requirements:\n```txt\n" + user_description + "\n```"
    )


def detect_structure_type(
    user_description: str,
    *,
    client=None,
    model: str = None,
    temperature: float | None = 0.0,
    reasoning_effort: str | None = None,
    _usage_sink: list | None = None,
    config: dict | None = None,
) -> StructureAnalysis:
    """
    Analyze if the extraction requires a nested list structure or flat structure.

    ``temperature`` / ``reasoning_effort`` are passed straight to
    :func:`_parse_with`; see it for how the two interact on reasoning
    deployments. Unlike the requirements parses, this call gets no ``"none"`` by
    default: without reasoning, GPT-6 Luna often ignored a list name the task gave.

    When ``_usage_sink`` is a list, the OpenAI usage dict from the underlying
    LLM call is appended to it. This is an internal hook used by
    :class:`SchemaGenerator` to aggregate token counts across the schema
    generation calls; external callers can ignore it.
    """
    if client is None:
        config = config or get_openai_config(use_azure=True)
        client = build_compat_client(config)
        model = model if model else config["model"]
    elif model is None:
        raise ValueError("model must be provided when client is specified")

    messages = [
        {"role": "system", "content": SYSTEM_PARSER},
        {
            "role": "user",
            "content": _build_structure_classification_prompt(user_description),
        },
    ]
    with llm_span("SchemaGenerator", provider=provider_of(client), model=model) as call:
        resp = _parse_with(
            client=client,
            model=model,
            messages=messages,
            response_format=StructureAnalysis,
            temperature=temperature,
            # Not _schema_effort: at effort "none", gpt-6-luna named a list the task
            # calls inventory_items "records" in 4 of 5 runs. Only the requirements
            # parses dropped fields (#94).
            reasoning_effort=reasoning_effort,
            config=config,
        )
        analysis = resp.choices[0].message.parsed
        call.record_text(messages, analysis)
    if _usage_sink is not None:
        _usage_sink.append(openai_usage_to_dict(resp))
    if getattr(resp, "usage", None):
        print(f"[detect_structure_type] tokens={resp.usage.total_tokens}")
    return analysis


def _sanitize_field_name(name: str, fallback: str = "records") -> str:
    field_name = field_key(name)
    if not field_name:
        field_name = fallback
    if not re.match(r"^[a-z]", field_name):
        field_name = f"{fallback}_{field_name}".strip("_")
    _refuse_reserved_key(field_name)
    return field_name


def _same_written_name(first: str, second: str) -> bool:
    """Whether two names with one key differ only in case and separators.

    "lineItems" and "line_items" name one thing; "Maße" and "Masse" are two
    words that fold to one key.
    """

    def letters(name: str) -> str:
        return "".join(
            char for char in unicodedata.normalize("NFC", name).lower() if char.isalnum()
        )

    return letters(first) == letters(second)


def _ensure_no_list_dict_fields(requirements: ExtractionRequirements, *, context: str) -> None:
    bad_fields = [f.field_name for f in requirements.fields if f.field_type == "list[dict]"]
    if bad_fields:
        raise ValueError(
            f"{context} cannot contain list[dict] fields because the surrounding "
            "schema already represents the repeated object. Parse the row/item "
            f"fields as scalar fields instead. Problem fields: {bad_fields}"
        )


def _create_parent_with_nested_list_model(
    *,
    parent_requirements: ExtractionRequirements,
    children: list[ChildRequirements],
    replace_clashing_values: bool = False,
) -> type[BaseModel]:
    """The parent's model with one list field per repeated collection.

    A parent single value with a collection's key is refused, unless
    ``replace_clashing_values`` (a schema saved by an older release, rebuilt as
    that release built it): then the collection replaces it, with a warning.
    """
    ParentFieldsModel = create_extraction_model(parent_requirements)  # noqa: N806

    combined_fields = {
        name: (finfo.annotation, finfo) for name, finfo in ParentFieldsModel.model_fields.items()
    }
    for child in children:
        ChildModel = create_extraction_model(child.requirements)  # noqa: N806
        if child.container_name in combined_fields:
            # A list field with the collection's key ("lineItems" beside the
            # collection "line_items") is the collection parsed twice: the
            # collection replaces it, as it always replaced a field of its name.
            # A single value ("Masse" beside the collection "Maße") is another
            # field, which one key cannot hold.
            parent_field = next(
                (f for f in parent_requirements.fields if f.field_name == child.container_name),
                None,
            )
            is_list = parent_field is not None and parent_field.field_type.startswith("list")
            if not is_list and not replace_clashing_values:
                raise ValueError(
                    f"Parent field and repeated collection get the same key "
                    f"{child.container_name!r} (see field_key); rename one of them"
                )
            if not is_list:
                warnings.warn(
                    f"Parent field {child.container_name!r} has the key of a repeated "
                    "collection; the collection replaces it, as in the release that saved "
                    "this schema",
                    UserWarning,
                    stacklevel=2,
                )
            print(
                f"  Parent field '{child.container_name}' has the key of a repeated "
                "collection; the collection replaces it"
            )
        if child.nullable:
            combined_fields[child.container_name] = (
                list[ChildModel] | None,
                Field(default=None, description=child.container_description),
            )
        else:
            combined_fields[child.container_name] = (
                list[ChildModel],
                Field(description=child.container_description),
            )

    suffix = "_Extraction"
    base_name = sanitize_model_name(parent_requirements.use_case_name, suffix=suffix)
    model_name = base_name + suffix
    child_names = ", ".join(c.container_name for c in children)

    return create_model(  # noqa: N806
        model_name,
        __config__=ConfigDict(extra="forbid"),
        __doc__=(
            f"Extraction model for {parent_requirements.use_case_name} with repeated {child_names}"
        ),
        **combined_fields,
    )


def _resolve_child_containers(analysis: StructureAnalysis) -> list[ChildContainerSpec]:
    """Return the de-duplicated child collections for a parent_with_nested_list.

    Uses ``analysis.child_containers`` when the detector populated it, otherwise
    falls back to the legacy single-child fields for backward compatibility.
    Container names become keys (see :func:`field_key`) and are de-duplicated
    (preserving order), so any number of distinct collections is supported. Two
    names that differ only in case and separators ("lineItems", "line_items")
    name one collection; two words that fold to one key ("Maße", "Masse") are
    refused.
    """
    raw_containers = list(analysis.child_containers)
    if not raw_containers:
        raw_containers = [
            ChildContainerSpec(
                container_name=analysis.child_container_name
                or analysis.parent_container_name
                or "records",
                container_description=analysis.child_container_description
                or analysis.parent_description
                or "",
            )
        ]

    specs: list[ChildContainerSpec] = []
    seen: dict[str, str] = {}
    for spec in raw_containers:
        cname = _sanitize_field_name(spec.container_name, fallback="records")
        if cname in seen:
            if not _same_written_name(seen[cname], spec.container_name):
                raise ValueError(
                    f"Collections {seen[cname]!r} and {spec.container_name!r} get the same "
                    f"key {cname!r} (see field_key); rename one of them"
                )
            continue
        seen[cname] = spec.container_name
        specs.append(
            ChildContainerSpec(
                container_name=cname,
                container_description=(
                    spec.container_description or f"Repeated {cname.replace('_', ' ')} records"
                ),
            )
        )
    return specs


def _build_parent_task(user_description: str, container_specs: list[ChildContainerSpec]) -> str:
    """Build the parent-field parse prompt, excluding the known child collections.

    Naming the detected repeated collections explicitly steers the parser away
    from emitting them as ``list[dict]`` fields on the parent object.
    """
    excluded = ", ".join(c.container_name.replace("_", " ") for c in container_specs)
    exclusion_clause = (
        f" In particular, exclude these repeated collections: {excluded}." if excluded else ""
    )
    return (
        "From the requirements below, parse only the once-per-document "
        "(header / summary) fields. Ignore any repeated row or item-level "
        "fields, i.e. any field that would hold a list of repeated records."
        + exclusion_clause
        + "\n\n"
        + user_description
    )


def _reroute_leaked_collections(
    parent_requirements: ExtractionRequirements,
    container_specs: list[ChildContainerSpec],
    seen_container_names: set[str],
) -> tuple[ExtractionRequirements, list[tuple[str, str]]]:
    """Move any ``list[dict]`` field on the parent into its own child container.

    Mutates ``container_specs`` / ``seen_container_names`` in place by appending
    a new :class:`ChildContainerSpec` for each leaked collection that is not
    already tracked. Returns the parent requirements with the leaked fields
    removed, plus a list of ``(container_name, original_field_name)`` pairs for
    logging. Generic: handles any number of leaked collections.
    """
    leaked = [f for f in parent_requirements.fields if f.field_type == "list[dict]"]
    if not leaked:
        return parent_requirements, []

    kept = [f for f in parent_requirements.fields if f.field_type != "list[dict]"]
    stripped = ExtractionRequirements(
        use_case_name=parent_requirements.use_case_name,
        fields=kept,
    )

    recovered: list[tuple[str, str]] = []
    for field in leaked:
        cname = _sanitize_field_name(field.field_name, fallback="records")
        if cname in seen_container_names:
            # Already covered by a detected container; the child parse for that
            # container reads from the full requirements text, so no work lost.
            continue
        seen_container_names.add(cname)
        container_specs.append(
            ChildContainerSpec(
                container_name=cname,
                container_description=(
                    field.description or f"Repeated {cname.replace('_', ' ')} records"
                ),
            )
        )
        recovered.append((cname, field.field_name))
    return stripped, recovered


def _collection_as_list_str_field(spec: ChildContainerSpec, *, nullable: bool = False) -> FieldSpec:
    """Represent an underspecified repeated collection as a ``list[str]`` field.

    Used when a child collection has no per-item fields defined (e.g. the task
    says "items purchased" or "services offered" without naming any sub-fields).
    A list of strings is a faithful, non-degenerate representation — better than
    a ``list`` of empty objects, which would extract nothing. ``nullable`` keeps
    the null policy of the list field the collection was parsed from.
    """
    label = spec.container_name.replace("_", " ")
    return FieldSpec(
        field_name=spec.container_name,
        field_type="list[str]",
        description=spec.container_description or f"List of {label}",
        nullable=nullable,
    )


def _nullable_collections(requirements: ExtractionRequirements) -> set[str]:
    """Container names of the ``list[dict]`` fields the task lets be null."""
    return {
        _sanitize_field_name(f.field_name, fallback="records")
        for f in requirements.fields
        if f.field_type == "list[dict]" and f.nullable
    }


def _parse_child_collections(
    user_description: str,
    container_specs: list[ChildContainerSpec],
    parent_requirements: ExtractionRequirements,
    *,
    nullable_containers: set[str],
    client,
    model: str,
    _usage_sink: list | None,
    sampling: dict,
) -> list[ChildRequirements]:
    """Parse the row fields of each repeated collection.

    A collection whose rows have no fields of their own is added to
    ``parent_requirements`` as a ``list[str]`` field instead, and is not returned.
    """
    children: list[ChildRequirements] = []
    for spec in container_specs:
        cname = spec.container_name
        cdesc = spec.container_description or f"Repeated {cname} records"
        print(f"\nParsing child fields for '{cname}'...")
        _child_task = (
            f"From the requirements below, parse only the fields for each repeated "
            f"{cname.replace('_', ' ')} record. "
            "Treat every field as a scalar value. "
            "Ignore any once-per-document, header, or summary fields. "
            "Ignore any other repeated sections not related to this collection.\n\n"
            + user_description
        )
        child_req = parse_user_requirements(
            _child_task,
            client=client,
            model=model,
            _usage_sink=_usage_sink,
            parse_mode="repeated_item",
            **sampling,
        )
        _ensure_no_list_dict_fields(child_req, context=f"Child requirements for '{cname}'")

        if not child_req.fields:
            # Underspecified collection — no per-item fields were described.
            # Represent it as a list[str] on the parent instead of a list of
            # empty objects (which would extract nothing).
            print(f"  '{cname}' has no per-item fields -> representing as list[str] on parent")
            existing_names = {f.field_name for f in parent_requirements.fields}
            if cname not in existing_names:
                parent_requirements.fields.append(
                    _collection_as_list_str_field(spec, nullable=cname in nullable_containers)
                )
            continue

        print(f"  Fields: {[f.field_name for f in child_req.fields]}")
        children.append(
            ChildRequirements(
                container_name=cname,
                container_description=cdesc,
                requirements=child_req,
                nullable=cname in nullable_containers,
            )
        )
    return children


def parse_nested_requirements(
    user_description: str,
    *,
    client=None,
    model: str = None,
    temperature: float | None = 0.0,
    reasoning_effort: str | None = None,
    _usage_sink: list | None = None,
    config: dict | None = None,
) -> tuple[
    type[BaseModel],
    ExtractionRequirements | CompositeExtractionRequirements,
    StructureAnalysis,
]:
    """
    Stage 2: Parse nested requirements by:
    1. Detecting structure type
    2. Parsing item-level fields
    3. Creating nested parent model

    Returns: (ParentModel, item_requirements, structure_analysis)

    ``temperature`` / ``reasoning_effort`` are forwarded to every underlying
    call; see :func:`_parse_with` for how the two interact on reasoning
    deployments.

    When ``_usage_sink`` is a list, OpenAI usage dicts from each underlying
    LLM call are appended to it. Internal hook for :class:`SchemaGenerator`;
    external callers can ignore it.
    """
    if client is None:
        config = config or get_openai_config(use_azure=True)
        client = build_compat_client(config)
        model = model if model else config["model"]
    elif model is None:
        raise ValueError("model must be provided when client is specified")

    print("Analyzing structure type...")
    sampling = {"temperature": temperature, "reasoning_effort": reasoning_effort, "config": config}
    analysis = detect_structure_type(
        user_description, client=client, model=model, _usage_sink=_usage_sink, **sampling
    )

    print(f"Structure type: {analysis.structure_type}")
    print(f"  Reasoning: {analysis.reasoning}")

    if analysis.structure_type == "flat":
        # Just parse as flat requirements
        print("Using flat structure")
        requirements = parse_user_requirements(
            user_description, client=client, model=model, _usage_sink=_usage_sink, **sampling
        )
        if not any(f.field_type == "list[dict]" for f in requirements.fields):
            extraction_model = create_extraction_model(requirements)
            return extraction_model, requirements, analysis

        # A list[dict] field would reach the provider as an object with open
        # properties, which a strict schema rejects. Handle it as the parent
        # branch handles a leaked collection: the flat fields stay as parsed and
        # each list[dict] field is parsed into a child collection of its own.
        nullable_containers = _nullable_collections(requirements)
        container_specs: list[ChildContainerSpec] = []
        parent_requirements, recovered = _reroute_leaked_collections(
            requirements, container_specs, set()
        )
        for cname, original in recovered:
            print(f"  Flat field '{original}' holds repeated records -> child container '{cname}'")
        _ensure_no_list_dict_fields(parent_requirements, context="Flat requirements")
        children = _parse_child_collections(
            user_description,
            container_specs,
            parent_requirements,
            nullable_containers=nullable_containers,
            client=client,
            model=model,
            _usage_sink=_usage_sink,
            sampling=sampling,
        )
        if not children:
            # Every collection became a list[str] field: the record stays flat.
            extraction_model = create_extraction_model(parent_requirements)
            return extraction_model, parent_requirements, analysis
        # The analysis describes the structure the schema now has.
        analysis.structure_type = "parent_with_nested_list"
        analysis.child_containers = [
            ChildContainerSpec(
                container_name=c.container_name, container_description=c.container_description
            )
            for c in children
        ]
        extraction_model = _create_parent_with_nested_list_model(
            parent_requirements=parent_requirements, children=children
        )
        composite_requirements = CompositeExtractionRequirements(
            parent_requirements=parent_requirements, children=children
        )
        print(f"Created combined model: {extraction_model.__name__}")
        return extraction_model, composite_requirements, analysis

    if analysis.structure_type == "parent_with_nested_list":
        print("Using parent-with-nested-list structure")
        print(f"  Parent fields: {analysis.parent_fields_description}")

        # Resolve the child containers the detector identified *before* parsing
        # the parent fields, so the parent parse can be told exactly which
        # repeated collections to exclude. Fall back to the legacy single-child
        # fields when the detector did not populate child_containers.
        container_specs = _resolve_child_containers(analysis)
        seen_container_names = {c.container_name for c in container_specs}
        print(f"  Child collections: {[c.container_name for c in container_specs]}")

        print("\nParsing parent-level fields...")
        parent_requirements = parse_user_requirements(
            _build_parent_task(user_description, container_specs),
            client=client,
            model=model,
            _usage_sink=_usage_sink,
            **sampling,
        )

        # Recovery: if the parent parse still emitted any list[dict] field, a
        # repeated collection leaked into the parent. Rather than failing, strip
        # each leaked field out of the parent and route it through the child
        # pipeline as its own container. This keeps the parser robust for any
        # number of repeated collections, whether or not the structure detector
        # enumerated them up front. A null policy on the leaked field is kept.
        nullable_containers = _nullable_collections(parent_requirements)
        parent_requirements, recovered = _reroute_leaked_collections(
            parent_requirements, container_specs, seen_container_names
        )
        for cname, original in recovered:
            print(
                f"  Recovered leaked repeated collection '{original}' "
                f"from parent -> child container '{cname}'"
            )

        # Final safety net: after recovery the parent must be scalar-only.
        _ensure_no_list_dict_fields(
            parent_requirements,
            context="Parent requirements for parent_with_nested_list",
        )

        children = _parse_child_collections(
            user_description,
            container_specs,
            parent_requirements,
            nullable_containers=nullable_containers,
            client=client,
            model=model,
            _usage_sink=_usage_sink,
            sampling=sampling,
        )

        print(f"Identified parent fields: {[f.field_name for f in parent_requirements.fields]}")

        if not children:
            # Every repeated collection was underspecified and promoted to a
            # list[str] field, so the result is effectively a flat object.
            print("No structured child collections remain -> using flat model")
            extraction_model = create_extraction_model(parent_requirements)
            return extraction_model, parent_requirements, analysis

        print("\nCreating parent-with-nested-list Pydantic model...")
        extraction_model = _create_parent_with_nested_list_model(
            parent_requirements=parent_requirements,
            children=children,
        )
        composite_requirements = CompositeExtractionRequirements(
            parent_requirements=parent_requirements,
            children=children,
        )

        print(f"Created combined model: {extraction_model.__name__}")
        print(f"Child container fields: {[c.container_name for c in children]}")

        return extraction_model, composite_requirements, analysis

    # Nested structure. The container name comes from the model as it wrote it: an
    # empty or non-identifier name would become a field called "" (or "Events!"),
    # so it gets the same snake_case cleanup as the parent-with-children path, and
    # the returned analysis names the field the model actually has.
    analysis.parent_container_name = _sanitize_field_name(
        analysis.parent_container_name, fallback="records"
    )
    print(f"Using nested structure with '{analysis.parent_container_name}' field")
    print(f"  Parent: {analysis.parent_description}")

    print("\nParsing item-level fields...")
    _item_task = (
        "From the requirements below, parse only the fields for each repeated "
        "item. Treat every field as a scalar value. "
        "Ignore any once-per-document, header, or summary fields.\n\n" + user_description
    )
    item_requirements = parse_user_requirements(
        _item_task,
        client=client,
        model=model,
        _usage_sink=_usage_sink,
        parse_mode="repeated_item",
        **sampling,
    )

    print(f"Identified {len(item_requirements.fields)} fields per item")
    print(f"  Fields: {[f.field_name for f in item_requirements.fields]}")
    _ensure_no_list_dict_fields(item_requirements, context="Nested list item requirements")

    print("\nCreating nested Pydantic model...")
    ItemModel = create_extraction_model(item_requirements)  # noqa: N806

    # Create parent model with items list
    suffix = "_Collection"
    base_name = sanitize_model_name(item_requirements.use_case_name, suffix=suffix)
    model_name = base_name + suffix

    ParentModel = create_model(  # noqa: N806
        model_name,
        __config__=ConfigDict(extra="forbid"),
        __doc__=f"Collection of {item_requirements.use_case_name} items",
        **{
            analysis.parent_container_name: (
                list[ItemModel],
                Field(description=analysis.parent_description),
            )
        },
    )

    print(f"Created nested model: {ParentModel.__name__}")
    print(f"Container field: '{analysis.parent_container_name}' (List[{ItemModel.__name__}])")

    return ParentModel, item_requirements, analysis


# -----------------------------------------------------------------------------
# Type Detection Rules for LLM Prompt
# -----------------------------------------------------------------------------

TYPE_DETECTION_RULES = """
FIELD TYPE DETECTION RULES - Apply these rules to determine field_type and enum:

OVERRIDE RULE — Explicit representation instructions in the task text take priority
over all field-name heuristics below. Apply these mappings strictly, regardless of
what the field name suggests:
- "text string", "as text", "preserve exactly as written",
  "text string including the unit", "with the unit", "with the currency symbol"
  → field_type='str'  (even if the field name is "quantity", "price", "amount",
  "measurement", "reading", or another name that normally implies a numeric type)
- "choose from A, B, C", "one of: A, B, C", "select from: A, B, C",
  "Choose from: A, B, or C"
  → field_type='str' with enum=['A', 'B', 'C']
- "numeric, if stated, else null", "if stated, else null" on a numeric context
  → appropriate numeric type (float or int) with nullable=True
- "if stated, else null", "else null" on a text context
  → field_type='str' with nullable=True
- "return empty string if missing", "else empty string", "else ''"
  → field_type='str' with nullable=False and default=''

1. ENUM (field_type='str' + populate 'enum' list):
   Use when a SMALL, FIXED set of allowed values (2-8 options) is explicitly specified.
   Recognition patterns:
   - Bracketed values: [value1, value2, value3] or (a, b, c)
   - Slash/pipe separated: "hot/cold/warm", "yes|no|maybe"
   - Explicit options: "one of:", "options:", "allowed values:", "choose from:"
   - Binary choices: "yes/no", "true/false", "active/inactive"
   Examples:
   - "Weather [hot, cold, warm]" -> field_type='str', enum=['hot', 'cold', 'warm']
   - "Status: active/inactive/pending" -> field_type='str', enum=['active', 'inactive', 'pending']
   IMPORTANT: Do NOT treat examples prefixed with "e.g.", "example:", "such as" as enum values.

2. DATE (field_type='date'):
   Use for any date or timestamp field.
   Recognition patterns:
   - Contains "date" in name or description: "entry date", "start date", "date of birth"
   - Date words in any language: "päivämäärä" (Finnish), "datum" (German),
     "fecha" (Spanish), etc.
   - Temporal references: "when", "timestamp", "created on", "modified at"
   Examples:
   - "Entry Date" -> field_type='date'
   - "Date of visit" -> field_type='date'
   - "PÃ¤ivÃ¤mÃ¤Ã¤rÃ¤" -> field_type='date'

3. LIST OF STRINGS (field_type='list[str]'):
   Use when field should contain multiple text items.
   Recognition patterns:
   - Explicit list notation: "[List of ...]", "list of items"
   - Multiple items expected: "comma-separated", "multiple values"
   - Plural collection nouns: "tasks", "attachments", "tags", "categories", "items"
   Examples:
   - "Tasks performed" -> field_type='list[str]'
   - "Attachments [List of files]" -> field_type='list[str]'

4. LIST OF OBJECTS (field_type='list[dict]'):
   Use for complex nested structures with multiple fields per item.
   Recognition patterns:
   - "table of", "records containing", "items with fields"
   - Multiple sub-fields described for each item
   Example:
   - "Line items with product, quantity, and price" -> field_type='list[dict]'

5. INTEGER (field_type='int'):
   Use for whole numbers, counts, quantities.
   Recognition patterns:
   - "number of", "count", "quantity", "total"
   - Week/day/year numbers: "week number", "day of month"
   - IDs that are numeric: "employee ID" (if specified as numeric)
   Examples:
   - "Work Week [Week number]" -> field_type='int'
   - "Number of attendees" -> field_type='int'

6. FLOAT (field_type='float'):
   Use for decimal numbers, measurements, percentages, ratios.
   Recognition patterns:
   - "percentage", "ratio", "rate"
   - Measurements: "temperature", "weight", "height", "distance"
   - Averages or statistics: "average", "mean", "score"
   Examples:
   - "Completion percentage" -> field_type='float'
   - "Temperature reading" -> field_type='float'

7. DECIMAL (field_type='decimal'):
   Use for precise monetary or financial values where precision matters.
   Recognition patterns:
   - Currency: "price", "cost", "amount", "total", "fee", "salary"
   - Financial: "invoice total", "payment amount", "budget"
   Examples:
   - "Total Amount [EUR]" -> field_type='decimal'
   - "Unit price" -> field_type='decimal'

8. BOOLEAN (field_type='bool'):
   Use for true/false flags and binary states.
   Recognition patterns:
   - Field names starting with: "is_", "has_", "can_", "should_"
   - Questions: "whether", "if applicable"
   - Binary flags: "approved", "completed", "verified" (when yes/no answer)
   Examples:
   - "Is approved" -> field_type='bool'
   - "Has attachments" -> field_type='bool'

9. STRING (field_type='str'):
   Default for text fields when no other type clearly applies.
   Use for: names, descriptions, remarks, comments, signatures, addresses, observations.
   Examples:
   - "Company name" -> field_type='str'
   - "General remarks" -> field_type='str'

10. DEFAULT VALUES (default, has_explicit_default):
   Set has_explicit_default=True when the task says "default is X",
   "if unclear return X", "otherwise return X", or states a primary value
   for an enum/binary choice. Set 'default' to that value.
   A general instruction to leave unmentioned/missing fields "empty" (e.g.
   "leave unmentioned fields empty", "leave blank if not found") is NOT a
   per-field default. Do not set has_explicit_default=True or default=''
   because of it -- especially for int/float/decimal/bool/list[str]/list[dict]
   fields, where an empty string is not a valid value for the type. Leave
   has_explicit_default=False for those fields instead; the correct
   type-safe fallback (null for numbers/booleans, an empty list for list
   fields) is applied automatically.

11. NULLABILITY (nullable):
   Default to nullable=False. Set True only when task explicitly allows
   null/None. If task says "do not use null" or "missing → ''", nullable=False.

12. REQUIRED IN OUTPUT (required_in_output):
   Default to True. Set False only when the task says "omit if not found"
   or "include only if present".

PRIORITY ORDER: When uncertain, apply rules in this order:
1. Check for explicit enum values first (brackets, slashes)
2. Check for date-related keywords
3. Check for list indicators
4. Check for numeric patterns (int vs float vs decimal)
5. Check for boolean patterns
6. Default to 'str'
"""

# -----------------------------------------------------------------------------
# Parse the user's natural language into field specs
# -----------------------------------------------------------------------------


def parse_user_requirements(
    user_description: str,
    *,
    client=None,
    model: str = None,
    temperature: float | None = 0.0,
    reasoning_effort: str | None = None,
    _usage_sink: list | None = None,
    parse_mode: RequirementsParseMode = "normal",
    config: dict | None = None,
) -> ExtractionRequirements:
    """
    Parse extraction requirements from natural language using LLM with type detection rules.
    Works with any input format - numbered lists, bullets, prose, tables, etc.

    ``temperature`` / ``reasoning_effort`` are passed to :func:`_parse_with`; see
    it for how the two interact on reasoning deployments. Without an effort, a
    model that accepts ``"none"`` gets it, so the temperature applies
    (:func:`_schema_effort`).

    When ``_usage_sink`` is a list, the OpenAI usage dict from the underlying
    LLM call is appended to it. Internal hook for :class:`SchemaGenerator`;
    external callers can ignore it.
    """
    if client is None:
        config = config or get_openai_config(use_azure=True)
        client = build_compat_client(config)
        model = model if model else config["model"]
    elif model is None:
        raise ValueError("model must be provided when client is specified")

    cleaned_description = _clean_requirements_text(user_description)
    prompt = _build_parse_requirements_prompt(cleaned_description, parse_mode=parse_mode)

    messages = [
        {"role": "system", "content": SYSTEM_PARSER},
        {"role": "user", "content": prompt},
    ]
    with llm_span("SchemaGenerator", provider=provider_of(client), model=model) as call:
        resp = _parse_with(
            client=client,
            model=model,
            messages=messages,
            response_format=ExtractionRequirements,
            temperature=temperature,
            reasoning_effort=_schema_effort(
                client=client,
                model=model,
                config=config,
                temperature=temperature,
                reasoning_effort=reasoning_effort,
            ),
            config=config,
        )
        req = resp.choices[0].message.parsed
        call.record_text(messages, req)
    # Keep the original line/bullet structure for field-scoped policy
    # detection. The prompt itself still uses the compact cleaned form.
    _apply_type_overrides(req, original_text=user_description)
    if _usage_sink is not None:
        _usage_sink.append(openai_usage_to_dict(resp))
    if getattr(resp, "usage", None):
        print(f"[parse_user_requirements] tokens={resp.usage.total_tokens}")
    return req


def _build_parse_requirements_prompt(
    cleaned_description: str,
    *,
    parse_mode: RequirementsParseMode = "normal",
) -> str:
    repeated_item_instruction = ""
    if parse_mode == "repeated_item":
        repeated_item_instruction = (
            "SPECIAL CONTEXT: You are parsing the schema for ONE repeated child "
            "row/item/record. The surrounding parent schema already contains the "
            "list field. Therefore, do NOT create any field with field_type "
            "'list[dict]'. Phrases such as 'for each item', 'for each row', "
            "'for each record', 'records containing', or 'items with fields' "
            "refer to the current single child object. Convert the named subfields "
            "into scalar fields on that child object.\n\n"
        )

    repeated_item_footer = ""
    if parse_mode == "repeated_item":
        repeated_item_footer = (
            "\n\nRepeated child row reminder:\n"
            "- The output model you are parsing is ONE row/item/record, not the "
            "list container.\n"
            "- Do not output a collection field such as items/rows/records.\n"
            "- Do not use field_type='list[dict]'.\n"
            "- If the text says 'For each record, extract name, date, status', "
            "return scalar fields like name, date, and status."
        )

    return (
        "Parse the extraction requirements below into the target schema.\n"
        + repeated_item_instruction
        + "Apply the type detection rules to determine "
        "the correct field_type for each field.\n"
        "If a field cannot be identified reliably, omit it.\n\n"
        "For each field, also determine:\n"
        "- required_in_output: must the key appear in every output object?\n"
        "- nullable: does the task explicitly allow null/None?\n"
        "- default + has_explicit_default: does the task state a fallback value?\n"
        "- enum: include '' in enum only when empty string is an allowed value.\n\n"
        "Treat output-key presence, nullability, and defaults as three independent "
        "properties:\n"
        "- required_in_output controls whether the key must appear in every output "
        "object. A requested field remains required_in_output=True even when its "
        "value is nullable, unless the task explicitly permits omitting the key.\n"
        "- nullable controls whether the field value may be JSON null/Python None. "
        "Instructions such as 'return null if not found' set nullable=True; they do "
        "not make the output key optional.\n"
        "- A default is a replacement value explicitly specified by the task. Set "
        "has_explicit_default=True only for such an explicit replacement. A null "
        "missing-value policy is not an explicit default: keep "
        "has_explicit_default=False and never translate null into ''.\n"
        "Use default='' only when the task explicitly requests an empty string. "
        "Never add '' to an enum unless the task explicitly lists empty string as "
        "an allowed value. If the task gives contradictory missing-value policies, "
        "follow the most specific field-level instruction rather than combining "
        "the policies. Missing repeated collections should be empty lists unless "
        "the task explicitly requests null for the collection.\n\n"
        "Choose types from the semantic role of the value, not from a keyword "
        "alone. Use field_type='str' for identifiers, codes, reference numbers, "
        "labels, and values whose original representation must be preserved. The "
        "word 'number' does not by itself imply a numeric type. If leading zeros, "
        "letters, punctuation, or exact formatting may matter, use 'str'. Fields "
        "such as note number, revision number, drawing number, item number, order "
        "number, and similar identifiers should normally be 'str' unless the task "
        "explicitly requires an integer. Use 'int' for whole-number counts or "
        "quantities intended for numeric use, and 'float' or 'decimal' for "
        "measurements or amounts intended for numeric use. Making a field nullable "
        "must not change its underlying field_type.\n\n"
        "Each field description must be self-contained. Preserve every "
        "field-specific output constraint from the original task, including "
        "date/time formats, units, ordering or composition rules, leading-zero "
        "requirements, exact-text or preserve-as-written instructions, casing, "
        "examples, and allowed choices. Copy format tokens and examples exactly. "
        "For example, never shorten 'Dispatch date (DD/MM/YYYY)' to 'Dispatch "
        "date'. Do not copy constraints from neighboring fields. Preserve "
        "field-specific constraints, but do not repeat task-wide extraction, "
        "inference, or missing-value rules in every field description. Even when "
        "format, enum, or pattern is populated separately, repeat the user-facing "
        "field-specific constraint in the field description.\n\n"
        "Set pattern=null unless the task explicitly states a regex/pattern.\n"
        "Set format=null unless the task explicitly states an output date format; "
        "never use descriptive placeholders such as 'date', 'string', or "
        "'lowercase_with_underscores' as a format.\n\n"
        + TYPE_DETECTION_RULES
        + repeated_item_footer
        + "\n\nRequirements to parse:\n```txt\n"
        + cleaned_description
        + "\n```"
    )


def _clean_requirements_text(text: str) -> str:
    """Trim whitespace noise while preserving numbered/bulleted structure."""
    lines = [line.strip() for line in text.splitlines()]
    cleaned_lines = [line for line in lines if line]
    return "\n".join(cleaned_lines)


# Date format patterns to detect from user requirements
DATE_FORMAT_PATTERNS: dict[str, str] = {
    # English: DD, MM, YYYY
    "dd/mm/yyyy": "%d/%m/%Y",
    "dd/mm/yyy": "%d/%m/%Y",
    "dd-mm-yyyy": "%d-%m-%Y",
    "dd.mm.yyyy": "%d.%m.%Y",
    "mm/dd/yyyy": "%m/%d/%Y",
    "mm-dd-yyyy": "%m-%d-%Y",
    "yyyy-mm-dd": "%Y-%m-%d",
    "yyyy/mm/dd": "%Y/%m/%d",
    "yyyy.mm.dd": "%Y.%m.%d",
    # Finnish: pp (päivä), kk (kuukausi), vvvv (vuosi)
    "pp/kk/vvvv": "%d/%m/%Y",
    "pp-kk-vvvv": "%d-%m-%Y",
    "pp.kk.vvvv": "%d.%m.%Y",
    "vvvv-kk-pp": "%Y-%m-%d",
    "vvvv.kk.pp": "%Y.%m.%d",
    # German: TT (Tag), MM (Monat), JJJJ (Jahr)
    "tt/mm/jjjj": "%d/%m/%Y",
    "tt-mm-jjjj": "%d-%m-%Y",
    "tt.mm.jjjj": "%d.%m.%Y",
    "jjjj-mm-tt": "%Y-%m-%d",
    "jjjj.mm.tt": "%Y.%m.%d",
}

# Date-related keywords in multiple languages for field detection
DATE_KEYWORDS = [
    "date",  # English
    "datum",  # German, Dutch, Swedish
    "fecha",  # Spanish
    "päivämäärä",  # Finnish
    "paivamaara",  # Finnish (ASCII)
    "päiväys",  # Finnish (alternative)
    "paivays",  # Finnish (ASCII alternative)
    "data",  # Italian, Portuguese, Polish
    "jour",  # French
    "dátum",  # Hungarian
    "dato",  # Norwegian, Danish
    "tarih",  # Turkish
]


# Read with the spaces removed. A format after these words is the source's, or
# one not to use, when the text names another format as well.
_SOURCE_FORMAT_LEADS = ("from", "not", "insteadof", "ratherthan")
# "YYYY-MM-DD in the source", and "output DD/MM/YYYY", "output format: ...".
_IN_THE_SOURCE_RE = re.compile(
    r"(?:in|on|from)(?:the)?(?:source|document|original|input|scan|pdf|file)s?"
)
_OUTPUT_FORMAT_LEAD_RE = re.compile(r"output(?:as|in|format)?[:=]?$")
_CONVERTED_TO_RE = re.compile(r"(?:into|to|->|→|=>)(?:the)?(?:format)?[:(`'\"*]*")


def _detect_date_format(text: str) -> str | None:
    """Detect date format from description text (e.g., 'DD/MM/YYYY' -> '%d/%m/%Y').

    With several formats in the text, the first one written wins, except one
    that is converted from or rejected: "Convert YYYY-MM-DD to DD/MM/YYYY",
    "from YYYY-MM-DD", "not DD/MM/YYYY", "instead of DD/MM/YYYY".
    """
    if not text:
        return None
    text_lower = text.lower().replace(" ", "")
    found: list[tuple[int, int, str]] = []
    for pattern, strftime_fmt in DATE_FORMAT_PATTERNS.items():
        position = text_lower.find(pattern)
        while position >= 0:
            found.append((position, -len(pattern), strftime_fmt))
            position = text_lower.find(pattern, position + 1)
    if not found:
        return None
    # The longest pattern at a position, then in text order without overlaps.
    candidates: list[tuple[int, int, str]] = []
    for candidate in sorted(found):
        if not candidates or candidate[0] >= candidates[-1][0] - candidates[-1][1]:
            candidates.append(candidate)

    def lead_end(position: int) -> int:
        # Where the words before a format end, before its brackets and quotes. The
        # text is not sliced, so many formats in a long text are read in linear time.
        while position and text_lower[position - 1] in "(`'\"*":
            position -= 1
        return position

    if len(candidates) > 1:
        # "...; output DD/MM/YYYY": a format marked as the output wins. The lead
        # is at most 13 characters ("outputformat:").
        for position, _, strftime_fmt in candidates:
            lead = lead_end(position)
            if _OUTPUT_FORMAT_LEAD_RE.search(text_lower, max(0, lead - 16), lead):
                return strftime_fmt
    for (position, length, strftime_fmt), following in zip(candidates, candidates[1:]):
        # Skip the format's closing brackets and quotes here, not in the patterns,
        # so a long run of them is read once.
        end = position - length
        while end < len(text_lower) and text_lower[end] in ")`'\"*":
            end += 1
        converted = _CONVERTED_TO_RE.match(text_lower, end)
        if (
            text_lower.endswith(_SOURCE_FORMAT_LEADS, 0, lead_end(position))
            or (converted and converted.end() == following[0])
            or _IN_THE_SOURCE_RE.match(text_lower, end)
        ):
            continue
        return strftime_fmt
    return candidates[-1][2]


def _starts_with_date_format(text: str) -> bool:
    """Whether ``text`` opens with a date format, after quotes or a colon."""
    head = text.lstrip(" \t:`'\"(*").lower().replace(" ", "")
    return any(head.startswith(pattern) for pattern in DATE_FORMAT_PATTERNS)


SUPPORTED_DATE_OUTPUT_FORMATS = frozenset(DATE_FORMAT_PATTERNS.values())

_GLOBAL_DATE_FORMAT_SCOPE_RE = re.compile(
    r"\b(?:all|every)\s+(?:output\s+)?dates?\b|"
    r"\bdate\s+fields?\b|"
    r"\bfor\s+(?:all\s+)?dates?\b",
    re.IGNORECASE,
)

_TEXT_REPRESENTATION_RE = re.compile(
    r"\b(?:text\s+string|as\s+text|as\s+a\s+string|"
    r"preserve(?:\s+the)?(?:\s+original)?\s+(?:format|wording|value)|"
    r"preserve\s+exactly\s+as\s+written|exactly\s+as\s+written|"
    r"preserve\s+format\s+in\s+(?:a\s+)?string|"
    r"including\s+the\s+unit|with\s+the\s+unit)\b",
    re.IGNORECASE,
)

_EXPLICIT_PATTERN_RE = re.compile(r"\b(?:regex|regular\s+expression|pattern)\b", re.IGNORECASE)

# A list marker or heading, which starts a field's own item in the task text.
_ITEM_START_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)]|#{1,6})\s+")
# What may precede a field name that heads its own line: an optional list
# marker or heading, then emphasis, backticks or quotes.
_OWN_LINE_LEAD_RE = re.compile(r"^\s*(?:(?:[-*+]|\d+[.)]|#{1,6})\s+)?[`*_\"'(]*$")
# What must follow that name, after closing emphasis and spaces: a colon,
# parenthesis, equals sign or dash, or the end of the line. A comma there means
# the line lists several fields ("Order date, delivery date (DD/MM/YYYY)").
_OWN_LINE_CLOSING = "`*_\"')"
_OWN_LINE_SEPARATORS = ":(=\u2013\u2014-"


def _heads_own_line(line: str, start: int, end: int) -> bool:
    """Whether the field name at ``line[start:end]`` heads its own line."""
    if not _OWN_LINE_LEAD_RE.match(line[:start]):
        return False
    rest = line[end:].lstrip(_OWN_LINE_CLOSING).lstrip()
    return not rest or rest[0] in _OWN_LINE_SEPARATORS


@dataclass(frozen=True)
class _Mention:
    """Where the task text names a field."""

    start: int
    end: int
    field_name: str

    @property
    def words(self) -> frozenset[str]:
        return frozenset(self.field_name.split("_"))


def _label_re(field_name: str) -> re.Pattern[str]:
    """How the task text may name a field: as prose or as the identifier.

    ``delivery_date`` is found as "Delivery date", "delivery_date",
    "deliveryDate" and "delivery-date"; ``patient_date_of_birth`` also as
    "Patient's date of birth".
    """
    # An apostrophe-s ("Patient's"), then spaces, underscores or hyphens, but
    # not a line break.
    separator = "(?:['’]s)?(?:[^\\S\\r\\n]|[_\\-])*"
    words = [re.escape(word) for word in field_name.split("_") if word]
    # The last word of a longer name may be plural: "the order dates" names
    # ``order_date``. A one-word name may not: "Keep all dates as written" is
    # about every date, not about a field called ``date``.
    plural = r"(?:e?s)?" if len(words) > 1 else ""
    return re.compile(
        r"(?<![A-Za-z0-9_])" + separator.join(words) + plural + r"(?![A-Za-z0-9_])",
        re.IGNORECASE,
    )


def _field_mentions(field_names: list[str], text: str) -> list[_Mention]:
    """Every place ``text`` names one of the fields, in text order.

    Where two fields' names overlap, the longer one is meant: "Date of birth"
    names ``date_of_birth``, not ``date``. Of two equally long ones, the field
    whose key is written there is meant: "duedate" names ``duedate`` beside a
    ``due_date`` field.
    """
    found = [
        (match.start() - match.end(), match.group().lower() != name, match.start(), name)
        for name in field_names
        for match in _label_re(name).finditer(text)
    ]
    kept: list[_Mention] = []
    for negative_length, _, start, name in sorted(found):
        mention = _Mention(start, start - negative_length, name)
        if all(mention.end <= other.start or mention.start >= other.end for other in kept):
            kept.append(mention)
    return sorted(kept, key=lambda m: m.start)


# A field named after a preposition is a reference, not the start of an
# instruction about it: "the date printed next to the Total", "the start date of
# the project". After "and" or a comma it starts one ("and for the delivery date").
_REFERENCE_LEAD_RE = re.compile(
    r"(?:^|[^a-z])(?P<preposition>of|for|to|next\s+to|near|beside|by|from|in|on|at|under|above|below"
    r"|after|before|per|with|without|than|between|within|behind|across|over)\s+"
    r"(?:(?:the|a|an|each|every|its|their|this|that|these|those|all|any)\s+)?[`*_\"']*$",
    re.IGNORECASE,
)
_NEW_INSTRUCTION_TAIL_RE = re.compile(
    r"(?:\b(?:and|or|then|also|but|while)|[,;:.!?]|^)\s*$", re.IGNORECASE
)
# What joins two field names into one instruction: "the order date and delivery
# date", "order date, delivery date".
_COORDINATED_RE = re.compile(
    r"[^\S\n]*(?:,[^\S\n]*)?(?:(?:and|or|&|ja|seka|tai)[^\S\n]+)?(?:(?:the|its|their)[^\S\n]+)?",
    re.IGNORECASE,
)
# A format written just before a date field's name is that field's: "Use DD/MM/YYYY
# for the order date and YYYY-MM-DD for the delivery date".
_FORMAT_TOKEN = "|".join(
    re.escape(pattern) for pattern in sorted(DATE_FORMAT_PATTERNS, key=len, reverse=True)
)
_FORMAT_LEAD_RE = re.compile(
    rf"({_FORMAT_TOKEN})[)`*_\"']*\s+(?:for|to|on)\s+"
    r"(?:(?:the|all|each|every|any)\s+)?[`*_\"']*$",
    re.IGNORECASE,
)


def _clause_end(text: str, start: int, limit: int) -> int:
    """Where the clause that starts at ``start`` ends, at ``limit`` at the latest.

    A comma or semicolon outside brackets ends it, and so does a full stop,
    question or exclamation mark followed by a space: the dots inside
    "DD.MM.YYYY" do not.
    """
    depth = 0
    for index in range(start, limit):
        char = text[index]
        if char in "([":
            depth += 1
        elif char in ")]" and depth:
            depth -= 1
        elif depth == 0 and index > start:
            if char in ",;":
                return index
            if char in ".!?" and (index + 1 == limit or text[index + 1].isspace()):
                return index
    return limit


def _field_specific_contexts(
    field_names: list[str], original_text: str, date_fields: frozenset[str] = frozenset()
) -> dict[str, list[str]]:
    """The task text about each field, the most specific first.

    The requirements LLM may summarize field descriptions, so an explicit
    representation instruction can be present only in the task. Each field
    gets the places where the task names it:

    - A field that heads its own bullet, numbered item or heading ("- Delivery
      date: ...") gets the rest of that line and the lines that continue the
      item, without the clauses that name another field: "Keep `po_number`
      exactly as written" on the order date's line is about ``po_number``,
      while "next to the total, as DD.MM.YYYY" keeps the format. These come
      first.
    - Elsewhere it gets its clause, up to a comma, semicolon or sentence end,
      and up to where another field is named: "Extract the order date as
      YYYY-MM-DD and the delivery date as DD.MM.YYYY." gives ``order_date``
      only its own format.

    Inside a field's own item, a name that is part of the field's own ("the
    date" in the delivery date's item) refers back to it, and a one-word name
    followed by a format ("Use the format DD.MM.YYYY" beside a ``format``
    field) names the format; neither is about another field. A name after a
    preposition is a reference ("next to the Total", "the start date of the
    project") and ends nothing. A format just before the name of a date field
    (one in ``date_fields`` or with a date word in its name) is that field's
    ("Use DD/MM/YYYY for the order date and YYYY-MM-DD for the delivery date").
    Date fields joined by "and" or a comma share what follows the last one
    ("the order date and delivery date as DD/MM/YYYY"), after their own pieces
    and unless it is in brackets right after that name. The text is matched
    with letters in ASCII (see :func:`field_key`).

    Known limits, which need the sentence's meaning:

    - Following lines of an item belong to it until a blank line or the next
      item, so a line about the source ("The log file prints its timestamps as
      DD/MM/YYYY.") gives the field that format.
    - A format written before the field's name in other words ("DD/MM/YYYY is
      used for the order date") goes to the field named before it, if any.
    - A format named in a field's own item for another field that is not in the
      schema ("not the delivery date (DD/MM/YYYY)" without a ``delivery_date``
      field) stays with the field.
    - The parsed description, the last fallback, cannot tell an output format
      from a format it only mentions ("the document prints it as DD.MM.YYYY").
    """
    text = _fold_letters(original_text)
    mentions = _field_mentions(field_names, text)
    lines: list[tuple[int, int]] = []
    position = 0
    for raw in text.splitlines(keepends=True):
        stripped = raw.rstrip("\r\n")
        lines.append((position, position + len(stripped)))
        position += len(raw)

    line_starts = [start for start, _ in lines]

    def line_of(offset: int) -> int:
        return bisect.bisect_right(line_starts, offset) - 1

    def line_text(index: int) -> str:
        start, end = lines[index]
        return text[start:end]

    def continuation(index: int) -> list[int]:
        following: list[int] = []
        if not _ITEM_START_RE.match(line_text(index)):
            return following
        for later in range(index + 1, len(lines)):
            body = line_text(later)
            if not body.strip() or _ITEM_START_RE.match(body):
                break
            following.append(later)
        return following

    # The fields that head their own line, and the extent of their items.
    heads: dict[int, _Mention] = {}
    item_lines: dict[int, _Mention] = {}
    for mention in mentions:
        index = line_of(mention.start)
        if index in heads or index in item_lines:
            continue
        start, _ = lines[index]
        if _heads_own_line(line_text(index), mention.start - start, mention.end - start):
            heads[index] = mention
            for later in [index, *continuation(index)]:
                item_lines.setdefault(later, mention)

    def before(mention: _Mention) -> tuple[int, str]:
        line_start, _ = lines[line_of(mention.start)]
        start = max(line_start, mention.start - 80)
        return start, text[start : mention.start]

    # Where a date field's own format is written before its name.
    leads: dict[_Mention, int] = {}
    for mention in mentions:
        if mention.field_name in date_fields or _has_date_keyword(mention.field_name, in_name=True):
            start, prefix = before(mention)
            found = _FORMAT_LEAD_RE.search(prefix)
            if found:
                leads[mention] = start + found.start(1)

    def is_reference(mention: _Mention) -> bool:
        _, prefix = before(mention)
        found = _REFERENCE_LEAD_RE.search(prefix)
        return bool(found) and not _NEW_INSTRUCTION_TAIL_RE.search(
            prefix[: found.start("preposition")]
        )

    # Inside another field's item, a mention that refers back to that field is
    # dropped, and one that names a format counts for its own field only: it
    # does not end the item's piece. Nor does a reference ("next to the
    # Total"), anywhere. A field with its format written before its name ends
    # the other fields' pieces where that format starts.
    own: list[_Mention] = []
    boundaries: dict[_Mention, int] = {}
    for mention in mentions:
        head = item_lines.get(line_of(mention.start))
        if head is not None and head is not mention:
            if mention.field_name == head.field_name or mention.words <= head.words:
                continue
            if len(mention.words) == 1 and _starts_with_date_format(text[mention.end :]):
                own.append(mention)
                continue
        own.append(mention)
        if mention in leads:
            boundaries[mention] = leads[mention]
        elif head is mention or not is_reference(mention):
            boundaries[mention] = mention.start

    def cut(mention: _Mention, start: int, end: int) -> int:
        inside = [
            position
            for other, position in boundaries.items()
            if start < position < end and other.field_name != mention.field_name
        ]
        return min(inside, default=end)

    first: dict[str, list[str]] = {name: [] for name in field_names}
    rest: dict[str, list[str]] = {name: [] for name in field_names}
    clauses: dict[_Mention, str] = {}
    for mention in own:
        index = line_of(mention.start)
        _, line_end = lines[index]
        pieces: list[str] = []
        is_head = heads.get(index) is mention
        if is_head:
            # The field's own item, without the clauses about other fields:
            # "Keep `po_number` exactly as written" on the order date's line is
            # left out, while "next to the total, as DD.MM.YYYY" keeps the format.
            for line_index in [index, *continuation(index)]:
                start, stop = lines[line_index]
                start = max(start, mention.start)
                kept: list[str] = []
                for other, position in sorted(boundaries.items(), key=lambda item: item[1]):
                    if other.field_name == mention.field_name or not start <= position < stop:
                        continue
                    kept.append(text[start:position])
                    start = max(start, _clause_end(text, other.start, stop))
                kept.append(text[start:stop])
                pieces.append("".join(kept))
        else:
            if mention in leads:
                # "DD/MM/YYYY for the order date": the format before the name.
                pieces.append(text[leads[mention] : mention.end])
            end = _clause_end(text, mention.start, cut(mention, mention.start, line_end))
            pieces.append(text[mention.start : end])
            clauses[mention] = text[mention.start : end]
            if index not in heads:
                # A bullet or heading whose following lines carry the detail.
                for later in continuation(index):
                    start, stop = lines[later]
                    stop_at = cut(mention, start - 1, stop)
                    pieces.append(text[start:stop_at])
                    if stop_at < stop:
                        break
        (first if is_head else rest)[mention.field_name].extend(p for p in pieces if p.strip())

    # Date fields joined by "and" or a comma share what follows the last one:
    # "Return the order date and delivery date as DD/MM/YYYY". This comes after
    # each field's own pieces, so "the order date as YYYY-MM-DD and the delivery
    # date as DD.MM.YYYY" keeps the order date's own format.
    def is_date(mention: _Mention) -> bool:
        return mention.field_name in date_fields or _has_date_keyword(
            mention.field_name, in_name=True
        )

    # A format in brackets right after a name joined by a comma alone is that
    # field's: "Order date, delivery date (DD/MM/YYYY)" lists two fields. Joined
    # by "and", the bracket is for both: "Order date and delivery date
    # (DD/MM/YYYY)".
    def for_all_joined(mention: _Mention, joined_by_word: bool) -> str:
        after = text[mention.end : mention.end + 40].lstrip(" `*_\"'")
        return "" if after.startswith("(") and not joined_by_word else clauses[mention]

    shared: dict[_Mention, str] = {}
    prose = sorted(clauses, key=lambda m: m.start)
    for mention, following in reversed(list(zip(prose, prose[1:]))):
        joint = text[mention.end : following.start]
        if (
            mention.field_name != following.field_name
            and is_date(mention)
            and is_date(following)
            and _COORDINATED_RE.fullmatch(joint)
        ):
            joined_by_word = bool(re.search(r"\b(?:and|or|ja|seka|tai)\b|&", joint, re.I))
            piece = for_all_joined(following, joined_by_word) + shared.get(following, "")
            if piece.strip():
                shared[mention] = piece
                rest[mention.field_name].append(piece)

    return {name: first[name] + rest[name] for name in field_names}


def _detect_global_date_format(text: str) -> str | None:
    """Return a format only when the task explicitly scopes it to all dates.

    The format is read from the clause that scopes it: in "Order date:
    YYYY-MM-DD; use DD/MM/YYYY for all dates" it is DD/MM/YYYY.
    """
    for clause in re.split(r"(?<=[.!?])\s+|\n|;", text):
        if _GLOBAL_DATE_FORMAT_SCOPE_RE.search(clause):
            detected = _detect_date_format(clause)
            if detected:
                return detected
    return None


def _requests_text_representation(text: str) -> bool:
    return bool(_TEXT_REPRESENTATION_RE.search(text))


# A task-level rule to keep dates as written (#96). It is read from words, so it is
# kept narrow: the dates must be the object of the as-written phrase, and the rule
# must be an instruction. Where a sentence is unclear, there is no rule.
_KEEP_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n")
_KEEP_CLAUSE_SPLIT_RE = re.compile("[;:]|\\s[-–—]\\s")
_ISO_RE = re.compile(r"\biso(?:[\s-]*8601)?\b|\brfc[\s-]*3339\b")
# ISO 8601 named in words: a conversion wherever it is asked for.
_ISO_8601_RE = re.compile(r"\biso[\s-]*8601\b|\brfc[\s-]*3339\b")
# Dates in general, not one named date: "dates", "date fields", "päivämäärät".
_GENERAL_DATES_RE = re.compile(
    r"\bdates\b|\bdate\s+(?:values|fields|strings|entries|formats?|formatting|notation)\b"
    r"|\bpaivamaar(?:at|ia|ien)\b|\bpaivayk(?:set|sia)\b|\bpaivaysten\b"
)
_ALL_DATES_WORDS = frozenset(
    {
        "all",
        "the",
        "any",
        "every",
        "each",
        "both",
        "their",
        "its",
        "other",
        "original",
        "such",
        "following",
    }
)
_DET = r"(?:(?:all|any|every|each|both)\s+)?(?:(?:the|their|its|these|those)\s+)?"
_QUAL = r"(?:(?P<qual>[a-z]+)\s+)?"
_DATES = r"(?:dates|date\s+(?:values|fields|strings|entries))"
_AS_WRITTEN = (
    # Not "as shown in the example" or "as given below", which point to a format.
    r"(?:(?:exactly|precisely|just)\s+)?as\s+(?:written|printed|shown|is|stated|given"
    r"|they\s+(?:are\s+(?:written|printed|shown|given|stated)|are(?=\s*(?:$|[,.!?;)]))"
    r"|appear))\b"
    r"(?!\s+(?:below|above|in\s+(?:the\s+|this\s+)?(?:examples?|samples?|template)))"
    r"|as-is\b"
    r"|(?:verbatim|unchanged|untouched|unmodified|literally)\b"
    # "exactly" alone only at the end of the clause or before a condition:
    # "Keep dates exactly in one format" is not a rule to keep them as written.
    r"|(?:exactly|precisely)(?=\s*(?:$|[,.!?)]|\s(?:if|when|where|unless|even|wherever"
    r"|whenever)\b))"
    r"|in\s+(?:their|the|its)\s+original\s+(?:format|form|formatting|notation|spelling"
    r"|wording)s?\b"
    r"|in\s+the\s+(?:same\s+)?(?:format|form|notation)\s+(?:used\s+in|of|as\s+in|as)\s+"
    r"the\s+(?:document|source|original|text|input)\b"
    r"|as\s+(?:plain\s+)?(?:text|strings?)\b"
)
_FI_AS_WRITTEN = (
    r"(?:sellaisinaan|sellaisenaan|alkuperaisessa\s+muodossa(?:an)?|alkuperaisina"
    r"|muuttamattomina|muuttamatta|tekstina|merkkijonoina|kirjoitetussa\s+muodossa"
    r"|kuten\s+ne\s+on\s+kirjoitettu)\b"
)
_KEEP_VERBS = (
    r"(?:preserve|keep|retain|leave|maintain|return|extract|output|write|give|copy|record"
    r"|report|transcribe|reproduce|capture)"
)
_KEPT_VERBS = (
    r"(?:kept|preserved|left|retained|maintained|returned|extracted|output|written|given"
    r"|copied|recorded|reported|transcribed|reproduced|captured|stay|remain)"
)
_KEEP_DATES_RES = (
    # "Keep all dates as written", "Return the revision dates verbatim".
    re.compile(rf"\b{_KEEP_VERBS}\s+{_DET}{_QUAL}{_DATES}\s+(?:{_AS_WRITTEN})"),
    # "Dates must be kept as written", "Dates should remain unchanged". Without a
    # modal it would describe the document ("Dates are written as text there",
    # "Dates remain as written in older scans").
    re.compile(
        rf"(?:^|\s){_DET}{_QUAL}{_DATES}\s+(?:must|should|shall|need\s+to|have\s+to|are\s+to)"
        rf"\s+(?:be\s+)?{_KEPT_VERBS}\s+(?:{_AS_WRITTEN})"
    ),
    # "Keep the original date format", "Preserve the original format of all dates".
    re.compile(
        rf"\b{_KEEP_VERBS}\s+(?:the\s+)?original\s+(?:date\s+(?:format|formatting|notation)s?\b"
        rf"|(?:format|formatting|notation|form|spelling)s?\s+of\s+{_DET}{_QUAL}{_DATES})"
    ),
    # Finnish, with letters in ASCII, as an imperative: "Säilytä päivämäärät
    # sellaisinaan", "Kirjaa päivämäärät kuten ne on kirjoitettu". A word between
    # the verb and the dates ("Säilytä muistiinpanojen päivämäärät") is a scope.
    re.compile(
        r"\b(?:sailyta|sailyttakaa|pida|pitakaa|jata|jattakaa|kirjaa|kirjatkaa|merkitse"
        r"|merkitkaa|palauta|palauttakaa|ilmoita|ilmoittakaa|anna|antakaa|tallenna|tallentakaa"
        r"|kirjoita|kirjoittakaa|kopioi|kopioikaa|poimi|poimikaa)\s+(?:kaikki\s+)?"
        rf"(?:paivamaarat|paivaykset)\s+(?:aina\s+)?{_FI_AS_WRITTEN}"
    ),
    # Finnish with a modal or as an instruction in the passive: "Päivämäärät on
    # säilytettävä muuttamattomina", "Päivämäärät tulee säilyttää sellaisinaan",
    # "Päivämäärät kirjataan alkuperäisessä muodossa". Not "on" with a past
    # participle, which describes the document ("Päivämäärät on kirjoitettu
    # tekstinä").
    re.compile(
        r"(?:^|\s)(?:kaikki\s+)?(?:paivamaarat|paivaykset)\s+(?:(?:tulee|pitaa|taytyy)\s+\w+"
        r"|on\s+\w+tava|(?:sailyt|pid|jat|kirja|merki|palaut|ilmoit|anne|tallenn|kirjoit"
        rf"|kopioi|poim)\w*(?:taan|daan))\s+(?:aina\s+)?{_FI_AS_WRITTEN}"
    ),
)
# A negated conversion keeps dates as written: "Do not convert dates", "Never
# reformat the dates", "Älä muunna päivämääriä".
_NO_DATE_CONVERSION_RES = (
    re.compile(
        rf"\b(?:do\s+not|don't|never)\s+(?:convert|reformat|normali[sz]e|change|alter|rewrite"
        rf"|standardi[sz]e|modify|transform)\s+(?:the\s+format\s+of\s+)?{_DET}{_QUAL}{_DATES}\b"
        # Not a rule against one conversion: "Do not convert dates to text",
        # "Don't normalize dates to a different timezone".
        r"(?!\s+(?:to|into)\b)"
    ),
    # An imperative or "must not", not a description ("Järjestelmä ei muuta
    # päivämääriä").
    re.compile(
        r"\b(?:ala|alkaa|ei\s+saa|ei\s+tule|ei\s+pida)\s+(?:muuta|muunna|muotoile|normalisoi"
        r"|muuttaa|muuntaa|muotoilla|normalisoida)\s+(?:kaikkia\s+)?"
        r"(?:paivamaaria|paivayksia|paivamaarien\s+muotoa|paivaysten\s+muotoa)\b"
    ),
)
# "Preserve original wording, dimensions, dates, and labels".
_KEEP_ORIGINAL_RE = re.compile(rf"\b{_KEEP_VERBS}\s+(?:the\s+)?original\s+")
_LIST_ITEM_SPLIT_RE = re.compile(r"\(|,|\band\b|\bor\b")
# What may come before the verb that gives a rule, in its part of the clause:
# nothing but a list marker, or polite, modal and joining words ("Please keep",
# "You must keep", "Always keep"). Anything else makes the sentence describe the
# source: "Suppliers write dates as text", "Scanned forms keep dates as written by
# hand", "Suppliers never reformat dates".
_RULE_LEAD_RE = re.compile(
    r"[\s\-*+>#`\"'\d.)]*(?:(?:please|kindly|always|also|just|simply|instead|otherwise|you|we|must"
    r"|should|shall|will|need|needs|have|has|are|is|to|make|sure|be|remember|aina|myos"
    r"|lisaksi)\s+)*"
)
# The lead starts after a comma, a bracket or a joining word: "If no format is
# given, keep dates as written", "Extract the totals and keep dates as written".
_RULE_LEAD_SPLIT_RE = re.compile(r"[,(]|\b(?:and|but|then|so|or|ja|mutta|seka|tai|niin)\b")
# A negated keep is no rule: "You don't have to keep the dates as written",
# "There is no need to keep dates as written", "It is not required to keep ...".
_KEEP_NEGATION_RE = re.compile(
    r"\b(?:not|never|no|nor|neither|without|needn't|don't|dont|doesn't|cannot|can't"
    r"|shouldn't|mustn't|ei|ala|eika|eivat)\b|n't\b"
)
_CONDITION_START_RE = re.compile(r"^\s*(?:if|when|unless|where|whenever|wherever|jos|kun|mikali)\b")
# A task that asks anywhere to convert dates has no rule to keep them, whatever
# else it says: "Keep dates as written, but normalize them", "Keep dates as
# written if the day is missing. Otherwise normalize dates to ISO 8601."
_CONVERT_DATES_RE = re.compile(
    r"\b(?:convert|normali[sz]e|reformat|standardi[sz]e|transform|muunna|muuta|muutetaan"
    r"|muunnetaan|muotoile|muotoillaan|normalisoi)\b(?:\s+[a-z]+){0,3}?\s+"
    r"(?:(?P<dates>dates?|paivamaarat|paivamaaria|paivaykset)|them|it|these|those|ne)\b"
)
# A condition that names dates makes the rule about those dates: "If the notes
# mention dates, keep those dates as written".
_DATE_WORD_RE = re.compile(r"\bdates?\b|paivamaar|paivay")


# A rule scoped to part of the document ("For shipments only, keep dates as
# written", "In the line items table, ...") is no rule for every date field: the
# parent's parse reads the whole task. A scope that is the whole task is no scope.
_KEEP_SCOPE_RE = re.compile(
    r"^\s*(?:only\s+)?(?:for|in|within|under)\s+"
    r"(?!(?:(?:this|these|the|all|every|each|any|both)\s+)?(?:tasks?|documents?|extractions?"
    r"|files?|outputs?|reports?|drawings?|sources?|texts?|fields?|values?|dates?|cases?)\b)"
    r"[^,]{1,60},"
    r"|\bonly\s+(?:for|in|within|when|if|where|on)\b"
    r"|\b(?:for|in|within)\s+(?:the\s+)?\w+(?:\s+\w+)?\s+only\b"
    r"|\bin\s+(?:the\s+)?\w+(?:\s+\w+)?\s+(?:section|table|list|collection|rows?)\b"
    # Finnish "only": "Kirjaa päivämäärät sellaisinaan vain huomautuksiin".
    r"|\b(?:vain|ainoastaan)\b"
)
# After the rule, a place other than the whole source is a scope: "Keep dates as
# written in the notes", "Never alter dates in free-text fields". "In the
# document", "in the source" and "in their original format" are no scope.
_PLACE_AFTER_RE = re.compile(r"\b(?:in|inside|within)\s")
_PLACE_WORDS_RE = re.compile(r"[a-z0-9'\- ]{1,60}")
_PLACE_STOP_RE = re.compile(
    r"\b(?:and|or|but|if|when|unless|where|while|as|so|that|which|because|even|with|without"
    r"|to|for|of|from|on|by|at|than|is|are|be)\b"
)
_NO_PLACE_WORDS = frozenset(
    {
        # Determiners.
        "a",
        "an",
        "the",
        "all",
        "any",
        "each",
        "every",
        "its",
        "their",
        "this",
        "these",
        "those",
        # The whole source or output, and the dates' form.
        "case",
        "cases",
        "data",
        "document",
        "documents",
        "extracted",
        "extraction",
        "file",
        "files",
        "form",
        "format",
        "formats",
        "formatting",
        "given",
        "input",
        "json",
        "notation",
        "original",
        "output",
        "pdf",
        "result",
        "results",
        "same",
        "source",
        "sources",
        "spelling",
        "text",
        "way",
        "wording",
    }
)
# Every field is no scope either, but "in text fields" and "in this field" are.
_EVERY_FIELD_PLACES = frozenset(
    {("all", "fields"), ("all", "the", "fields"), ("every", "field"), ("each", "field")}
)
# Finnish places: a word in a place case (-ssa, -sta, -lla, -lta, -lle, -iin,
# -hin) after the rule, other than the document or its form.
_FI_PLACE_RE = re.compile(
    r"\b(?!(?:asiakirj|dokument|lahtee|lahde|tiedosto|muodo))\w+"
    r"(?:ssa|sta|lla|lta|lle|iin|hin)\b"
)
# The Finnish words after a rule are read up to a punctuation mark or a joining
# word: "..., jos muotoa ei voi päätellä" is a condition, not a place.
_FI_PLACE_STOP_RE = re.compile(r"[,.;:!?]|\b(?:jos|kun|mutta|ja|eli|koska|vaikka|kunhan|ellei)\b")
# Every field or document is no scope: "... sellaisinaan kaikissa kentissä". Whole
# words only: "kaikissa kenttämuistiinpanoissa" (in all field notes) is a scope.
_FI_EVERY_FIELD_RE = re.compile(
    r"\bkaik\w*\s+(?:kenti|kentti|asiakirjoi|dokumentei|tiedostoi|lomakkei)"
    r"(?:ssa|sta|lla|lle|in|hin)\b"
)
# A joining word and a verb start the next instruction, whose places are its own:
# "Keep all dates as written and return the invoice number in uppercase". One in
# a list does not: "Preserve original wording, dates, and labels in the notes".
# At most one word between them, so a long run of joining words is read in
# linear time.
_PLACE_JOIN_RE = re.compile(
    r"\b(?:and|but|then|so|or)\s+(?:(?:then|also|please|always)\s+)?"
    rf"(?:{_KEEP_VERBS}|use|include|list|add|set|fill|mark|put|treat|convert|translate|round"
    r"|sort|ignore|skip|flag)\b"
)
# A negation before a colon that introduces the rule governs it: "Do not do the
# following: keep dates as written". One before any other colon does not: "Do
# not guess: keep dates as written".
_NEGATED_INTRO_RE = re.compile(r"^[^:]*:")
_INTRODUCES_RE = re.compile(r"\b(?:following|these|this|below)(?:\s+\w+)?\s*:$")


# A section heading: "## Line items", or a line that is only a label and a colon
# ("Line items:", "**Rules:**"). A list item ending in a colon ("- Delivery
# date:") is a field, not a section. Spaces and closing marks are stripped in
# Python, not matched by the patterns: a pattern with spaces on both sides of an
# optional part backtracks on a long line of spaces.
_MARKDOWN_HEADING_RE = re.compile(r"^\s*(#{1,6})\s(.+)$")
_EMPHASIS_MARKS = ("**", "__")


def _label_heading(line: str) -> str | None:
    """The label of a line that is only a label and a colon, else ``None``."""
    head, colon, rest = line.partition(":")
    if not colon or rest.strip() not in ("", *_EMPHASIS_MARKS):
        return None
    head = next((head[2:] for mark in _EMPHASIS_MARKS if head.startswith(mark)), head)
    label = head.rstrip()
    label = next((label[:-2] for mark in _EMPHASIS_MARKS if label.endswith(mark)), label)
    if not label or label[0].isspace() or label[0] in ":-*+#" or len(label) > 59:
        return None
    return label


# Headings of a section about the whole task, letters in ASCII.
_WHOLE_TASK_SECTION_WORDS = frozenset(
    {
        "all",
        "constraints",
        "document",
        "documents",
        "extraction",
        "field",
        "fields",
        "format",
        "formats",
        "formatting",
        # "Extract the following from the invoice:" introduces the task's list.
        "following",
        "general",
        "global",
        "guidelines",
        "header",
        "headers",
        "important",
        "instruction",
        "instructions",
        "note",
        "notes",
        "output",
        "overall",
        "requirements",
        "rule",
        "rules",
        "task",
        "top",
        # Finnish
        "huom",
        "huomiot",
        "kentat",
        "muoto",
        "ohje",
        "ohjeet",
        "saannot",
        "seuraavat",
        "tehtava",
        "vaatimukset",
        "yleiset",
        "yleista",
    }
)
# A heading of a date word, alone or with these or whole-task words after it, is
# about the dates of the whole task ("Dates:", "## Date handling", "## Date
# extraction rules", "Päivämäärät:"); "Shipment dates:" and "## Dates for
# shipments" are about one part.
_DATE_HEADING_WORDS = frozenset(
    {"date", "dates", "paivamaara", "paivamaarat", "paivays", "paivaykset"}
)
_DATE_HEADING_OTHER_WORDS = frozenset(
    {"and", "format", "formats", "formatting", "handling", "rules", "kasittely", "muoto"}
)
# A heading about each item of something is about one part, whatever else it
# says: "Extract the following from each line item:".
_ONE_PART_HEADING_WORDS = frozenset({"each", "every", "per", "kunkin", "jokaisen", "jokaisesta"})


def _sentences_for_every_date(text: str) -> list[str]:
    """The sentences of ``text`` that are not under a section about one part.

    A rule under "## Line items" or "Shipments:" is about that collection, and
    the parent's parse reads the whole task, so it is no rule for every date. A
    section about the whole task ("Rules:", "## Output format") is, unless it
    sits inside one about a part ("### Rules" under "## Shipments"). So is one
    that starts with a date word ("Dates:", "## Date handling"). A label heading
    ends at a blank line; a Markdown heading at the next heading of its level or
    above.
    """

    def about_one_part(heading: str) -> bool:
        words = re.findall(r"[a-z]+", heading)
        if set(words) & _ONE_PART_HEADING_WORDS:
            return True
        if words and words[0] in _DATE_HEADING_WORDS:
            return not set(words) <= (
                _DATE_HEADING_WORDS | _DATE_HEADING_OTHER_WORDS | _WHOLE_TASK_SECTION_WORDS
            )
        return not set(words) & _WHOLE_TASK_SECTION_WORDS

    sentences: list[str] = []
    # The open Markdown sections, as (level, whether it or one it is in is
    # about one part), and whether a label heading makes the lines scoped.
    sections: list[tuple[int, bool]] = []
    label_scoped: bool | None = None
    for line in text.splitlines():
        markdown = _MARKDOWN_HEADING_RE.match(line)
        if markdown:
            level = len(markdown.group(1))
            while sections and sections[-1][0] >= level:
                sections.pop()
            inside_part = bool(sections) and sections[-1][1]
            sections.append((level, inside_part or about_one_part(markdown.group(2))))
            label_scoped = None
            continue
        in_part = bool(sections) and sections[-1][1]
        label = _label_heading(line)
        if label is not None:
            label_scoped = in_part or about_one_part(label)
            continue
        if not line.strip():
            label_scoped = None
            continue
        if not (in_part if label_scoped is None else label_scoped):
            sentences.extend(_KEEP_SENTENCE_SPLIT_RE.split(line))
    return sentences


# One named date: "the revision date", "its due dates", not "all the other dates".
_ONE_NAMED_DATE_RE = re.compile(
    r"\b(?:the|its|their)\s+(?!(?:" + "|".join(sorted(_ALL_DATES_WORDS)) + r")\b)[a-z]+\s+dates?\b"
)
_LIST_NAMES_SPLIT_RE = re.compile(r"[,;&]|\b(?:and|or)\b")


def _listed_names(text: str) -> list[str]:
    """``=name`` per field a list names, its words run together: "invoice date,
    the DueDate and deadline" gives ``=invoicedate``, ``=duedate`` and
    ``=deadline`` (the task is lowercase here, so a key is compared without its
    underscores; see :func:`_keep_rule_covers`)."""
    names = []
    for item in _LIST_NAMES_SPLIT_RE.split(text):
        words = re.findall(r"[a-z0-9]+", item)
        if words and words[0] in ("the", "a", "an", "its", "their"):
            words = words[1:]
        if words:
            names.append("=" + "".join(words))
    return names


def _first_negation_end(clause: str) -> float:
    """Where the first negation of ``clause`` ends (``inf`` without one).

    A negation governs every word after it ("You don't have to keep the dates as
    written"), except in a comma-separated part that starts with a condition
    ("If no format is given, ...").
    """
    position = 0
    for segment in clause.split(","):
        if not _CONDITION_START_RE.match(segment):
            found = _KEEP_NEGATION_RE.search(segment)
            if found:
                return position + found.end()
        position += len(segment) + 1
    return math.inf


def _asks_to_convert_dates(text: str) -> bool:
    """Whether the task (folded and lowercase) asks anywhere for dates in a format.

    That is a conversion ("normalize dates", "convert them" beside dates), ISO 8601
    named in words anywhere, or a format or ISO beside dates in general ("Keep
    dates as written; output them as DD/MM/YYYY"). A format for one named date
    ("use DD/MM/YYYY for the revision date") is that date's, and a negated
    conversion ("Do not convert dates") is none.
    """
    if _ISO_8601_RE.search(text):
        return True
    for sentence in _KEEP_SENTENCE_SPLIT_RE.split(text):
        names_dates = bool(_DATE_WORD_RE.search(sentence))
        negation = _first_negation_end(sentence)
        for match in _CONVERT_DATES_RE.finditer(sentence):
            if (match.group("dates") or names_dates) and match.start() < negation:
                return True
        if not _GENERAL_DATES_RE.search(sentence):
            continue
        for clause in _KEEP_CLAUSE_SPLIT_RE.split(sentence):
            if not _ONE_NAMED_DATE_RE.search(clause) and (
                _detect_date_format(clause) or _ISO_RE.search(clause)
            ):
                return True
    return False


# How far the words before a rule's verb, and a Finnish place after it, are read.
# Longer than any lead of polite and modal words.
_RULE_LEAD_LIMIT = 120
_FI_PLACE_WINDOW = 200


def _rule_check(clause: str) -> Callable[[int, int], bool]:
    """A check of whether the words at ``clause[start:end]`` give a rule.

    They do when they are an instruction (the verb starts its part of the clause
    or follows polite or modal words), are not negated, and are not put in one
    place after them ("in the notes", Finnish "muistiinpanoissa"). What the check
    needs from the clause is read once, so a clause with many matches is read
    in linear time.
    """
    negation = _first_negation_end(clause)
    lead_starts = [0, *(found.end() for found in _RULE_LEAD_SPLIT_RE.finditer(clause))]
    # A place after a joining word belongs to the next instruction: "Keep all
    # dates as written and return the invoice number in uppercase".
    joins = [found.start() for found in _PLACE_JOIN_RE.finditer(clause)]
    places = []
    for found in _PLACE_AFTER_RE.finditer(clause):
        phrase = _PLACE_WORDS_RE.match(clause, found.end())
        words = _PLACE_STOP_RE.split(phrase.group())[0].split() if phrase else []
        if set(words) - _NO_PLACE_WORDS and tuple(words) not in _EVERY_FIELD_PLACES:
            places.append(found.start())

    def is_rule(start: int, end: int) -> bool:
        if negation <= start:
            return False
        lead_start = lead_starts[bisect.bisect_right(lead_starts, start) - 1]
        if start - lead_start > _RULE_LEAD_LIMIT or not _RULE_LEAD_RE.fullmatch(
            clause, lead_start, start
        ):
            return False
        place = bisect.bisect_left(places, end)
        join = bisect.bisect_left(joins, end)
        if place < len(places) and (join == len(joins) or places[place] < joins[join]):
            return False
        if "paiva" in clause[start:end]:
            window = _FI_PLACE_STOP_RE.split(clause[end : end + _FI_PLACE_WINDOW])[0]
            return not _FI_PLACE_RE.search(_FI_EVERY_FIELD_RE.sub(" ", window))
        return True

    return is_rule


def _keep_dates_rule(text: str) -> frozenset[str]:
    """Which date fields a task-level rule to keep dates as written covers.

    Returns the words that narrow it ("Keep revision dates as written" gives
    ``{"revision"}``: date fields with that word in their name), ``=name`` for a
    field it names in a list ("Keep the following dates as written: invoice
    date" gives ``{"=invoicedate"}``), ``{"*"}`` for every date field, or an
    empty set when the task has no such rule.

    A rule is an instruction that names the dates as the object of an
    as-written phrase: "Keep all dates as written", "Preserve dates exactly if
    the required format cannot be inferred", "Dates must remain unchanged",
    "Preserve original wording, dimensions, dates, and labels", "Keep the
    original date format", "Do not convert dates", "Säilytä päivämäärät
    sellaisinaan", "Päivämäärät on säilytettävä muuttamattomina". Where a
    sentence is unclear, there is no rule, and dates are handled as without one
    (normalized, and an unparseable one returned as written). Not a rule:

    - a description of the source ("Suppliers write dates as text", "Older
      scans give dates as text", "Päivämäärät on kirjoitettu tekstinä");
    - a negated one ("You don't have to keep the dates as written", "Do not do
      the following: keep dates as written");
    - one scoped to part of the document, before it ("For shipments only, keep
      dates as written", "Muistiinpanoissa päivämäärät säilytetään
      sellaisinaan"), after it ("Keep dates as written in the notes", "Never
      alter dates in free-text fields"), by "only"/"vain", by a condition that
      names dates ("If the notes mention dates, keep those dates as written"),
      or by a section heading about one part ("## Line items", "Shipments:"),
      since the parent's parse reads the whole task;
    - one where the as-written phrase is about something else ("Keep all dates
      and quote the remarks exactly as written", "Preserve the chronological
      order of dates", "Leave dates empty if they are missing");
    - any rule in a task that asks anywhere for dates in a format: a conversion
      ("Otherwise normalize dates to ISO 8601"), ISO 8601 by name, or a format
      beside dates in general (see :func:`_asks_to_convert_dates`).

    Known limits: a singular "date" ("Keep the date as written") and dates
    joined to other words ("Keep dates and amounts as written") are no rule;
    a rule scoped to one part of the document is no rule for that part either;
    and a scope given in other words after the rule ("when you copy the notes")
    is not seen.
    """
    covered: set[str] = set()

    def cover(qualifier: str | None) -> None:
        covered.add("*" if not qualifier or qualifier in _ALL_DATES_WORDS else qualifier)

    folded = _fold_letters(text).lower().replace("’", "'")
    if _asks_to_convert_dates(folded):
        return frozenset()
    for sentence in _sentences_for_every_date(folded):
        if _KEEP_SCOPE_RE.search(sentence):
            continue
        if _CONDITION_START_RE.match(sentence) and _DATE_WORD_RE.search(sentence.split(",")[0]):
            continue
        intro = _NEGATED_INTRO_RE.match(sentence)
        if (
            intro
            and _INTRODUCES_RE.search(intro.group())
            and _KEEP_NEGATION_RE.search(intro.group())
        ):
            continue
        clauses = _KEEP_CLAUSE_SPLIT_RE.split(sentence)
        for index, clause in enumerate(clauses):
            # A format here is for one named date (any other gives no rule).
            if _detect_date_format(clause) or _ISO_RE.search(clause):
                continue
            is_rule = _rule_check(clause)
            for pattern in (*_KEEP_DATES_RES, *_NO_DATE_CONVERSION_RES):
                for match in pattern.finditer(clause):
                    if not is_rule(match.start(), match.end()):
                        continue
                    qualifier = match.groupdict().get("qual")
                    if qualifier != "following":
                        cover(qualifier)
                    elif index + 1 < len(clauses):
                        # "Keep the following dates as written: invoice date,
                        # due date" covers the fields listed after the colon
                        # that ends it, and no other.
                        covered.update(_listed_names(clauses[index + 1]))
            # "Preserve original wording, dimensions, dates, and labels": dates
            # in the list of things to keep in their original form, read up to
            # an item longer than three words.
            for match in _KEEP_ORIGINAL_RE.finditer(clause):
                if not is_rule(match.start(), match.end()):
                    continue
                for item in _LIST_ITEM_SPLIT_RE.split(clause[match.end() : match.end() + 300]):
                    words = re.sub(r"[^\w\s'-]", " ", item).split()
                    if len(words) > 3:
                        break
                    found = re.fullmatch(rf"{_DET}{_QUAL}dates", " ".join(words))
                    if found:
                        cover(found.group("qual"))
    return frozenset(covered)


def _keep_rule_covers(rule: frozenset[str], field_name: str, run_together: frozenset[str]) -> bool:
    """Whether a rule from :func:`_keep_dates_rule` covers the date field ``field_name``.

    A listed name covers the field whose key is the same without underscores
    ("InvoiceDate" and "invoice date" cover ``invoice_date``). A listed plural
    ("invoice dates") covers the field of the singular only when no field is the
    plural. ``run_together`` holds every field key of the schema without its
    underscores.
    """
    key = field_name.replace("_", "")
    if "*" in rule or f"={key}" in rule:
        return True
    if f"={key}s" in rule and f"{key}s" not in run_together:
        return True
    return bool(rule & set(field_name.split("_")))


# Keywords that are ordinary words in another language ("data" in English, "dato"
# in Spanish, "jour" in "ordre du jour"). A field name is written in the task's
# language, so they count there. A description is prose, where they count only as
# its first word ("Data di consegna", "Dato for levering").
_AMBIGUOUS_DATE_KEYWORDS = frozenset({"data", "dato", "jour"})
# "data" is also an English word in field names ("raw_data", "master_data"); an
# Italian, Portuguese or Polish date name starts with it ("data_di_consegna",
# "data_urodzenia"), so in a name it counts only as the first word as well. A
# known limit: a str field whose name starts with the English word ("data_source")
# is still read as a date.
_LEADING_ONLY_IN_NAME = frozenset({"data"})
# Keywords that form compounds in their language ("Lieferdatum",
# "toimituspäivämäärä", "teslimtarihi", "fechaentrega"), so they may be part of a
# longer word.
_COMPOUND_DATE_KEYWORDS = frozenset(
    {"datum", "dátum", "päivämäärä", "paivamaara", "päiväys", "paivays", "tarih", "fecha"}
)
# Turkish "tarih" is also "history": "tarihsel" (historical), "tarihçe" (a
# history) and "tarihçi" (historian) are not dates.
_NOT_A_DATE_STEMS = ("tarihsel", "tarihç", "tarihc")
# A date word in the description alone does not make a field a date when the
# field's name says it holds another kind of value: "invoice_number" described as
# "Number printed next to the invoice date" is a number. A date word in the name
# itself still counts ("date_code").
_OTHER_VALUE_NAME_WORDS = frozenset(
    {
        "amount",
        "code",
        "count",
        "id",
        "name",
        "nimi",
        "no",
        "nr",
        "nro",
        "num",
        "number",
        "nummer",
        "numero",
        "price",
        "ref",
        "reference",
        "total",
        "tunnus",
    }
)
# In a field name a word may also end in a keyword or start with "date":
# "birthdate", "leveringsdato", and run-together names such as "duedate" and
# "dateofbirth" (FieldSpec splits "dueDate", but not "duedate"). This is the fallback for a date
# the model typed as text, so it has to catch those names. The words below start
# or end the same way without being dates.
_DATE_NAME_SUFFIXES = ("date", "dato")
_NOT_A_DATE_WORDS = frozenset(
    {
        "accommodate",
        "antedate",
        "backdate",
        "candidate",
        "candidato",
        "consolidate",
        "consolidato",
        "dated",
        "dates",
        "invalidate",
        "liquidate",
        "mandate",
        "mandato",
        "postdate",
        "predate",
        "revalidate",
        "soldato",
        "update",
        "validate",
        "validato",
    }
)
_LETTER_WORD_RE = re.compile(r"[^\W\d_]+")


def _has_date_keyword(text: str, *, in_name: bool) -> bool:
    """Whether ``text`` contains a date keyword as a word, not inside another word."""
    words = _LETTER_WORD_RE.findall(text.lower())
    for position, word in enumerate(words):
        if (
            in_name
            and (word.startswith("date") or word.endswith(_DATE_NAME_SUFFIXES))
            and word not in _NOT_A_DATE_WORDS
        ):
            return True
        for keyword in DATE_KEYWORDS:
            if (
                keyword in _AMBIGUOUS_DATE_KEYWORDS
                and position
                and (not in_name or keyword in _LEADING_ONLY_IN_NAME)
            ):
                continue
            if word == keyword:
                return True
            if (
                keyword in _COMPOUND_DATE_KEYWORDS
                and keyword in word
                and not any(stem in word for stem in _NOT_A_DATE_STEMS)
            ):
                return True
    return False


def _is_date_field(name: str, description: str) -> bool:
    """Check if a field is a date field based on name or description (multilingual).

    A keyword counts only as a whole word, so ``candidate_name``, ``update_notes``
    and ``metadata`` are not dates. This is the fallback for a field the model
    typed as text; :func:`_apply_type_overrides` checks the type first.

    A date word in the description alone does not count when the name names
    another kind of value (``invoice_number`` described as "Number printed next
    to the invoice date"). Known limit: a name without such a word whose
    description only mentions a date ("Status, set on the approval date") is
    still read as a date.
    """
    if _has_date_keyword(name, in_name=True):
        return True
    if not _has_date_keyword(description, in_name=False):
        return False
    return not set(_LETTER_WORD_RE.findall(name.lower())) & _OTHER_VALUE_NAME_WORDS


def _apply_type_overrides(requirements: ExtractionRequirements, original_text: str = "") -> None:
    """
    Apply deterministic heuristics to FieldSpec entries to enforce critical types
    even when the LLM guesses incorrectly (e.g., date fields must be typed as date).
    Also detects date output format from field descriptions.
    Supports multiple languages for date detection.
    """
    global_date_format = _detect_global_date_format(original_text)
    keep_dates_rule = _keep_dates_rule(original_text)
    run_together_keys = frozenset(
        field.field_name.replace("_", "") for field in requirements.fields
    )
    contexts = _field_specific_contexts(
        [field.field_name for field in requirements.fields],
        original_text,
        date_fields=frozenset(
            field.field_name for field in requirements.fields if field.field_type == "date"
        ),
    )

    for field in requirements.fields:
        pieces = contexts[field.field_name]
        field_context = "\n".join(pieces)

        # ``pattern`` and ``format`` remain permissive strings in the
        # LLM-facing FieldSpec so a non-OpenAI provider cannot fail validation
        # before this cleanup runs. Treat both as untrusted afterwards: models
        # have copied schema metadata such as "lowercase_with_underscores",
        # "string", and "^.*$" into these properties.
        if not _EXPLICIT_PATTERN_RE.search(field_context):
            field.pattern = None

        is_integer_count = (
            field.field_name == "quantity"
            or field.field_name.endswith("_quantity")
            or field.field_name == "count"
            or field.field_name.endswith("_count")
        )

        # The model's own type comes first: it read the task, and a date field need
        # not have a date word in its name ("deadline", "valid_until"). The keyword
        # check catches a date the model typed as text, and only that: a number,
        # flag or list the model typed ("data_quality", "date_count",
        # "date_entries") keeps its type (#106), and a count typed as text gets
        # the count repair below.
        if field.field_type == "date" or (
            field.field_type == "str"
            and not is_integer_count
            and _is_date_field(field.field_name, field.description)
        ):
            if _requests_text_representation(field_context):
                field.field_type = "str"
                field.format = None
                continue

            # The field's own clause in the task text comes first (its own item
            # before other mentions, and in each the format nearest its name),
            # then a format the task states for all dates, then a task-level
            # rule to keep dates as written (#96). The parsed description is
            # the last fallback: the parser is told to keep a field's own
            # format there, but what it writes must not override the task.
            # ISO in the field's own clause asks for a date as well.
            own_format = next(filter(None, map(_detect_date_format, pieces)), None)
            if (
                not own_format
                and not any(_ISO_RE.search(piece.lower()) for piece in pieces)
                and not global_date_format
                and _keep_rule_covers(keep_dates_rule, field.field_name, run_together_keys)
            ):
                field.field_type = "str"
                field.format = None
                continue

            field.field_type = "date"
            field.format = (
                own_format or global_date_format or _detect_date_format(field.description)
            )
            continue

        field.format = None

        # Match the documented type rule for plain quantities/counts, while
        # preserving an explicit request for text or a unit-bearing string.
        if (
            is_integer_count
            and field.field_type == "str"
            and not _requests_text_representation(field_context)
        ):
            field.field_type = "int"


# -----------------------------------------------------------------------------
# Create dynamic Pydantic model from field specs
# -----------------------------------------------------------------------------


def sanitize_model_name(name: str, suffix: str = "") -> str:
    """
    Sanitize a model name so that it is a valid OpenAI schema name and a valid
    Python class name: letters, digits and underscores only, not starting with a
    digit. A saved schema is written out as Python source, where a hyphen or a
    leading digit in the class name is a syntax error.
    Ensures final name (with suffix) is <= 64 chars.

    Args:
        name: The base name to sanitize
        suffix: Optional suffix to add (e.g., "_Extraction", "_Collection")

    Returns:
        Sanitized name that when combined with suffix is <= 64 chars
    """
    # Replace invalid characters with underscores
    s = re.sub(r"[^a-zA-Z0-9_]", "_", name)
    # Remove consecutive underscores
    s = re.sub(r"_+", "_", s).strip("_")

    # Remove leading/trailing underscores
    s = s.strip("_")

    # A class name cannot start with a digit
    if s[:1].isdigit():
        s = f"Schema_{s}"

    # Remove suffix from name if it already exists (avoid duplication)
    if suffix and s.endswith(suffix.lstrip("_")):
        s = s[: -len(suffix.lstrip("_"))].rstrip("_")

    # Ensure final name fits within 64 char limit
    max_length = 64 - len(suffix)
    if len(s) > max_length:
        s = s[:max_length].rstrip("_")

    return s if s else "Dynamic"


# -----------------------------------------------------------------------------
# Decimal field safety
#
# Pydantic's default JSON Schema for a Decimal field is
# ``anyOf: [number, string(pattern=<negative-lookahead regex>), null]``. Some
# structured-output providers reject the whole request over that unsupported
# regex feature; others accept the request but then crash when the model
# writes something like "12.40 EUR" into the field, since Decimal parsing
# rejects it. DECIMAL_JSON_SCHEMA / DECIMAL_JSON_SCHEMA_OR_NULL replace the
# advertised schema with a plain string (no pattern, so no provider can
# reject it on regex-support grounds; a JSON string also preserves full
# precision, unlike a JSON number, which several providers/parsers round-trip
# through a 64-bit float and silently truncate past ~17 significant digits).
# _clean_decimal_string then strips common currency/unit noise before Decimal
# parsing runs, so a model's "12.40 EUR" still resolves to Decimal('12.40')
# instead of crashing. It also reads the decimal comma, because a model copies
# an amount as the document writes it: "150,00" on a Finnish invoice.
# -----------------------------------------------------------------------------

# What a decimal field's description tells the model besides its own text. The field is
# sent as a string, so a model may answer "12,5 kg", which the cleaner drops. Asked for
# the number alone, it also converts the unit where the field names another one.
_DECIMAL_HINT = "Give the number alone, without a currency or a unit."

DECIMAL_JSON_SCHEMA = {"type": "string"}
DECIMAL_JSON_SCHEMA_OR_NULL = {"anyOf": [{"type": "string"}, {"type": "null"}]}

# Currency codes and signs, and the currencies as words in English, Finnish and
# Scandinavian text ("45,60 euroa"). Only currencies: a word that scales the number
# ("1,2 miljoonaa") or another unit ("30 min") must not be stripped, since the number
# left would be wrong. "Pounds" is left out: it is a weight too.
_CURRENCY = (
    r"(?:\b(?:EUR|USD|GBP|JPY|CHF|SEK|NOK|DKK|CAD|AUD|INR"
    r"|euro[ans]?|dollars?|dollaria?|kruunua?|kron(?:a|or|e|er)"
    r"|francs?|frangia?|yen|jeniä?|rupees?|rupiaa?)\b|[€$£¥₹])"
)
_CURRENCY_NOISE_RE = re.compile(r"(?i)" + _CURRENCY)
# A currency marker between digits ("2€ 550,00") separates two amounts;
# stripping it would join them into one ("2 550,00").
_CURRENCY_BETWEEN_DIGITS_RE = re.compile(r"(?i)\d\s*" + _CURRENCY + r"\s*\d")
# Exactly one signed amount in one of two notations. Dot decimal: comma only
# as a thousands separator in groups of exactly 3 digits ("1,234.56").
# Comma decimal: one comma before a required fraction, thousands optionally
# grouped in 3s by one kind of separator -- space, no-break space, narrow
# no-break space or dot ("18,90", "1 234,56", "1.234,56"). The dot notation is
# tried first, so "1,234" keeps its reading 1234. Multi-number and malformed
# strings are not interpreted -- see _clean_decimal_string's docstring.
_SINGLE_AMOUNT_RE = re.compile(r"^[-+]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$")
_COMMA_DECIMAL_RE = re.compile(
    r"^(?P<sign>[-+]?)(?P<int>\d{1,3}(?P<sep>[ \u00a0\u202f.])\d{3}(?:(?P=sep)\d{3})*|\d+)"
    r",(?P<frac>\d+)$"
)
_GROUP_SEPARATORS_RE = re.compile(r"[ \u00a0\u202f.]")


def _clean_decimal_string(v):
    """Strip currency/unit noise from a numeric string before Decimal parsing.

    Explicit, conservative policy -- this does not attempt general-purpose
    number parsing:

    - Known currency codes, symbols and words (EUR, USD, "$", "€", "euroa",
      "dollars", etc.) and surrounding whitespace are stripped. A currency marker
      between digits ("2€ 550,00") separates two amounts, so that input is
      rejected instead. No other word is: "1,2 miljoonaa euroa" is not 1.2, and
      "30 min" is not 30 in a field of hours.
    - What remains must be exactly one well-formed amount, in one of two
      notations. Dot decimal: an optional sign, digits optionally grouped in
      thousands of exactly 3 via ``,``, and an optional ``.``-delimited
      fractional part ("1,234.56"). Comma decimal: an optional sign, digits
      optionally grouped in thousands of exactly 3 by one kind of separator
      (space, no-break space, narrow no-break space or ``.``), a ``,`` and a
      fractional part ("150,00", "1 234,56", "1.234,56"). The dot notation
      is tried first, so "1,234" reads as 1234, as before. Anything else --
      multiple embedded numbers ("abc1def2"), malformed grouping ("1,23.56",
      "1 23,45"), mixed separators ("1 234.567,89"), or leftover non-numeric
      text -- is rejected outright rather than guessed at.
    - Rejected or blank input resolves to ``None``, matching the fallback
      already used elsewhere for blank/unparseable numeric values -- not a
      crash, and not a fabricated number from a partial match.

    Non-string input (already a Decimal/int/float/None) passes through
    unchanged.
    """
    if not isinstance(v, str):
        return v
    s = v.strip()
    if not s:
        return None
    if _CURRENCY_BETWEEN_DIGITS_RE.search(s):
        return None
    s = _CURRENCY_NOISE_RE.sub("", s).strip()
    if not s:
        return None
    if _SINGLE_AMOUNT_RE.match(s):
        return s.replace(",", "")
    m = _COMMA_DECIMAL_RE.match(s)
    if m:
        return f"{m['sign']}{_GROUP_SEPARATORS_RE.sub('', m['int'])}.{m['frac']}"
    return None


DecimalField = Annotated[
    Decimal,
    WithJsonSchema(DECIMAL_JSON_SCHEMA),
    BeforeValidator(_clean_decimal_string),
]
OptionalDecimalField = Annotated[
    Decimal | None,
    WithJsonSchema(DECIMAL_JSON_SCHEMA_OR_NULL),
    BeforeValidator(_clean_decimal_string),
]


def decimal_field_repr(annotation) -> str | None:
    """Return "DecimalField"/"OptionalDecimalField" if ``annotation`` is
    ``Decimal`` or ``Decimal | None`` (any Optional spelling), else ``None``.

    Shared by every schema-persistence writer (schema_generation_example.py,
    vision_extractor.py's _save_schema_to_python) so a Decimal field is always
    routed to the safe representation instead of the plain type -- necessary
    because field.annotation strips the Annotated/WithJsonSchema/BeforeValidator
    wrapping create_extraction_model applies, so introspecting the bare
    annotation alone can no longer tell a "made safe" Decimal field apart from
    a plain one.
    """
    if annotation is Decimal:
        return "DecimalField"

    args: tuple = ()
    if get_origin(annotation) in (Union, types.UnionType):
        args = get_args(annotation)

    if Decimal in args and type(None) in args:
        return "OptionalDecimalField"
    return None


# Standalone Python source for a persisted schema.py's header, reconstructing
# the same Decimal safety net as DECIMAL_JSON_SCHEMA(_OR_NULL) /
# _clean_decimal_string above. field.annotation strips Annotated metadata (see
# decimal_field_repr's docstring), so a persisted schema regenerated from bare
# field.annotation values would otherwise silently revert to a plain
# `Optional[Decimal]` -- restoring both the regex-lookaround schema-rejection
# failure and the "12.40 EUR"-crashes-Decimal-parsing failure on next load.
# Persisted files are meant to be standalone (no gaik import), so this is
# embedded as literal source text rather than imported at reload time. Keep
# this in sync with the block above if that logic ever changes.
DECIMAL_PERSISTED_HELPER_SOURCE = r'''
import re as _re
from decimal import Decimal
from typing import Annotated

from pydantic import BeforeValidator, WithJsonSchema

_CURRENCY = (
    r"(?:\b(?:EUR|USD|GBP|JPY|CHF|SEK|NOK|DKK|CAD|AUD|INR"
    r"|euro[ans]?|dollars?|dollaria?|kruunua?|kron(?:a|or|e|er)"
    r"|francs?|frangia?|yen|jeniä?|rupees?|rupiaa?)\b|[€$£¥₹])"
)
_CURRENCY_NOISE_RE = _re.compile(r"(?i)" + _CURRENCY)
_CURRENCY_BETWEEN_DIGITS_RE = _re.compile(r"(?i)\d\s*" + _CURRENCY + r"\s*\d")
_SINGLE_AMOUNT_RE = _re.compile(r"^[-+]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$")
_COMMA_DECIMAL_RE = _re.compile(
    r"^(?P<sign>[-+]?)(?P<int>\d{1,3}(?P<sep>[ \u00a0\u202f.])\d{3}(?:(?P=sep)\d{3})*|\d+)"
    r",(?P<frac>\d+)$"
)
_GROUP_SEPARATORS_RE = _re.compile(r"[ \u00a0\u202f.]")


def _clean_decimal_string(v):
    """Strip currency/unit noise before Decimal parsing and read a dot or
    comma decimal; reject (return None) ambiguous or multi-number input
    rather than fabricating a value. See
    gaik.software_components.extractor.schema._clean_decimal_string for the
    full policy this mirrors."""
    if not isinstance(v, str):
        return v
    s = v.strip()
    if not s:
        return None
    if _CURRENCY_BETWEEN_DIGITS_RE.search(s):
        return None
    s = _CURRENCY_NOISE_RE.sub("", s).strip()
    if not s:
        return None
    if _SINGLE_AMOUNT_RE.match(s):
        return s.replace(",", "")
    m = _COMMA_DECIMAL_RE.match(s)
    if m:
        return f"{m['sign']}{_GROUP_SEPARATORS_RE.sub('', m['int'])}.{m['frac']}"
    return None


DecimalField = Annotated[
    Decimal, WithJsonSchema({"type": "string"}), BeforeValidator(_clean_decimal_string)
]
OptionalDecimalField = Annotated[
    Decimal | None,
    WithJsonSchema({"anyOf": [{"type": "string"}, {"type": "null"}]}),
    BeforeValidator(_clean_decimal_string),
]
'''


def _normalize_explicit_default(
    f: FieldSpec,
) -> tuple[bool, str | int | float | Decimal | bool | None]:
    """Resolve whether ``f`` carries a *usable* explicit default for its type.

    ``FieldSpec.default`` is always a string (or ``None``), regardless of
    ``field_type``, because the requirements-parsing LLM can only express a
    default as text. A general instruction such as "leave unmentioned fields
    empty" is sometimes parsed into ``has_explicit_default=True, default=""``
    even for numeric, boolean, or list fields, where an empty string is not a
    valid value for the annotated type. Left unchecked this produces fields
    like ``int = Field(default='')`` that Pydantic v2 does not validate at
    build time (no ``validate_default=True``) but fails to revalidate later
    (``model_validate_json`` -> ``int('')`` -> ``ValidationError``).

    This is the single place that decides whether a declared default should
    actually be honored, so :func:`create_extraction_model` and
    :func:`_resolve_fallback` can never disagree. Returns
    ``(effective_has_explicit_default, effective_default)``; when the first
    element is ``False`` the second is meaningless and callers must apply the
    type's normal (non-explicit-default) fallback policy, exactly as if
    ``f.has_explicit_default`` had been ``False`` to begin with.
    """
    if not f.has_explicit_default:
        return False, None

    raw = f.default

    if f.field_type in ("str", "date"):
        # Already the field's native type -- including "", the documented
        # "missing" sentinel for text fields.
        return True, raw if raw is not None else ""

    if raw is None or raw == "":
        # Not a real default for any non-text type; treat as unset so the
        # caller falls through to the type's own empty-value fallback.
        return False, None

    if f.field_type in ("int", "float", "decimal"):
        try:
            if f.field_type == "int":
                return True, int(raw)
            if f.field_type == "float":
                value = float(raw)
                # float("nan"/"inf"/"-inf") all parse without raising, but a
                # non-finite default silently corrupts JSON round-tripping:
                # NaN serializes as `null` (indistinguishable from "unset"),
                # and both fail model_validate_json on the way back in.
                if not math.isfinite(value):
                    return False, None
                return True, value
            # Reuse the same conservative cleaner extraction values go
            # through, so a stated default like "9.99 EUR" is handled the
            # same way an extracted value would be, rather than raising here.
            cleaned = _clean_decimal_string(raw)
            if cleaned is None:
                return False, None
            value = Decimal(cleaned)
            if not value.is_finite():
                return False, None
            return True, value
        except (ValueError, ArithmeticError):
            return False, None

    if f.field_type == "bool":
        lowered = raw.strip().lower()
        if lowered == "true":
            return True, True
        if lowered == "false":
            return True, False
        return False, None

    # list[str] / list[dict]: a scalar string is never a valid list default;
    # do not invent comma-splitting or other parsing rules for it.
    return False, None


def _enum_numbers(f: FieldSpec) -> list[int | float | Decimal] | None:
    """A number field's choices as numbers of its own type, or None.

    ``FieldSpec.enum`` holds text. On an ``int``, ``float`` or ``decimal`` field
    whose every choice reads as such a number ("1".."5", "0.5"), the choices are
    allowed numbers; ``""`` among them stands for no value, so an enum of only
    ``""`` gives ``[]``: no choices, a plain number field. Any other choice
    ("low", "N/A", "1.5" on an ``int`` field) means the choices are labels, and
    None is returned.
    """
    if f.field_type not in NUMERIC_FIELD_TYPES or not f.enum:
        return None
    numbers: list[int | float | Decimal] = []
    for choice in f.enum:
        text = str(choice).strip()
        if not text:
            continue
        try:
            number = Decimal(text)
        except ArithmeticError:
            return None
        if not number.is_finite():
            return None
        if f.field_type == "int":
            if number != number.to_integral_value():
                return None
            value: int | float | Decimal = int(number)
        elif f.field_type == "float":
            value = float(number)
        else:
            value = number
        if value not in numbers:
            numbers.append(value)
    return numbers


def _as_field_number(value, field_type: str) -> int | float | Decimal | None:
    """``value`` as a number of ``field_type``, or None when it is not one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            number = Decimal(str(value))
        except ArithmeticError:
            return None
    elif isinstance(value, str):
        cleaned = _clean_decimal_string(value)
        if cleaned is None:
            return None
        number = Decimal(cleaned)
    else:
        return None
    if not number.is_finite():
        return None
    if field_type == "int":
        return int(number) if number == number.to_integral_value() else None
    if field_type == "float":
        return float(number)
    return number


def _within_enum(field: FieldSpec, value):
    """``value`` kept to the field's choices, or the field's fallback.

    A text field's value must be one of its choices. A ``list[str]`` field keeps
    the items that are choices. A number field whose choices are numbers (see
    :func:`_enum_numbers`) keeps a value equal to one of them: a number as a
    number of its type, and a choice written as text (``"3"``) as that text,
    since a model saved by gaik 0.11.1 has the choices as texts. Nothing here
    turns text into a number the model in use does not take.
    """
    if field.field_type == "list[str]":
        choices = {c for c in field.enum if c != ""}
        if not choices:
            return value
        if isinstance(value, str):
            # Split as normalize_extracted_data would, so each item is checked.
            value = [part.strip() for part in re.split(r"[;,]", value) if part.strip()]
        if not isinstance(value, list):
            return value
        return [item for item in (str(x).strip() for x in value) if item in choices]
    numbers = _enum_numbers(field)
    if numbers == []:
        return value  # no choices: any number
    if numbers is not None and isinstance(value, str) and value in field.enum:
        # One of the choices as text: a model saved by gaik 0.11.1 or earlier
        # has the choices as texts (Literal['', '1', ...]), so the value stays
        # what the model in use gave. VisionExtractor matches it to its model.
        return value
    if numbers is not None:
        has_default, default = _normalize_explicit_default(field)
        allowed = numbers + ([default] if has_default else [])
        number = _as_field_number(value, field.field_type)
        if number is not None and number in allowed:
            return number
        return _resolve_fallback(field)
    if value not in field.enum:
        return _resolve_fallback(field)
    return value


def _with_decimal_hint(description: str) -> str:
    """A decimal field's description with the request for a bare number after it."""
    text = description.strip()
    if not text:
        return _DECIMAL_HINT
    return f"{text}{'' if text.endswith(('.', '!', '?')) else '.'} {_DECIMAL_HINT}"


def create_extraction_model(requirements: ExtractionRequirements) -> type[BaseModel]:
    """
    Create a Pydantic model dynamically from field specifications (strict).
    - Forbid extra/unknown keys.
    - Apply enums, regex patterns, and formats where applicable.

    An enum keeps the field's type where its choices fit it: a ``list[str]``
    field becomes ``list[Literal[...]]``, and an ``int`` or ``float`` field whose
    choices are numbers becomes a ``Literal`` of those numbers (a ``decimal``
    field stays a Decimal, its value kept to the choices after extraction). Other
    choices replace the type with a ``Literal`` of the texts, as for a ``str``.

    A ``decimal`` field's description also asks for the number alone, without a
    currency or a unit; the ``FieldSpec`` keeps its own text.
    """
    # Map string type names to actual Python types
    # Note: dates use str to allow flexible input formats, then normalized in post-processing
    base_types = {
        "str": str,
        "int": int,
        "float": float,
        "bool": bool,
        "list[str]": list[str],
        "date": str,  # Use str for dates - normalized in post-processing
        "decimal": Decimal,
        "list[dict]": list[dict],  # for nested structures like items
    }

    field_defs: dict[str, tuple[object, Field]] = {}

    for f in requirements.fields:
        py_type = base_types[f.field_type]
        annotated: object = py_type

        if f.field_type == "str" and f.pattern:
            annotated = Annotated[str, constr(pattern=f.pattern)]

        has_default, default = _normalize_explicit_default(f)
        enum_numbers = _enum_numbers(f)
        # Choices that are labels, not numbers of the field's type: they set the type.
        text_choices = bool(f.enum) and f.field_type != "list[str]" and enum_numbers is None
        description = f.description

        if f.enum and f.field_type == "list[str]":
            # Each item is one of the choices; an empty list means none.
            choices = [c for c in f.enum if c != ""]
            if choices:
                annotated = list[Literal[tuple(choices)]]  # type: ignore[misc,valid-type]
        elif enum_numbers is not None and f.field_type in ("int", "float"):
            # The allowed numbers, as numbers: a missing value is None, as for
            # any number field. No usable choice leaves a plain number field.
            # A decimal keeps DecimalField (a Literal of Decimals would be sent
            # as strings and then refuse them), and apply_field_policies keeps
            # its value to the allowed numbers.
            if enum_numbers:
                choices = list(enum_numbers)
                if has_default and default not in choices:
                    choices.append(default)
                annotated = Literal[tuple(choices)]  # type: ignore[misc,valid-type]
        elif enum_numbers is not None:
            pass
        elif f.enum:
            # Text choices, or choices that are not numbers of the field's type
            # ("low"/"high" on a number field, "Kyllä"/"Ei" on a yes/no field):
            # the choices win and the value is one of those texts. A copy: the
            # caller's FieldSpec keeps its own choices.
            if has_default:
                if isinstance(default, Decimal):
                    # The value is one of these texts, so a Decimal default is its
                    # text: a Decimal in the Literal would refuse its own JSON.
                    default = str(default)
                values = f.enum if default in f.enum else [*f.enum, default]
                annotated = Literal[tuple(values)]  # type: ignore[misc,call-arg]
            else:
                values = [""] + f.enum if "" not in f.enum else f.enum
                annotated = Literal[tuple(values)]  # type: ignore[misc,call-arg]

        # Numeric and boolean fields have no natural "empty" value the way
        # ""/[] serve str/list fields, so a missing default -- whether never
        # declared, or an explicit default discarded as type-incompatible by
        # _normalize_explicit_default -- widens the annotation to accept None
        # instead, mirroring the pre-existing numeric-fallback policy.
        #
        # For bool specifically this is a deliberate, separate behavior
        # decision (not just a side effect of the default-type fix above):
        # a plain non-nullable `bool` field with no default used to build as
        # Pydantic-required, while _resolve_fallback's post-processing
        # fallback for a missing key is None regardless of type -- and in
        # VisionExtractor.extract(), _post_process() (which calls
        # apply_field_policies) runs BEFORE the final _validate_result()
        # against the original extraction_model. So a vision response that
        # genuinely omits a bool key gets patched to None by
        # apply_field_policies and then fails that final validation unless
        # the annotation itself is nullable. Widening bool here fixes it at
        # the source. (DataExtractor's OpenAI/.parse() path and
        # ProviderClient.chat_parsed() both validate strictly before
        # apply_field_policies ever runs, so they don't depend on
        # apply_field_policies's fallback value -- but they still benefit
        # from this same annotation change, since a missing key against an
        # optional-with-default field is accepted by model_validate without
        # needing the key present at all.)
        uses_none_fallback = (
            (f.field_type in NUMERIC_FIELD_TYPES or f.field_type == "bool")
            and not has_default
            and not f.nullable
        )

        if f.field_type == "decimal" and not text_choices:
            # A decimal whose choices are labels ("low"/"high") is a Literal of
            # them, as an int or float one is, and is widened below.
            # See the "Decimal field safety" block above _normalize_explicit_default
            # for why Decimal needs its own JSON Schema override + cleaner.
            # Nullability is decided by the exact same condition as every
            # other type (below); a field with a valid explicit default stays
            # non-nullable, matching str/enum/numeric behavior -- this branch
            # must not hardcode `Decimal | None` unconditionally. It also
            # resolves nullability itself rather than falling through to the
            # generic widening below: `(Annotated[Decimal | None, ...]) |
            # None` double-wraps into `Optional[Annotated[...]]`, which
            # pydantic still validates correctly but which field.annotation
            # then reports in a shape neither schema-persistence writer's
            # annotation-repr helper can unwrap -- breaking schema save/load
            # (see save_schema_to_python / _save_schema_to_python).
            is_nullable = f.nullable or uses_none_fallback
            annotated = OptionalDecimalField if is_nullable else DecimalField
            description = _with_decimal_hint(f.description)
        elif f.nullable or uses_none_fallback:
            annotated = annotated | None

        if has_default:
            default_val = default
        elif f.nullable:
            default_val = None
        elif uses_none_fallback:
            default_val = None
        elif f.field_type in ("list[str]", "list[dict]"):
            default_val = []
        elif f.enum:
            default_val = ""
        else:
            default_val = ...

        if f.field_type in ("list[str]", "list[dict]") and default_val == []:
            field_defs[f.field_name] = (
                annotated,
                Field(default_factory=list, description=f.description),
            )
        else:
            field_defs[f.field_name] = (
                annotated,
                Field(default=default_val, description=description),
            )

    suffix = "_Extraction"
    base_name = sanitize_model_name(requirements.use_case_name, suffix=suffix)
    model_name = base_name + suffix

    DynamicModel = create_model(  # noqa: N806
        model_name,
        __config__=ConfigDict(extra="forbid"),
        __doc__=f"Extraction model for {requirements.use_case_name}",
        **field_defs,
    )
    return DynamicModel


# -----------------------------------------------------------------------------
# Normalization helpers (post-LLM)
# -----------------------------------------------------------------------------


def parse_date(value: str | date | None, output_format: str = "%Y-%m-%d") -> str | None:
    """
    Parse a date from various formats and return in the specified output format.

    Handles common formats: ISO, European (DD/MM/YYYY), US (MM/DD/YYYY), etc.
    Also fixes common OCR/LLM year errors (e.g., 1004 -> 2004).

    ``output_format`` is tried first: a value already written in the field's own
    format is read in that format. ``03/07/2024`` with ``%m/%d/%Y`` is 7 March and
    stays ``03/07/2024``; reading it day first would swap day and month whenever
    the day is 12 or less. The other formats follow, day first before month first.

    Args:
        value: Date string, datetime.date object, or None
        output_format: strftime format for output (default: ISO format)

    Returns:
        Formatted date string or None if parsing fails
    """
    if value is None:
        return None

    # Handle datetime.date objects directly
    if isinstance(value, date):
        return value.strftime(output_format)

    value = str(value).strip()
    if not value:
        return None

    # Common date formats to try (ordered by likelihood)
    formats = [
        "%Y-%m-%d",  # ISO: 2024-04-25
        "%d/%m/%Y",  # European: 25/04/2024
        "%d-%m-%Y",  # European with dash: 25-04-2024
        "%d.%m.%Y",  # European with dot: 25.04.2024
        "%m/%d/%Y",  # US: 04/25/2024
        "%m-%d-%Y",  # US with dash: 04-25-2024
        "%Y/%m/%d",  # ISO with slash: 2024/04/25
        "%Y.%m.%d",  # ISO with dot: 2024.04.25
        "%B %d, %Y",  # Full month: April 25, 2024
        "%d %B %Y",  # Day first: 25 April 2024
        "%b %d, %Y",  # Short month: Apr 25, 2024
        "%d %b %Y",  # Day first short: 25 Apr 2024
    ]
    if output_format in formats:
        formats.remove(output_format)
    formats.insert(0, output_format)

    for fmt in formats:
        try:
            parsed = datetime.strptime(value, fmt)

            # Fix common year errors
            year = parsed.year
            if year < 100:
                # Two-digit year: 24 -> 2024, 95 -> 1995
                year = year + 2000 if year < 50 else year + 1900
            elif 1000 <= year < 1100:
                # OCR/LLM error: 1004 -> 2004, 1024 -> 2024
                year = year + 1000

            if year != parsed.year:
                parsed = parsed.replace(year=year)

            return parsed.strftime(output_format)
        except ValueError:
            continue

    # Return original value if no format matched
    return value


def normalize_extracted_data(
    data: dict, requirements: ExtractionRequirements, default_date_format: str = "%Y-%m-%d"
) -> dict:
    """
    Normalize extracted data, converting dates and handling list fields.

    Args:
        data: Raw extracted data dictionary
        requirements: Field specifications
        default_date_format: Default output format for dates (used if not specified in field)

    Returns:
        Normalized data dictionary
    """
    spec_by_name = {f.field_name: f for f in requirements.fields}
    result = {}

    for key, value in data.items():
        spec = spec_by_name.get(key)

        if spec is None or value is None:
            result[key] = value
            continue

        if spec.field_type == "date":
            if isinstance(value, str) and not value.strip():
                result[key] = value
            else:
                # FieldSpec.format comes from an LLM-facing schema and must not
                # be trusted blindly. A value such as "date" is a valid
                # strftime literal and would collapse every parsed date to the
                # word "date". Only formats recognized by our deterministic
                # detector may override the caller's default.
                date_format = (
                    spec.format
                    if spec.format in SUPPORTED_DATE_OUTPUT_FORMATS
                    else default_date_format
                )
                result[key] = parse_date(value, date_format)
        elif spec.field_type == "list[str]":
            if isinstance(value, str):
                result[key] = [s.strip() for s in re.split(r"[;,]", value) if s.strip()]
            elif isinstance(value, list):
                result[key] = [str(x).strip() for x in value]
            else:
                result[key] = value
        else:
            result[key] = value

    return result


# -----------------------------------------------------------------------------
# Helper: Pretty print Pydantic model schema
# -----------------------------------------------------------------------------


def _list_item_model(annotation) -> type[BaseModel] | None:
    """The row model of a ``list[Model]`` or ``list[Model] | None`` annotation."""
    if get_origin(annotation) in (Union, types.UnionType):
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) != 1:
            return None
        annotation = args[0]
    if get_origin(annotation) is not list:
        return None
    args = get_args(annotation)
    if len(args) == 1 and isinstance(args[0], type) and issubclass(args[0], BaseModel):
        return args[0]
    return None


def print_pydantic_schema(model: type[BaseModel], title: str = "Generated Pydantic Schema") -> None:
    """
    Print the exact Pydantic model as Python class definition.
    For nested structures, prints both the inner model and outer container model.
    """
    import inspect

    print(f"\n{'=' * 80}")
    print(f"{title}")
    print(f"{'=' * 80}\n")

    # Collect all models to print (handle nested structures)
    models_to_print = []

    # Check if this model has nested Pydantic models: List[SomeModel], or
    # Optional[List[SomeModel]] for a collection the task lets be null.
    for field_name, field_info in model.model_fields.items():
        inner_type = _list_item_model(field_info.annotation)
        if inspect.isclass(inner_type):
            models_to_print.append(inner_type)

    # Print inner models first
    for inner_model in models_to_print:
        _print_single_model(inner_model)
        print()

    # Print the main model
    _print_single_model(model)

    print(f"\n{'=' * 80}\n")


def _print_single_model(model: type[BaseModel]) -> None:
    """Helper to print a single Pydantic model."""
    # Class definition
    print(f"class {model.__name__}(BaseModel):")

    # Docstring. The pipelines save this output as a Python module, so texts
    # are written with repr(): one string literal whatever they contain.
    if model.__doc__:
        print(f"    {model.__doc__!r}")

    # Config
    if hasattr(model, "model_config"):
        config = model.model_config
        if config.get("extra") == "forbid":
            print("    model_config = ConfigDict(extra='forbid')")

    print()

    # Fields
    for field_name, field_info in model.model_fields.items():
        # Get type annotation
        annotation = field_info.annotation
        type_str = str(annotation).replace("typing.", "").replace("<class '", "").replace("'>", "")

        # Clean up the type string for better readability
        type_str = type_str.replace("schema_generator.", "")

        # Check if required
        is_required = field_info.is_required()

        # Get description
        description = field_info.description

        # Build field definition
        default = field_info.default
        if is_required:
            if description:
                print(f"    {field_name}: {type_str} = Field(description={description!r})")
            else:
                print(f"    {field_name}: {type_str}")
        else:
            from pydantic_core import PydanticUndefined

            if default is PydanticUndefined and field_info.default_factory is not None:
                default_repr = repr(field_info.default_factory())
            else:
                default_repr = repr(default)
            if description:
                print(
                    f"    {field_name}: {type_str} = "
                    f"Field(default={default_repr}, description={description!r})"
                )
            else:
                print(f"    {field_name}: {type_str} = {default_repr}")


# -----------------------------------------------------------------------------
# Post-processing: deterministic field policy enforcement
# -----------------------------------------------------------------------------


def _resolve_fallback(field: FieldSpec):
    has_default, default = _normalize_explicit_default(field)
    if has_default:
        return default
    if field.field_type in ("str", "date"):
        return ""
    if field.field_type in ("list[str]", "list[dict]"):
        return []
    return None


_LIST_FIELD_TYPES = ("list[str]", "list[dict]")


def _holds_items(
    key: str,
    value: object,
    requirements: ExtractionRequirements,
    record: dict | None = None,
) -> bool:
    """True when ``value`` is a nested-list schema's item list under ``key``.

    The items are dicts. ``key`` decides first: a key that is one of the record's
    own list fields holds that field's value, so a flat record's ``line_items``
    (``list[dict]``) is not read as the record's items (issue #141). A list of
    dicts under any other key is the container, even when an item field has the
    container's name (``event`` holding rows that each have an ``event``), since a
    scalar field cannot hold a list. A list with no items is recognised by its key
    alone; reading the first item alone took an empty collection for a flat
    record. Under a scalar field's name, though, an empty list is that field's
    value when ``record``, the answer the key is in, holds any of the other
    fields: a flat record whose ``status`` came back as ``[]`` keeps its policies.
    """
    if not isinstance(value, list):
        return False
    spec = next((f for f in requirements.fields if f.field_name == key), None)
    if spec is not None and spec.field_type in _LIST_FIELD_TYPES:
        # The record's own list field, unless its values cannot be that field's:
        # rows of dicts under a list[str] field name are the container's items.
        return spec.field_type == "list[str]" and bool(value) and isinstance(value[0], dict)
    if value:
        return isinstance(value[0], dict)
    if spec is not None and record is not None:
        # A nested-list answer is the container alone; a flat one has its fields.
        return not any(f.field_name in record for f in requirements.fields if f.field_name != key)
    return True


def apply_field_policies(data: dict, requirements: ExtractionRequirements) -> dict:
    spec_by_name = {f.field_name: f for f in requirements.fields}
    output = {}

    for name, field in spec_by_name.items():
        if name not in data:
            if field.required_in_output:
                output[name] = _resolve_fallback(field)
            continue

        value = data[name]

        if value is None:
            if field.nullable:
                output[name] = None
                continue
            value = _resolve_fallback(field)

        if field.field_type in NUMERIC_FIELD_TYPES and isinstance(value, str) and not value.strip():
            value = _resolve_fallback(field)

        if field.enum:
            value = _within_enum(field, value)

        output[name] = value

    for name, value in data.items():
        if name not in output:
            output[name] = value

    return output


def _map_over_composite(
    data: dict,
    requirements: CompositeExtractionRequirements,
    per_record: Callable[[dict, ExtractionRequirements], dict],
) -> dict:
    """Apply a flat per-record post-processor across a parent-with-children record.

    ``per_record`` runs once on the parent's own (scalar) fields, then once per
    item in each recognised child container using *that container's* own
    requirements. Applying the parent specs to child items would be wrong: it
    injects the parent's required fields into every child row.

    A container that was demoted to a ``list[str]`` parent field (see
    ``parse_nested_requirements``) is absent from ``children``, so it stays with
    the parent and is policed as the scalar list it now is. Any key belonging to
    neither side passes through untouched.
    """
    child_by_name = {c.container_name: c.requirements for c in requirements.children}

    parent_only = {k: v for k, v in data.items() if k not in child_by_name}
    output = per_record(parent_only, requirements.parent_requirements)

    for name, child_req in child_by_name.items():
        if name not in data:
            continue
        value = data[name]
        if isinstance(value, list):
            output[name] = [
                per_record(item, child_req) if isinstance(item, dict) else item for item in value
            ]
        else:
            output[name] = value

    return output


def apply_composite_field_policies(
    data: dict, requirements: CompositeExtractionRequirements
) -> dict:
    """``apply_field_policies`` for a ``parent_with_nested_list`` record.

    Policies are enforced against the parent requirements for the parent's own
    fields and against each child container's requirements for its items.
    """
    return _map_over_composite(data, requirements, apply_field_policies)


def normalize_composite_extracted_data(
    data: dict, requirements: CompositeExtractionRequirements
) -> dict:
    """``normalize_extracted_data`` for a ``parent_with_nested_list`` record."""
    return _map_over_composite(data, requirements, normalize_extracted_data)


# -----------------------------------------------------------------------------
# REUSABLE CLASS INTERFACE
# -----------------------------------------------------------------------------


# Compared per field. ``default`` is compared as the default the model actually gets
# (see :func:`_normalize_explicit_default`), so a switched-off explicit default counts
# and ``""`` versus ``None`` without one does not; descriptions are reported apart.
_COMPARED_ATTRIBUTES = (
    "field_type",
    "required_in_output",
    "nullable",
    "enum",
    "pattern",
    "format",
    "default",
)

_Requirements = Union["ExtractionRequirements", "CompositeExtractionRequirements"]


@dataclass
class FieldChange:
    """One field (or container) present in both schemas whose specification differs."""

    field_name: str
    """The field, prefixed with its child collection in a nested schema (``items.sku``);
    a container itself is named with a trailing ``[]`` (``items[]``), the schema as a
    whole as ``(schema)``."""
    changes: dict[str, tuple[object, object]]
    """Attribute name -> ``(approved value, new value)``."""


@dataclass
class SchemaDiff:
    """How a newly generated schema differs from the one a person approved.

    The requirement text steers which fields a generated schema gets, so a field can
    drop out or change between two runs. Show this diff to a person before the new
    schema replaces the approved one.

    ``is_empty`` is true only when nothing differs and nothing is unknown: no field or
    container added, removed or changed, no structure change, no reworded description
    (a description is part of what the extraction model reads, so "net" becoming
    "gross" changes the result) and no note that the structure could not be compared.
    ``changes_output`` is the narrower test: a field, container or structure change.
    Reworded descriptions are listed apart in ``wording``, with both texts.
    """

    added: list[str]
    removed: list[str]
    changed: list[FieldChange]
    structure: tuple[str, str] | None = None
    """``(approved, new)`` structure (``flat``, ``nested_list in records``, ...) when it
    changed; ``None`` when it is the same or the approved one was not given."""
    wording: list[FieldChange] = _dc_field(default_factory=list)
    notes: list[str] = _dc_field(default_factory=list)

    @property
    def changes_output(self) -> bool:
        return bool(self.added or self.removed or self.changed or self.structure)

    @property
    def is_empty(self) -> bool:
        return not (self.changes_output or self.wording or self.notes)

    def __str__(self) -> str:
        lines = []
        if self.structure:
            lines.append(f"! structure: {_shown(self.structure[0])} -> {_shown(self.structure[1])}")
        lines += [f"+ {_shown(name)}" for name in self.added]
        lines += [f"- {_shown(name)}" for name in self.removed]
        for change in self.changed:
            parts = ", ".join(
                f"{attr}: {_shown(old)} -> {_shown(new)}"
                for attr, (old, new) in change.changes.items()
            )
            lines.append(f"~ {_shown(change.field_name)} ({parts})")
        for c in self.wording:
            old, new = c.changes["description"]
            lines.append(f"~ {_shown(c.field_name)} (description: {_shown(old)} -> {_shown(new)})")
        if not lines:
            lines.append(
                "No changes to the approved schema."
                if not self.notes
                else "No field changes found, but the comparison is incomplete:"
            )
        lines += [f"  note: {n}" for n in self.notes]
        return "\n".join(lines)


_SHOWN_MAX = 200


def _shown(value) -> str:
    """``value`` for a person to read: quoted, control characters escaped, cut to 200.

    Names and values can come from a saved or edited dict, so a newline or a terminal
    code in them must not make up a line of the diff, and a huge value must not push
    the other lines out of view.
    """
    text = repr(value)
    return text if len(text) <= _SHOWN_MAX else text[: _SHOWN_MAX - 1] + "…"


def _coerce_requirements(value, what: str):
    """``value`` as requirements; a saved ``requirements`` dict is read as one.

    The dict is copied first: validation would otherwise write into the caller's dict.
    """
    if isinstance(value, (ExtractionRequirements, CompositeExtractionRequirements)):
        return value
    if isinstance(value, dict):
        value = copy.deepcopy(value)
        if value.get("structure_type") == "parent_with_nested_list":
            return CompositeExtractionRequirements.model_validate(value)
        return ExtractionRequirements.model_validate(value)
    raise TypeError(
        f"{what} must be ExtractionRequirements, CompositeExtractionRequirements or their "
        f"model_dump() dict, not {type(value).__name__}"
    )


_STRUCTURE_KINDS = ("flat", "nested_list", "parent_with_nested_list")


def _coerce_structure(value, what: str = "structure") -> StructureAnalysis | str | None:
    """``value`` as a structure: a :class:`StructureAnalysis`, its saved
    ``model_dump()`` dict (read as one), or one of the structure kinds.

    Raises ``ValueError`` for anything else, so a caller can check it before any
    model call.
    """
    if value is None or isinstance(value, StructureAnalysis):
        return value
    if isinstance(value, dict):
        try:
            return StructureAnalysis.model_validate(copy.deepcopy(value))
        except ValidationError as error:
            raise ValueError(
                f"{what} is not a saved StructureAnalysis: {error.error_count()} "
                "field(s) missing or invalid"
            ) from None
    if isinstance(value, str) and value in _STRUCTURE_KINDS:
        return value
    shown = _shown(value) if isinstance(value, str) else type(value).__name__
    raise ValueError(
        f"{what} must be a StructureAnalysis, its model_dump() dict or one of "
        f"{_STRUCTURE_KINDS}, not {shown}"
    )


def _structure_key(structure, requirements) -> tuple[str, str | None] | None:
    """``(kind, container)`` of the output's shape, or None when it cannot be told.

    The requirements decide where they can: parent-with-children requirements are that
    shape, and plain requirements are never it, whatever an analysis says (a failed
    parent-with-children parse falls back to flat ones). A string names only the kind.
    ``structure`` has been through :func:`_coerce_structure`.
    """
    if isinstance(requirements, CompositeExtractionRequirements):
        return ("parent_with_nested_list", None)
    if structure is None:
        return None
    if isinstance(structure, StructureAnalysis):
        kind, container = structure.structure_type, structure.parent_container_name
    else:
        kind, container = structure, None
    if kind == "parent_with_nested_list":
        kind = "flat"
    if kind != "nested_list":
        container = None
    return kind, _sanitize_field_name(container) if container else None


def _same_structure(a: tuple[str, str | None], b: tuple[str, str | None]) -> bool:
    """Same kind, and the same container where both name one (a container named on
    one side only gets a note in the diff instead)."""
    return a[0] == b[0] and (a[1] is None or b[1] is None or a[1] == b[1])


def _label(key: tuple[str, str | None]) -> str:
    return f"{key[0]} in {key[1]}" if key[1] else key[0]


def _fields_by_name(requirements) -> dict[str, FieldSpec]:
    if isinstance(requirements, CompositeExtractionRequirements):
        found = {f.field_name: f for f in requirements.parent_requirements.fields}
        for child in requirements.children:
            for f in child.requirements.fields:
                found[f"{child.container_name}.{f.field_name}"] = f
        return found
    return {f.field_name: f for f in requirements.fields}


def _containers(requirements) -> dict[str, ChildRequirements]:
    if isinstance(requirements, CompositeExtractionRequirements):
        return {f"{c.container_name}[]": c for c in requirements.children}
    return {}


def _effective(f: FieldSpec, attr: str):
    if attr == "default":
        honoured, value = _normalize_explicit_default(f)
        return value if honoured else None
    if attr == "enum" and f.enum is not None:
        return sorted(f.enum)
    return getattr(f, attr)


def compare_requirements(
    approved: _Requirements | dict,
    new: _Requirements | dict,
    *,
    approved_structure: StructureAnalysis | str | None = None,
    new_structure: StructureAnalysis | str | None = None,
) -> SchemaDiff:
    """The fields ``new`` adds, removes or changes compared with ``approved``.

    Fields are matched by name (``container.field`` inside a parent-with-children
    schema). A field whose type, output policy, allowed values, pattern, format or
    effective default differs is listed in ``changed`` with each change; a field whose
    description alone differs goes to ``wording``. A child container added or removed
    is listed as ``name[]``, and a changed container description in ``changed``.

    A flat schema and a nested-list one hold the same fields; only the structure tells
    them apart. Pass ``approved_structure`` and ``new_structure`` (a
    :class:`StructureAnalysis` or its ``model_dump()`` dict, or ``"flat"`` /
    ``"nested_list"``) to compare it; a parent-with-children schema is recognised from
    its requirements. A nested-list schema's list container (its name and description)
    is compared only when both structures are a :class:`StructureAnalysis` or its
    dict; a bare ``"nested_list"`` on either side adds a note instead. ``approved`` and
    ``new`` may also be the ``model_dump()`` dicts of saved requirements.
    """
    approved = _coerce_requirements(approved, "approved")
    new = _coerce_requirements(new, "new")
    old_fields, new_fields = _fields_by_name(approved), _fields_by_name(new)
    old_boxes, new_boxes = _containers(approved), _containers(new)
    changed, wording = [], []
    for name in old_fields.keys() & new_fields.keys():
        old, cur = old_fields[name], new_fields[name]
        diffs = {
            attr: (_effective(old, attr), _effective(cur, attr))
            for attr in _COMPARED_ATTRIBUTES
            if _effective(old, attr) != _effective(cur, attr)
        }
        if diffs:
            changed.append(FieldChange(field_name=name, changes=diffs))
        if old.description != cur.description:
            wording.append(
                FieldChange(
                    field_name=name, changes={"description": (old.description, cur.description)}
                )
            )
    for box in old_boxes.keys() & new_boxes.keys():
        box_changes = {
            attr: (getattr(old_boxes[box], attr), getattr(new_boxes[box], attr))
            for attr in ("container_description", "nullable")
            if getattr(old_boxes[box], attr) != getattr(new_boxes[box], attr)
        }
        if box_changes:
            changed.append(FieldChange(field_name=box, changes=box_changes))
    approved_structure = _coerce_structure(approved_structure, "approved_structure")
    new_structure = _coerce_structure(new_structure, "new_structure")
    old_key = _structure_key(approved_structure, approved)
    new_key = _structure_key(new_structure, new)
    notes = []
    if old_key is None or new_key is None:
        notes.append(
            "the structure of one schema is not known, so a flat versus nested-list "
            "change cannot be seen; pass approved_structure and new_structure"
        )
    elif old_key[0] == new_key[0] == "nested_list" and (old_key[1] is None or new_key[1] is None):
        notes.append(
            "the list container of one nested-list schema is not known, so a renamed "
            "container cannot be seen; pass its StructureAnalysis (or the model_dump() "
            'dict) instead of "nested_list"'
        )
    elif (
        old_key == new_key
        and old_key[0] == "nested_list"
        and isinstance(approved_structure, StructureAnalysis)
        and isinstance(new_structure, StructureAnalysis)
        and approved_structure.parent_description != new_structure.parent_description
    ):
        # The extraction model reads the list container's description too.
        changed.append(
            FieldChange(
                field_name=f"{old_key[1]}[]",
                changes={
                    "container_description": (
                        approved_structure.parent_description,
                        new_structure.parent_description,
                    )
                },
            )
        )
    structure = (
        (_label(old_key), _label(new_key))
        if old_key and new_key and not _same_structure(old_key, new_key)
        else None
    )
    return SchemaDiff(
        added=sorted(
            (new_fields.keys() - old_fields.keys()) | (new_boxes.keys() - old_boxes.keys())
        ),
        removed=sorted(
            (old_fields.keys() - new_fields.keys()) | (old_boxes.keys() - new_boxes.keys())
        ),
        changed=sorted(changed, key=lambda c: c.field_name),
        structure=structure,
        wording=sorted(wording, key=lambda c: c.field_name),
        notes=notes,
    )


@dataclass
class SchemaGenerationResult:
    """Structured return value from :meth:`SchemaGenerator.generate_schema_with_usage`.

    Attributes:
        schema: The generated Pydantic model class (same object that
            :meth:`SchemaGenerator.generate_schema` returns).
        requirements: Parsed field specifications. For parent_with_nested_list
            schemas this is a CompositeExtractionRequirements object containing
            separate parent and child requirements.
        structure_analysis: Whether the schema is flat or nested, plus
            the structure-detection reasoning.
        usage: Aggregated token usage across the underlying LLM calls
            (typically 2 — structure detection + requirement parsing).
            ``None`` when none of the responses carried a usage payload.
        duration_s: Wall-clock seconds the schema generation took.
        model: Resolved model identifier the calls used.
        diff: With ``approved_requirements``, how the new schema differs from the
            approved one; ``None`` without it.
    """

    schema: type[BaseModel]
    requirements: ExtractionRequirements | CompositeExtractionRequirements
    structure_analysis: StructureAnalysis
    usage: UsageRecord | None
    duration_s: float
    model: str
    diff: SchemaDiff | None = None


class SchemaGenerator:
    """
    Generates Pydantic schemas from natural language requirements.

    Automatically detects nested vs flat data structures and generates
    appropriate Pydantic models for structured data extraction.

    Features:
    - Smart structure detection (flat vs nested)
    - Type-safe Pydantic model generation
    - Support for Azure OpenAI and OpenAI
    - Field specification parsing (types, enums, patterns)

    Usage:
        # Create config once
        config = get_openai_config(use_azure=True)  # or use_azure=False for standard OpenAI

        # Initialize with config
        generator = SchemaGenerator(config=config)

        # Generate schema from requirements
        schema = generator.generate_schema(
            user_requirements="Extract invoice number, amount, and date..."
        )

        # Access generated models and requirements
        print(generator.extraction_model)
        print(generator.item_requirements)
        print(generator.get_schema_info())

        # Or call generate_schema_with_usage() to also receive token /
        # latency / cost in the return value.
    """

    def __init__(
        self,
        config: dict,
        model: str | None = None,
        *,
        temperature: float | None = 0.0,
        reasoning_effort: str | None = None,
    ):
        """
        Initialize the SchemaGenerator.

        Args:
            config: Provider configuration from get_llm_config(), or a legacy
                OpenAI configuration dict from get_openai_config().
            model: Optional model name override
            temperature: Sampling temperature for every schema-generation call.
                Defaults to ``0.0`` so the same requirements yield the same
                schema. ``None`` omits the parameter from the request.
            reasoning_effort: Reasoning effort for a reasoning deployment. The
                two settings are coupled: GPT-6 and GPT-5.6 accept a
                temperature only at effort ``"none"``. When this is ``None``
                (the default), ``config`` sets no effort and a temperature is
                set, the requirements parses send GPT-6 Sol/Luna and GPT-5.6
                Sol/Luna/Terra (by name or ``model_family``) ``"none"`` so the
                temperature applies; reasoning with free sampling sometimes
                dropped all but the first field. Structure detection and other
                models get no effort, since the non-reasoning models reject it.
                Pass an active effort, with ``temperature=None``, to make every
                call reason. See :func:`_schema_effort`.
        """
        self.config = config
        self.model = model if model else self.config["model"]
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self.client = build_compat_client(self.config)
        self.extraction_model = None
        self.item_requirements = None
        self.structure_analysis = None
        # Side-channel attributes populated by both generate_schema()
        # and generate_schema_with_usage(). Useful for callers who do
        # not want to switch methods just to read usage.
        self.last_usage: UsageRecord | None = None
        self.last_duration_s: float = 0.0

    def analyze_structure(self, user_requirements: str) -> StructureAnalysis:
        """
        Analyze if the requirements need nested or flat structure.

        Args:
            user_requirements: Natural language description of extraction task

        Returns:
            StructureAnalysis with structure type and descriptions
        """
        self.structure_analysis = detect_structure_type(
            user_requirements,
            client=self.client,
            model=self.model,
            temperature=self.temperature,
            reasoning_effort=self.reasoning_effort,
            config=self.config,
        )
        return self.structure_analysis

    def _generate_schema_inner(
        self, user_requirements: str
    ) -> tuple[type[BaseModel], UsageRecord | None, float]:
        """Run schema generation and capture aggregated usage + latency.

        Returns ``(model, usage, duration_s)``. Internal helper shared by
        :meth:`generate_schema` and :meth:`generate_schema_with_usage`.
        """
        usage_sink: list[dict[str, int]] = []
        with measure_duration() as elapsed:
            (
                self.extraction_model,
                self.item_requirements,
                self.structure_analysis,
            ) = parse_nested_requirements(
                user_requirements,
                client=self.client,
                model=self.model,
                temperature=self.temperature,
                reasoning_effort=self.reasoning_effort,
                config=self.config,
                _usage_sink=usage_sink,
            )
        duration_s = round(elapsed(), 3)

        # Aggregate usage dicts across the (typically 2) LLM calls.
        if usage_sink:
            totals = {
                "input_tokens": sum(u.get("input_tokens", 0) for u in usage_sink),
                "output_tokens": sum(u.get("output_tokens", 0) for u in usage_sink),
                "thinking_tokens": sum(u.get("thinking_tokens", 0) for u in usage_sink),
                "total_tokens": sum(u.get("total_tokens", 0) for u in usage_sink),
            }
            usage = (
                build_usage_record(_pricing_provider(self.client), self.model, totals, duration_s)
                if totals["total_tokens"] > 0
                else None
            )
        else:
            usage = None

        self.last_usage = usage
        self.last_duration_s = duration_s
        return self.extraction_model, usage, duration_s

    def generate_schema(self, user_requirements: str) -> type[BaseModel]:
        """
        Generate Pydantic schema from natural language requirements.

        Args:
            user_requirements: Natural language description of fields to extract

        Returns:
            Generated Pydantic model class (nested or flat).

        After the call, ``generator.last_usage`` and
        ``generator.last_duration_s`` expose token usage and wall-clock
        latency without having to switch to
        :meth:`generate_schema_with_usage`.
        """
        print("Generating schema from requirements...")
        self._generate_schema_inner(user_requirements)

        # Print the generated Pydantic model
        print("\n" + "=" * 80)
        print("GENERATED PYDANTIC MODEL")
        print("=" * 80)
        print_pydantic_schema(self.extraction_model, title="Extraction Schema")

        return self.extraction_model

    def generate_schema_with_usage(
        self,
        user_requirements: str,
        *,
        approved_requirements: ExtractionRequirements
        | CompositeExtractionRequirements
        | dict
        | None = None,
        approved_structure: StructureAnalysis | str | None = None,
    ) -> SchemaGenerationResult:
        """
        Generate schema and report token usage + latency + cost.

        Same input as :meth:`generate_schema`; returns a
        :class:`SchemaGenerationResult` aggregating usage across the
        underlying LLM calls (structure detection + requirement parsing).

        Args:
            user_requirements: Natural language description of fields to extract.
            approved_requirements: The requirements of the schema a person approved,
                e.g. from a saved schema. The result's ``diff`` then lists the fields
                the new schema adds, removes or changes, for a person to review
                before the new schema replaces the approved one. A saved
                ``requirements`` dict is accepted; anything else raises
                ``TypeError`` before any model call.
            approved_structure: The approved schema's structure (its
                :class:`StructureAnalysis` or its saved ``model_dump()`` dict, or
                ``"flat"`` / ``"nested_list"``), so a change between a flat and a
                nested-list schema shows in ``diff``; with the analysis or its dict, a
                renamed or reworded list container shows too. Anything else raises
                ``ValueError`` before any model call.
        """
        if approved_requirements is not None:
            approved_requirements = _coerce_requirements(
                approved_requirements, "approved_requirements"
            )
        # Checked before any model call, so a wrong value loses no paid generation.
        approved_structure = _coerce_structure(approved_structure, "approved_structure")
        print("Generating schema from requirements...")
        schema, usage, duration_s = self._generate_schema_inner(user_requirements)

        print("\n" + "=" * 80)
        print("GENERATED PYDANTIC MODEL")
        print("=" * 80)
        print_pydantic_schema(schema, title="Extraction Schema")

        return SchemaGenerationResult(
            schema=schema,
            requirements=self.item_requirements,
            structure_analysis=self.structure_analysis,
            usage=usage,
            duration_s=duration_s,
            model=self.model,
            diff=(
                compare_requirements(
                    approved_requirements,
                    self.item_requirements,
                    approved_structure=approved_structure,
                    new_structure=self.structure_analysis,
                )
                if approved_requirements is not None
                else None
            ),
        )

    def get_schema_info(self) -> dict:
        """
        Get information about the generated schema.

        Returns:
            Dict with schema information
        """
        if not self.extraction_model:
            return {"error": "No schema generated yet. Call generate_schema() first."}

        requirements = self.item_requirements
        if isinstance(requirements, CompositeExtractionRequirements):
            fields = {
                "parent": [f.field_name for f in requirements.parent_requirements.fields],
            }
            for child in requirements.children:
                fields[child.container_name] = [f.field_name for f in child.requirements.fields]
            field_count = len(requirements.parent_requirements.fields) + sum(
                len(child.requirements.fields) for child in requirements.children
            )
        else:
            fields = [f.field_name for f in requirements.fields] if requirements else []
            field_count = len(requirements.fields) if requirements else 0

        return {
            "model_name": self.extraction_model.__name__,
            "structure_type": self.structure_analysis.structure_type
            if self.structure_analysis
            else "unknown",
            "fields": fields,
            "field_count": field_count,
        }
