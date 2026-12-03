"""Vision Extractor router - single-pass PDF/image to structured data."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

try:
    from utils import (
        MODEL,
        get_api_config,
        require_vision,
        get_model_options,
        load_saved_requirements,
        load_saved_schema,
        schema_to_python_source,
        validate_file_size,
    )
except ImportError:
    from api.utils import (
        MODEL,
        get_api_config,
        require_vision,
        get_model_options,
        load_saved_requirements,
        load_saved_schema,
        schema_to_python_source,
        validate_file_size,
    )

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

try:
    from utils.citations import (
        SOURCE_INSTRUCTION,
        SOURCES_FIELD,
        UploadedDocument,
        check_sources,
        with_sources,
    )
    from utils.model_settings import get_request_api_config, provider_error_detail
    from utils.schema import SCHEMA_FORMAT_VERSION
    from utils.schema_view import describe_fields, specs_by_name, structure_of
except ImportError:
    from api.utils.citations import (
        SOURCE_INSTRUCTION,
        SOURCES_FIELD,
        UploadedDocument,
        check_sources,
        with_sources,
    )
    from api.utils.model_settings import get_request_api_config, provider_error_detail
    from api.utils.schema import SCHEMA_FORMAT_VERSION
    from api.utils.schema_view import describe_fields, specs_by_name, structure_of

try:
    from utils.upload_check import upload_problem, without_image_metadata
except ImportError:
    from api.utils.upload_check import upload_problem, without_image_metadata

try:
    from utils.errors import error_detail
    from utils.model_allow_list import check_team_tier, offered_to
except ImportError:
    from api.utils.errors import error_detail
    from api.utils.model_allow_list import check_team_tier, offered_to

router = APIRouter()
logger = logging.getLogger(__name__)

SUPPORTED_SUFFIXES = {
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".tiff",
    ".tif",
    ".bmp",
}

Provider = Literal["openai", "azure", "claude", "google"]
ReasoningEffort = Literal["low", "medium", "high"]

_OPENAI_MODELS = tuple(
    value.strip()
    for value in os.getenv("DEMO_OPENAI_MODELS", "gpt-6-luna,gpt-6-sol,gpt-6.2-sol").split(",")
    if value.strip()
)
PROVIDER_MODELS: dict[str, tuple[str, ...]] = {
    "openai": _OPENAI_MODELS,
    "azure": _OPENAI_MODELS,
    "claude": tuple(
        os.getenv("DEMO_CLAUDE_MODELS", "claude-sonnet-5-5,claude-haiku-5-5").split(",")
    ),
    # Gemini 4 Argon and Carbon are team-only (utils/model_settings.py). Of the
    # Gemini 4 models, Neon and Hydrogen left line prices empty on test receipts
    # (2026-11-19, docs/MODEL_REQUIREMENTS.md) and are not offered. Gemini 3.8 Flash
    # is not either: in Vertex AI's `eu`, where the demo runs Gemini, it answered
    # nearly every call with 429 on 2026-12-02.
    "google": tuple(os.getenv("DEMO_GOOGLE_MODELS", "gemini-4-argon,gemini-4-carbon").split(",")),
}

AITTA_REFUSAL = (
    "The Vision Extractor does not run on CSC Aitta: its models took 5 to 15 minutes per "
    "receipt here and refused scanned pages as too large. Pick a GPT, Claude or Gemini "
    "model in the model menu."
)


EXAMPLE_SCHEMA_ID = "example"
EXAMPLE_SCHEMA_DIR = Path(__file__).parent.parent / "schemas" / "vision_extractor_example"
EXAMPLE_TASK_PATH = EXAMPLE_SCHEMA_DIR / "task.txt"
EXAMPLE_SCHEMA_PATH = EXAMPLE_SCHEMA_DIR / "schema.py"
EXAMPLE_REQUIREMENTS_PATH = EXAMPLE_SCHEMA_DIR / "requirements.json"

# The ready-made schemas of the demo's examples: one folder each, with the task they were
# made from. A task that is exactly an example's uses it; any other task, an edited example
# included, gets a schema made for the session only.
DEMO_EXAMPLES_DIR = Path(__file__).parent.parent / "schemas" / "vision_extractor_examples"
DEMO_EXAMPLE_PREFIX = "example:"

TEMPORARY_SCHEMA_LIMIT = 500


@dataclass(frozen=True)
class TemporarySchema:
    user_requirements: str
    schema: type[BaseModel]
    requirements: Any
    created_at: float


# Temporary custom schemas are intentionally process-local and never persisted.
_temporary_schemas: OrderedDict[str, TemporarySchema] = OrderedDict()


def _normalize_task_text(value: str) -> str:
    """Normalize transport-specific newlines before task identity checks."""
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()


def _validate_suffix(filename: str | None) -> None:
    """Raise 400 if the filename is missing or has an unsupported suffix."""
    if not filename:
        raise HTTPException(status_code=400, detail="One of the files has no filename")
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported file type: {suffix}. "
                f"Supported: {', '.join(sorted(SUPPORTED_SUFFIXES))}"
            ),
        )


def _annotation_name(annotation: Any) -> str:
    return (
        str(annotation)
        .replace("typing.", "")
        .replace("<class '", "")
        .replace("'>", "")
        .replace("gaik.software_components.extractor.schema.", "")
    )


def _field_descriptors(schema: type[BaseModel]) -> list[dict]:
    """Describe the actual runtime model rather than intermediate LLM fields."""
    return [
        {
            "name": name,
            "type": _annotation_name(field.annotation),
            "description": field.description or "",
            "required": field.is_required(),
        }
        for name, field in schema.model_fields.items()
    ]


class GenerateSchemaRequest(BaseModel):
    user_requirements: str


class GenerateSchemaResponse(BaseModel):
    schema_code: str
    schema_name: str
    structure_type: str
    fields: list[dict]
    schema_id: str
    schema_source: Literal["example", "temporary"]
    user_requirements: str
    # The schema for people: every field with its plain type, rule and nested records.
    field_table: list[dict] = []
    # The requirements the schema was built from, as the file the demo would save.
    requirements_json: str = ""


class UsageMetadata(BaseModel):
    provider: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    thinking_tokens: int | None = None
    total_tokens: int | None = None
    cost_usd: float | None = None


_USAGE_FIELDS = (
    "provider",
    "model",
    "input_tokens",
    "output_tokens",
    "thinking_tokens",
    "total_tokens",
    "cost_usd",
)


class VisionExtractResponse(BaseModel):
    data: dict
    verification: dict | None = None
    # Where each value was read, checked against the PDF text layer (include_sources).
    sources: dict | None = None
    model: str
    documents_processed: int
    duration_s: float
    usage: UsageMetadata | None = None


def _with_uploaded_names(node: Any, uploaded_names: dict[str, str]) -> Any:
    """Verification entries with ``file`` as the uploaded name, not the temporary one.

    Only an entry of the text-layer check (it has ``found_in_text``) is changed, so
    an extracted field that happens to be called ``file`` keeps its value.
    """
    if isinstance(node, list):
        return [_with_uploaded_names(item, uploaded_names) for item in node]
    if not isinstance(node, dict):
        return node
    if "found_in_text" in node and isinstance(node.get("file"), str):
        return {**node, "file": uploaded_names.get(node["file"], node["file"])}
    return {key: _with_uploaded_names(value, uploaded_names) for key, value in node.items()}


def _usage_from(usage: Any) -> UsageMetadata | None:
    if usage is None:
        return None
    return UsageMetadata(**{name: getattr(usage, name, None) for name in _USAGE_FIELDS})


def _field_table(schema: type[BaseModel], requirements: Any) -> list[dict]:
    dump = getattr(requirements, "model_dump", None)
    specs = specs_by_name(dump(mode="json")) if dump else None
    return describe_fields(schema, specs)


def _requirements_json(
    schema: type[BaseModel],
    requirements: Any,
    structure_type: str,
    user_requirements: str,
) -> str:
    dump = getattr(requirements, "model_dump", None)
    payload = {
        "schema_format_version": SCHEMA_FORMAT_VERSION,
        "model_name": schema.__name__,
        "requirements_type": structure_type,
        "user_requirements": _normalize_task_text(user_requirements),
        "requirements": dump(mode="json") if dump else None,
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _schema_response(
    schema: type[BaseModel],
    requirements: Any,
    schema_id: str,
    schema_source: Literal["example", "temporary"],
    user_requirements: str,
) -> GenerateSchemaResponse:
    table = _field_table(schema, requirements)
    structure_type = structure_of(table)
    return GenerateSchemaResponse(
        schema_code=schema_to_python_source(schema),
        schema_name=schema.__name__,
        structure_type=structure_type,
        fields=_field_descriptors(schema),
        schema_id=schema_id,
        schema_source=schema_source,
        user_requirements=user_requirements,
        field_table=table,
        requirements_json=_requirements_json(
            schema, requirements, structure_type, user_requirements
        ),
    )


@lru_cache(maxsize=1)
def _load_example_schema() -> tuple[str, type[BaseModel], Any]:
    """Load the immutable schema committed for the built-in PO/BOM example."""
    if not all(
        path.is_file()
        for path in (EXAMPLE_TASK_PATH, EXAMPLE_SCHEMA_PATH, EXAMPLE_REQUIREMENTS_PATH)
    ):
        raise RuntimeError("The built-in Vision Extractor example schema is incomplete")

    user_requirements = _normalize_task_text(EXAMPLE_TASK_PATH.read_text(encoding="utf-8"))
    loaded = load_saved_requirements(
        EXAMPLE_REQUIREMENTS_PATH,
        expected_user_requirements=user_requirements,
    )
    if loaded is None:
        raise RuntimeError("The built-in Vision Extractor example schema is stale")

    model_name, requirements = loaded
    schema = load_saved_schema(EXAMPLE_SCHEMA_PATH, model_name)
    return user_requirements, schema, requirements


def _demo_example_ids() -> list[str]:
    """The ids of the committed demo examples that have a complete schema folder."""
    if not DEMO_EXAMPLES_DIR.is_dir():
        return []
    return sorted(
        folder.name
        for folder in DEMO_EXAMPLES_DIR.iterdir()
        if all((folder / name).is_file() for name in ("task.txt", "schema.py", "requirements.json"))
    )


@lru_cache(maxsize=32)
def _load_demo_example(example_id: str) -> tuple[str, type[BaseModel], Any]:
    """Load the committed schema of one demo example: (task, schema, requirements)."""
    folder = DEMO_EXAMPLES_DIR / example_id
    task = _normalize_task_text((folder / "task.txt").read_text(encoding="utf-8"))
    loaded = load_saved_requirements(folder / "requirements.json", expected_user_requirements=task)
    if loaded is None:
        raise RuntimeError(f"The schema of the example '{example_id}' is stale")
    model_name, requirements = loaded
    return task, load_saved_schema(folder / "schema.py", model_name), requirements


def _demo_example_for_task(user_requirements: str) -> str | None:
    """The id of the demo example whose task is exactly this text, if there is one."""
    wanted = _normalize_task_text(user_requirements)
    for example_id in _demo_example_ids():
        if _load_demo_example(example_id)[0] == wanted:
            return example_id
    return None


def _remember_temporary_schema(
    user_requirements: str,
    schema: type[BaseModel],
    requirements: Any,
) -> str:
    schema_id = uuid.uuid4().hex
    _temporary_schemas[schema_id] = TemporarySchema(
        user_requirements=_normalize_task_text(user_requirements),
        schema=schema,
        requirements=requirements,
        created_at=time.monotonic(),
    )
    _temporary_schemas.move_to_end(schema_id)
    while len(_temporary_schemas) > TEMPORARY_SCHEMA_LIMIT:
        _temporary_schemas.popitem(last=False)
    return schema_id


def _resolve_requested_schema(schema_id: str, user_requirements: str):
    normalized_requirements = _normalize_task_text(user_requirements)
    if schema_id.startswith(DEMO_EXAMPLE_PREFIX):
        example_id = schema_id.removeprefix(DEMO_EXAMPLE_PREFIX)
        if example_id not in _demo_example_ids():
            raise HTTPException(status_code=410, detail="That example schema does not exist.")
        example_task, schema, requirements = _load_demo_example(example_id)
        if normalized_requirements != example_task:
            raise HTTPException(
                status_code=409,
                detail="The extraction task changed. Generate and preview a new schema first.",
            )
        return schema, requirements
    if schema_id == EXAMPLE_SCHEMA_ID:
        example_task, schema, requirements = _load_example_schema()
        if normalized_requirements != example_task:
            raise HTTPException(
                status_code=409,
                detail=(
                    "The extraction task no longer matches the built-in example schema. "
                    "Generate and preview a new schema first."
                ),
            )
        return schema, requirements

    cached = _temporary_schemas.get(schema_id)
    if cached is None:
        raise HTTPException(
            status_code=410,
            detail="The temporary schema is unavailable. Generate and preview it again.",
        )
    if _normalize_task_text(cached.user_requirements) != normalized_requirements:
        raise HTTPException(
            status_code=409,
            detail="The extraction task changed. Generate and preview a new schema first.",
        )
    _temporary_schemas.move_to_end(schema_id)
    return cached.schema, cached.requirements


def _server_model() -> str:
    """The model the server is configured with, the same one the other demos use."""
    try:
        return str(get_api_config()["model"])
    except Exception:
        return MODEL


def _offered_models(provider: str) -> tuple[str, ...]:
    """The models of a provider; the server's own model is always among the OpenAI/Azure ones.

    Google and Claude offer none without credentials, so the demo does not show a provider
    that fails (the LLM Judge panel takes its Claude judge from here too).
    """
    models = PROVIDER_MODELS[provider]
    if provider == "google" and not any(
        os.getenv(name) for name in ("GOOGLE_API_KEY", "GEMINI_API_KEY", "GOOGLE_PROJECT_ID")
    ):
        return ()
    if provider == "claude" and not (
        os.getenv("ANTHROPIC_API_KEY")
        or (os.getenv("ANTHROPIC_FOUNDRY_API_KEY") and os.getenv("ANTHROPIC_FOUNDRY_RESOURCE"))
    ):
        return ()
    if provider in {"openai", "azure"}:
        server_model = _server_model()
        if server_model not in models:
            return (server_model, *models)
    return models


def _provider_settings(provider: Provider, model: str) -> tuple[str, bool, bool]:
    if model not in _offered_models(provider):
        raise HTTPException(
            status_code=422,
            detail=f"Model '{model}' is not available for provider '{provider}'.",
        )

    if provider in {"openai", "azure"}:
        return "openai", bool(os.getenv("AZURE_API_KEY")), False
    if provider == "claude":
        use_foundry = bool(os.getenv("AZURE_API_KEY") and os.getenv("ANTHROPIC_FOUNDRY_RESOURCE"))
        return "claude", use_foundry, False

    use_vertex = bool(os.getenv("GOOGLE_PROJECT_ID"))
    return "google", False, use_vertex


@router.get("/example-schema", response_model=GenerateSchemaResponse)
async def get_example_schema():
    """Return the immutable schema bundled with the PO/BOM demo."""
    try:
        user_requirements, schema, requirements = _load_example_schema()
        return _schema_response(
            schema,
            requirements,
            EXAMPLE_SCHEMA_ID,
            "example",
            user_requirements,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=provider_error_detail(exc)) from exc


@router.post("/generate-schema", response_model=GenerateSchemaResponse)
async def generate_schema(request: GenerateSchemaRequest):
    """Generate an in-memory schema that will never replace the example schema."""
    user_requirements = _normalize_task_text(request.user_requirements)
    if not user_requirements:
        raise HTTPException(status_code=400, detail="No requirements provided")

    try:
        # The task of an example, unchanged: its ready-made schema, no model call.
        example_id = _demo_example_for_task(user_requirements)
        if example_id is not None:
            task, schema, requirements = _load_demo_example(example_id)
            return _schema_response(
                schema, requirements, f"{DEMO_EXAMPLE_PREFIX}{example_id}", "example", task
            )

        from gaik.software_components.extractor import SchemaGenerator

        config = get_api_config()
        generator = SchemaGenerator(config, model=config["model"], **get_model_options(config))
        schema = await run_in_threadpool(
            generator.generate_schema, user_requirements=user_requirements
        )
        requirements = generator.item_requirements
        schema_id = _remember_temporary_schema(user_requirements, schema, requirements)
        logger.info("Generated temporary vision-extractor schema %s", schema_id)
        return _schema_response(
            schema,
            requirements,
            schema_id,
            "temporary",
            user_requirements,
        )
    except HTTPException:
        raise
    except ImportError as exc:
        raise HTTPException(
            status_code=500, detail=error_detail(exc, "Loading the extractor")
        ) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=provider_error_detail(exc)) from exc


@router.post("", response_model=VisionExtractResponse)
async def extract_vision(
    files: list[UploadFile] = File(..., description="PDF/image files (multi-doc supported)"),
    user_requirements: str = Form(..., description="Natural-language extraction task"),
    schema_id: str = Form(..., description="Reviewed example or temporary schema ID"),
    model_provider: Provider = Form("openai"),
    model: str | None = Form(None, description="Defaults to the server's model"),
    reasoning_effort: ReasoningEffort = Form("medium"),
    merge_table: bool = Form(False),
    additional_instructions: str | None = Form(None),
    include_verification: bool = Form(False),
    include_sources: bool = Form(False),
):
    """Extract with the exact pre-built schema selected in the demo UI."""
    if not files:
        raise HTTPException(status_code=400, detail="No files provided")
    normalized_user_requirements = _normalize_task_text(user_requirements)
    if not normalized_user_requirements:
        raise HTTPException(status_code=400, detail="No requirements provided")

    extraction_model, requirements = _resolve_requested_schema(
        schema_id, normalized_user_requirements
    )
    model = model or _server_model()
    request_config = get_request_api_config()
    if request_config is not None:
        if request_config.get("provider") == "aitta":
            raise HTTPException(status_code=400, detail=AITTA_REFUSAL)
        require_vision(request_config)
        model = request_config["model"]
        lib_provider, use_azure, vertex_ai = "openai", request_config["provider"] == "azure", False
    else:
        lib_provider, use_azure, vertex_ai = _provider_settings(model_provider, model)
        # A team-only model needs the team tier (utils/model_allow_list.py).
        check_team_tier(model)

    for uploaded_file in files:
        _validate_suffix(uploaded_file.filename)

    temp_paths: list[Path] = []
    documents: list[UploadedDocument] = []
    uploaded_names: dict[str, str] = {}
    try:
        for uploaded_file in files:
            content = await validate_file_size(uploaded_file)
            suffix = Path(uploaded_file.filename or "").suffix.lower()
            if (problem := await upload_problem(suffix, content)) is not None:
                raise HTTPException(status_code=problem.status, detail=problem.message)
            content = await without_image_metadata(suffix, content)
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp.write(content)
                temp_paths.append(Path(tmp.name))
            documents.append(UploadedDocument(uploaded_file.filename or "", Path(tmp.name)))
            uploaded_names[Path(tmp.name).name] = uploaded_file.filename or ""

        try:
            from gaik.software_components.vision_extractor import VisionExtractor
        except ImportError as exc:
            logger.warning("VisionExtractor is not available: %s", exc)
            raise HTTPException(
                status_code=500,
                detail=(
                    "VisionExtractor not available. "
                    "Update to gaik>=0.5.10 or install the toolkit from source."
                ),
            ) from exc

        instructions = (additional_instructions or "").strip()
        if include_sources:
            # The citations are an extra field of the schema, so they come in the same call.
            extraction_model = with_sources(extraction_model)
            instructions = f"{instructions}\n\n{SOURCE_INSTRUCTION}".strip()

        try:
            extractor = VisionExtractor(
                **({"api_config": request_config} if request_config is not None else {}),
                model_provider=lib_provider,
                model=model,
                reasoning_effort=(
                    get_model_options(request_config)["reasoning_effort"]
                    if request_config
                    else reasoning_effort
                ),
                merge_table=merge_table,
                use_azure=use_azure,
                vertex_ai=vertex_ai,
                additional_instructions=instructions or None,
                include_verification=include_verification,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Failed to initialize VisionExtractor for provider "
                    f"'{model_provider}': {provider_error_detail(exc)}. "
                    "Check that the relevant provider credentials are configured."
                ),
            ) from exc

        try:
            result = await run_in_threadpool(
                extractor.extract,
                file_paths=temp_paths,
                user_requirements=normalized_user_requirements,
                extraction_model=extraction_model,
                requirements=requirements,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=500, detail=f"Vision extraction failed: {provider_error_detail(exc)}"
            ) from exc

        # The text-layer check names the file a value is in; the extractor read
        # the server's temporary copy, so give the user's file name back.
        data = _with_uploaded_names(dict(result.data), uploaded_names)
        verification = _with_uploaded_names(result.verification, uploaded_names)
        sources = None
        if include_sources:
            raw_sources = data.pop(SOURCES_FIELD, None)
            if isinstance(verification, dict):
                verification = {k: v for k, v in verification.items() if k != SOURCES_FIELD}
            sources = await run_in_threadpool(check_sources, raw_sources, data, documents)

        return VisionExtractResponse(
            data=data,
            verification=verification,
            sources=sources,
            model=result.model,
            documents_processed=result.documents_processed,
            duration_s=result.duration_s,
            usage=_usage_from(result.usage),
        )
    finally:
        for path in temp_paths:
            path.unlink(missing_ok=True)


@router.get("/models")
async def model_catalogue():
    # Team-only models are listed only for the team, like the server model menu.
    return {
        "models": {name: offered_to(_offered_models(name)) for name in PROVIDER_MODELS},
        "default": _server_model(),
    }
