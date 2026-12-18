"""Report Writer v2 router: one CURACT stage of gaik's ReportWriter per request.

The client keeps the workspace between stages. A request sends the workspace files
the stage reads as ``artifacts``, and the result returns every workspace file after
the stage, so a person can edit them before running the next one.

gaik is imported inside the handlers (``_gaik``): the image installs gaik from PyPI,
so a release without ``report_writer`` breaks only this router, not the whole API.

``/web-research`` reports whether the optional web source is turned on; the search
itself runs inside ``POST /run`` (``stage="normalize"``) when ``web_research`` is sent.
gaik's WebResearcher searches the domains a user gives for what they ask, checks each
quote against the page it cites, and adds one Markdown source document to ``normalized/``
like an uploaded file. It is off unless the deployment configures it:
``WEB_RESEARCH_MODE`` (``searxng``, the default, with ``SEARXNG_URL``; or
``openai`` / ``claude`` on a matching provider), and optionally
``WEB_RESEARCH_ALLOWED_DOMAINS``, the comma-separated domains users may search.
Because it runs inside ``/run``, it passes the Report Writer gate (sign-in, approval or
trial, rate limit, report quota) and its tokens are folded into the stage's usage.
"""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import inspect
import json
import logging
import os
import queue
import re
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator

try:
    from utils import get_api_config, sse_event
    from utils.model_allow_list import chat_models, check_model, check_transcription_model
    from utils.model_settings import unsupported_option_detail
    from utils.report_runs import require_report_run_grant
except ImportError:
    from api.utils import get_api_config, sse_event
    from api.utils.model_allow_list import chat_models, check_model, check_transcription_model
    from api.utils.model_settings import unsupported_option_detail
    from api.utils.report_runs import require_report_run_grant
try:
    from utils.upload_check import upload_problem, without_image_metadata
except ImportError:
    from api.utils.upload_check import upload_problem, without_image_metadata

try:
    from utils.errors import component_error
except ImportError:
    from api.utils.errors import component_error

logger = logging.getLogger(__name__)
router = APIRouter()

_EXAMPLES = Path("implementation_layer/examples/software_modules/report_writer")
_STAGES = ("normalize", "curate", "synthesize", "proofread", "rebuild")
_ARTIFACT = re.compile(
    r"normalized/[\w.-]+\.(md|json)|knowledge/[\w.-]+\.json|report/sections/[\w.-]+\.md"
    r"|report/review_log\.json|report/proofread_log\.json|report/report\.md|sample_report\.md",
    re.ASCII,
)
_ARTIFACTS = TypeAdapter(dict[str, str])
_MAX_PROOFREAD_INSTRUCTIONS = 5000


def _errors(exc: ValidationError) -> str:
    """The validation errors without the submitted values, which may hold a secret."""
    return "; ".join(
        f"{'.'.join(map(str, e['loc'])) or 'input'}: {e['msg']}"
        for e in exc.errors(include_input=False, include_url=False)
    )


def _gaik():
    """gaik's Report Writer, imported per request (see the module docstring)."""
    from gaik.software_modules.report_writer import ReportSpec, ReportWriter

    return ReportWriter, ReportSpec


def _takes_source_precedence(spec_class) -> bool:
    """Whether the installed gaik's ReportSpec has ``source_precedence``. A release
    before it (0.11.1) refuses a spec with the key and has the curator resolve a
    conflict from the report instructions."""
    return "source_precedence" in getattr(spec_class, "model_fields", {})


def _examples_root() -> Path:
    """The repository's report_writer examples; the image copies them to the same path."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / _EXAMPLES).is_dir():
            return parent / _EXAMPLES
    raise HTTPException(500, f"Examples not found: no {_EXAMPLES.as_posix()} above {here}")


def _example_ids() -> list[str]:
    return sorted(p.parent.name for p in _examples_root().glob("*/report_spec.json"))


def _not_a_file_name(name: str) -> bool:
    """Whether a spec name can't name a file on any OS. Other names, whatever their
    characters, are allowed: gaik slugs them into the ASCII ids of the workspace files.
    The last test keeps a Windows dev server, where a backslash and ``C:`` split paths, inside
    ``inputs/``."""
    return name in (".", "..") or "/" in name or "\x00" in name or Path(name).name != name


def _paths(spec) -> list[Path]:
    """The source files of a spec, then its sample report."""
    sample = [spec.sample_report] if spec.sample_report else []
    return [p for paths in spec.sources.values() for p in paths] + sample


def _example(example_id: str):
    """Load an example spec, whose files must all exist under distinct names."""
    if example_id not in _example_ids():
        raise HTTPException(404, f"Unknown example: {example_id}")
    spec_class = _gaik()[1]
    path = _examples_root() / example_id / "report_spec.json"
    # An example may read files of a sibling example (project_meeting reads
    # ../../multi_source_report_generator/), so its paths may reach anywhere under the
    # examples' parent folder. A gaik before `root` reads them without that check.
    if "root" in inspect.signature(spec_class.load).parameters:
        spec = spec_class.load(path, root=_examples_root().parent)
    else:
        spec = spec_class.load(path)
    missing = [str(p.resolve()) for p in _paths(spec) if not p.is_file()]
    if missing:
        raise HTTPException(500, f"Example {example_id} is missing files: {', '.join(missing)}")
    names = [p.name for p in _paths(spec)]
    if len(set(names)) != len(names):
        raise HTTPException(500, f"Example {example_id} repeats a file name: {names}")
    return spec


def _example_web_research(example_id: str) -> dict | None:
    """The example's optional web search (``web_research.json``), checked like a request."""
    path = _examples_root() / example_id / "web_research.json"
    if not path.is_file():
        return None
    try:
        return WebResearchBody.model_validate_json(path.read_text(encoding="utf-8")).model_dump()
    except ValidationError as exc:
        raise HTTPException(500, f"Example {example_id} has an invalid web_research.json") from exc


def _result(stage: str, workspace: Path, result) -> dict:
    """Every allowed workspace file as text, the DOCX if the stage wrote one, and the token
    usage of the stage (empty for rebuild, which calls no model)."""
    files = {p.relative_to(workspace).as_posix(): p for p in workspace.rglob("*") if p.is_file()}
    docx = workspace / "report" / "report.docx"
    return {
        "stage": stage,
        "artifacts": {
            path: file.read_text(encoding="utf-8")
            for path, file in sorted(files.items())
            if _ARTIFACT.fullmatch(path)
        },
        "docx_b64": base64.b64encode(docx.read_bytes()).decode() if docx.is_file() else None,
        "usage": result.usage,
    }


# ---------------------------------------------------------------------------
# Example endpoints
# ---------------------------------------------------------------------------


@router.get("/examples")
async def list_examples():
    """Every example folder with a report_spec.json, with its files, and which spec keys
    of newer gaik releases the installed one takes (``supports``)."""
    examples = []
    for example_id in _example_ids():
        spec = _example(example_id)
        sample = spec.sample_report
        examples.append(
            {
                "id": example_id,
                "title": spec.title,
                "description": spec.description,
                "files": [
                    {"name": p.name, "source_class": source_class, "size": p.stat().st_size}
                    for source_class, paths in spec.sources.items()
                    for p in paths
                ],
                "sample_report": (
                    {"name": sample.name, "size": sample.stat().st_size} if sample else None
                ),
                "web_research": _example_web_research(example_id),
            }
        )
    return {
        "examples": examples,
        "supports": {"source_precedence": _takes_source_precedence(_gaik()[1])},
    }


@router.get("/examples/{example_id}/spec")
async def get_example_spec(example_id: str):
    """The example spec with every file reduced to its name, as ``/run`` takes it."""
    spec = _example(example_id)
    data = spec.model_dump(mode="json")
    data["sources"] = {k: [p.name for p in v] for k, v in spec.sources.items()}
    data["sample_report"] = spec.sample_report.name if spec.sample_report else None
    return data


@router.get("/examples/{example_id}/files/{name}")
async def get_example_file(example_id: str, name: str):
    """Serve a source or the sample report of an example; any other name is a 404."""
    files = {p.name: p for p in _paths(_example(example_id))}
    if name not in files:
        raise HTTPException(404, f"{name} is not a file of example {example_id}")
    return FileResponse(files[name], filename=name)


# ---------------------------------------------------------------------------
# Stage endpoint (SSE streaming)
# ---------------------------------------------------------------------------


def _check_spec_models(models, stage: str) -> None:
    """Each step's model must be one the demo offers (utils/model_allow_list.py); the
    transcription model in normalize only, the stage that transcribes."""
    if models is None:
        return
    chat = chat_models()
    for step in ("vision", "curator", "writer", "reviewer"):
        check_model(getattr(models, step, None), chat, f"{step} model")
    if stage == "normalize":
        check_transcription_model(getattr(models, "transcription", None))


@router.post("/run", dependencies=[Depends(require_report_run_grant)])
async def run_stage(
    stage: str = Form(...),
    spec: str = Form(...),
    artifacts: UploadFile = File(...),
    files: list[UploadFile] = File([]),
    sample_report: UploadFile | None = File(None),
    web_research: str | None = Form(None),
    proofread_instructions: str | None = Form(None),
):
    """Run one stage in a fresh workspace. Returns a Server-Sent Events stream.

    ``web_research`` (normalize only, optional): a JSON object with ``instructions``,
    ``domains``, ``output_language``, ``search_language`` and ``source_class`` (``primary``
    or ``secondary``, the default). The stage then also searches those domains and adds the
    findings to ``normalized/`` as one more source of that class, a Markdown document.

    ``proofread_instructions`` (proofread only, optional): custom proofreading instructions
    replacing the default checks while keeping surgical-edit and heading guardrails.

    Events:
        ``progress``  {"message": str}  — one per progress message of the stage
        ``result``    {"stage", "artifacts", "docx_b64", "usage"}
        ``error``     {"message": str}
    """
    if stage not in _STAGES:
        raise HTTPException(400, f"Unknown stage {stage!r}; use one of {', '.join(_STAGES)}")
    writer_class, spec_class = _gaik()
    try:
        parsed = spec_class.model_validate_json(spec)
    except ValidationError as exc:
        raise HTTPException(400, f"Invalid spec: {_errors(exc)}") from exc
    _check_spec_models(getattr(parsed, "models", None), stage)
    names = [str(p) for p in _paths(parsed)]
    if bad := [n for n in names if _not_a_file_name(n)]:
        raise HTTPException(400, f"Spec files must be file names, not paths: {bad}")
    if len(set(names)) != len(names):
        raise HTTPException(400, f"Spec file names must be distinct: {names}")
    try:
        workspace_files = _ARTIFACTS.validate_json(await artifacts.read())
    except ValidationError as exc:
        raise HTTPException(
            400, f"artifacts must be a JSON object of path to text: {_errors(exc)}"
        ) from exc
    if bad := [k for k in workspace_files if not _ARTIFACT.fullmatch(k)]:
        raise HTTPException(400, f"Artifact paths not allowed: {bad}; allowed: {_ARTIFACT.pattern}")
    # Uploads pair with the spec names by position: browsers and undici escape some
    # characters of a multipart file name, while the spec JSON carries names exactly.
    uploads = [*files, *([sample_report] if sample_report else [])]
    if stage == "normalize":
        expected = sum(len(paths) for paths in parsed.sources.values())
        if len(files) != expected:
            raise HTTPException(
                400,
                f"Upload one file per spec source, in spec order: expected {expected}, "
                f"got {len(files)}",
            )
        if (sample_report is None) != (parsed.sample_report is None):
            raise HTTPException(400, "Upload a sample_report exactly when the spec names one")
    elif files or sample_report:
        raise HTTPException(400, f"Upload files only for normalize, not for {stage}")
    web = _web_request(web_research, stage)
    proofread_text = _proofread_instructions_request(proofread_instructions, stage)

    config = get_api_config()
    tmp = Path(tempfile.mkdtemp(prefix="report_writer_v2_"))
    inputs, workspace = tmp / "inputs", tmp / "workspace"
    try:
        inputs.mkdir()
        (inputs / "report_spec.json").write_text(spec, encoding="utf-8")
        report_spec = spec_class.load(inputs / "report_spec.json")
        (inputs / "report_spec.json").unlink()  # a source may have the same name
        for name, upload in zip(names, uploads):
            data = await upload.read()
            problem = await upload_problem(Path(name).suffix, data, check_type=False)
            if problem is not None:
                raise HTTPException(problem.status, f"{name}: {problem.message}")
            data = await without_image_metadata(Path(name).suffix, data)
            try:
                # "x" refuses to overwrite: names that differ only in case collide on a
                # case-insensitive dev machine.
                with (inputs / name).open("xb") as out:
                    out.write(data)
            except OSError as exc:
                logger.warning("Cannot store an uploaded file name: %s", type(exc).__name__)
                raise HTTPException(
                    400,
                    f"The server cannot store a file named {name!r}. Rename it and try again.",
                ) from exc
        for path, text in workspace_files.items():
            (workspace / path).parent.mkdir(parents=True, exist_ok=True)
            (workspace / path).write_text(text, encoding="utf-8")
    except BaseException:
        shutil.rmtree(tmp)
        raise

    messages: queue.Queue[str] = queue.Queue()
    outcome: dict = {}
    done = threading.Event()
    cancelled = threading.Event()

    def progress(message: str) -> None:
        if cancelled.is_set():
            raise RuntimeError("Cancelled by the client")
        messages.put(message)

    def run() -> None:
        # The worker owns the temp dir, so a disconnect cannot delete files under it.
        try:
            writer = writer_class(config)
            if stage == "rebuild":
                result = writer.rebuild(report_spec, workspace)
            elif stage == "proofread":
                if hasattr(writer, "proofread"):
                    result = writer.proofread(
                        report_spec,
                        workspace,
                        instructions=proofread_text,
                        progress_callback=progress,
                    )
                else:
                    result = _proofread_fallback(
                        config,
                        report_spec,
                        workspace,
                        instructions=proofread_text,
                        progress_callback=progress,
                    )
            else:
                result = getattr(writer, stage)(report_spec, workspace, progress_callback=progress)
            if web is not None:
                _add_web_source(config, web, workspace, result, progress)
            outcome["result"] = _result(stage, workspace, result)
        except Exception as exc:
            outcome["error"] = unsupported_option_detail(exc) or component_error(
                exc, f"The {stage} stage"
            )
        finally:
            try:
                shutil.rmtree(tmp)
            finally:
                done.set()

    threading.Thread(target=run, daemon=True).start()

    async def event_stream():
        loop = asyncio.get_running_loop()
        last_heartbeat = loop.time()
        try:
            while not done.is_set() or not messages.empty():
                try:
                    message = messages.get_nowait()
                except queue.Empty:
                    await asyncio.sleep(0.1)
                    if loop.time() - last_heartbeat > 15:
                        # SSE comment — keeps proxy connections alive
                        yield ": heartbeat\n\n"
                        last_heartbeat = loop.time()
                    continue
                yield sse_event("progress", {"message": message})
            if "error" in outcome:
                yield sse_event("error", {"message": outcome["error"]})
            else:
                yield sse_event("result", outcome["result"])
        finally:
            # A closed or cancelled stream means the client left: stop at the next message.
            cancelled.set()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# Web research: an optional source document
# ---------------------------------------------------------------------------

_WEB_MODES = ("searxng", "openai", "claude")
_WEB_OFF = "Web search is not turned on in this demo."
_WEB_LIMITS = {"max_searches": 4, "max_sources": 6}
_WEB_TIMEOUT_SECONDS = 240.0


def _web_research_installed() -> bool:
    """Whether the installed gaik includes ``web_research`` (PyPI image may lag the repo)."""
    return importlib.util.find_spec("gaik.software_components.web_research") is not None


def _web_settings() -> dict:
    """The deployment's web research settings, read per request."""
    mode = (os.getenv("WEB_RESEARCH_MODE") or "searxng").strip().lower()
    searxng_url = (os.getenv("SEARXNG_URL") or "").strip()
    allowed = [
        d.strip().lower()
        for d in (os.getenv("WEB_RESEARCH_ALLOWED_DOMAINS") or "").split(",")
        if d.strip()
    ]
    if not _web_research_installed() or mode not in _WEB_MODES:
        enabled = False
    elif mode == "searxng":
        enabled = bool(searxng_url)
    else:
        # A native mode is on only when the deployment chose it.
        enabled = bool(os.getenv("WEB_RESEARCH_MODE"))
    return {"enabled": enabled, "mode": mode, "searxng_url": searxng_url, "allowed": allowed}


def _domain_allowed(domain: str, allowed: list[str]) -> bool:
    return not allowed or any(domain == a or domain.endswith(f".{a}") for a in allowed)


_LANGUAGE_CODES = {
    "english": "en",
    "finnish": "fi",
    "suomi": "fi",
    "swedish": "sv",
    "svenska": "sv",
}


class WebResearchBody(BaseModel):
    instructions: str = Field(min_length=10, max_length=2000)
    domains: list[str] = Field(min_length=1, max_length=10)
    output_language: str | None = Field(default=None, max_length=12)
    search_language: str | None = Field(default=None, max_length=12)
    source_class: Literal["primary", "secondary"] = "secondary"

    @field_validator("output_language", "search_language")
    @classmethod
    def _language_code(cls, value: str | None) -> str | None:
        """A language name, as a report spec gives it ("English"), becomes its code."""
        if value is None:
            return None
        return _LANGUAGE_CODES.get(value.strip().lower(), value.strip())


@router.get("/web-research")
async def web_research_settings():
    """Whether web search is on, its mode and the domains users may search (empty: any)."""
    settings = _web_settings()
    return {
        "enabled": settings["enabled"],
        "mode": settings["mode"] if settings["enabled"] else None,
        "allowed_domains": settings["allowed"],
        "max_domains": 10,
        **_WEB_LIMITS,
    }


def _web_request(raw: str | None, stage: str):
    """Check a run's web search before any upload is stored: off unless the deployment
    turned it on, normalize only, and only the domains the deployment allows."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    if stage != "normalize":
        raise HTTPException(400, f"Web search runs with normalize, not with {stage}")
    settings = _web_settings()
    if not settings["enabled"]:
        raise HTTPException(503, _WEB_OFF)
    try:
        body = WebResearchBody.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(400, f"Invalid web search: {_errors(exc)}") from exc
    try:
        from gaik.software_components.web_research import ResearchRequest
    except ImportError as exc:
        raise HTTPException(503, "The installed gaik has no web research component.") from exc
    try:
        request = ResearchRequest(
            instructions=body.instructions,
            domains=body.domains,
            output_language=body.output_language,
            search_language=body.search_language,
            **_WEB_LIMITS,
        )
    except ValidationError as exc:
        raise HTTPException(400, f"Invalid web search: {_errors(exc)}") from exc
    if refused := [d for d in request.domains if not _domain_allowed(d, settings["allowed"])]:
        raise HTTPException(
            400,
            f"These domains cannot be searched in this demo: {', '.join(refused)}. "
            f"Allowed: {', '.join(settings['allowed'])}",
        )
    return {
        "request": request,
        "mode": settings["mode"],
        "searxng_url": settings["searxng_url"],
        "source_class": body.source_class,
    }


_WEB_LABELS = {"search": "Searching", "read": "Reading", "fetch": "Fetching", "write": "Writing"}


def _merge_web_usage(target: dict, web_usage: dict) -> None:
    """Fold WebResearcher's usage into the stage's ``prompt_tokens`` / ``completion_tokens`` /
    ``total_tokens`` so the web app records both native search and support LLM tokens."""
    native_in = web_usage["input_tokens"] if isinstance(web_usage.get("input_tokens"), int) else 0
    native_out = (
        web_usage["output_tokens"] if isinstance(web_usage.get("output_tokens"), int) else 0
    )
    llm_in = (
        web_usage["llm_prompt_tokens"] if isinstance(web_usage.get("llm_prompt_tokens"), int) else 0
    )
    llm_out = (
        web_usage["llm_completion_tokens"]
        if isinstance(web_usage.get("llm_completion_tokens"), int)
        else 0
    )
    llm_total = (
        web_usage["llm_total_tokens"] if isinstance(web_usage.get("llm_total_tokens"), int) else 0
    )
    prompt = native_in + llm_in
    completion = native_out + llm_out
    added_total = native_in + native_out + max(llm_total, llm_in + llm_out)
    if prompt:
        target["prompt_tokens"] = target.get("prompt_tokens", 0) + prompt
    if completion:
        target["completion_tokens"] = target.get("completion_tokens", 0) + completion
    if added_total:
        base = target.get("total_tokens")
        if isinstance(base, int):
            target["total_tokens"] = base + added_total
        elif added_total != prompt + completion:
            prior = (target.get("prompt_tokens", 0) - prompt) + (
                target.get("completion_tokens", 0) - completion
            )
            target["total_tokens"] = prior + added_total
        else:
            target["total_tokens"] = target.get("prompt_tokens", 0) + target.get(
                "completion_tokens", 0
            )
    for key in ("web_search_calls", "web_search_requests", "web_fetch_requests"):
        value = web_usage.get(key)
        if isinstance(value, int):
            target[key] = target.get(key, 0) + value


def _add_web_source(config, web: dict, workspace: Path, result, progress) -> None:
    """Run the web search and save its document in ``normalized/`` like a normalized file:
    ``<id>.md`` and an entry in ``sources.json``, a source of type ``web`` in the class the
    user chose."""
    from gaik.software_components.source_normalizer import NormalizedSource, NormalizedSources
    from gaik.software_components.source_normalizer.models import source_id
    from gaik.software_components.web_research import WebResearcher

    progress("Web search: " + ", ".join(web["request"].domains))

    def on_event(kind: str, detail: str) -> None:
        if kind in _WEB_LABELS:
            progress(f"{_WEB_LABELS[kind]} {detail}".strip())

    with WebResearcher(
        config,
        mode=web["mode"],
        searxng_url=web["searxng_url"] or None,
        timeout_seconds=_WEB_TIMEOUT_SECONDS,
    ) as researcher:
        found = researcher.run(web["request"], on_event=on_event)
    _merge_web_usage(result.usage, found.usage)
    if not found.findings:
        progress("Web search found no verified results. Only uploaded sources will be used.")
        return
    folder = workspace / "normalized"
    sources = NormalizedSources.load(folder)
    taken = {s.file for s in sources.sources}
    name = found.source_document_name()
    stem, n = name.removesuffix(".md"), 2
    while name in taken:
        name, n = f"{stem}_{n}.md", n + 1
    sources.sources.append(
        NormalizedSource(
            id=source_id(len(sources.sources) + 1, name),
            file=name,
            source_class=web["source_class"],
            source_type="web",
            tool=f"WebResearcher ({web['mode']})",
            text=found.to_source_document(),
        )
    )
    sources.save(folder)
    progress(
        f"Web search: {len(found.findings)} findings from {len(found.sources)} pages, "
        f"saved as {name}"
    )


# ---------------------------------------------------------------------------
# Full-report proofreading: optional Stage 4 (with fallback for pinned gaik)
# ---------------------------------------------------------------------------

_DEFAULT_PROOFREAD_INSTRUCTIONS = """\
(a) Formatting and proofreading:
- Fix typos, spelling, grammar, punctuation, broken words and clearly awkward phrasing.
- Fix obvious Markdown defects: broken subheadings, malformed bullet or numbered lists, \
broken tables, unbalanced bold/italic markers or code fences, stray template or prompt \
artifacts, and any duplicated section heading inside a section body.

(b) Whole-report coherence and section fit:
- Harmonize terminology, entity naming, tense, voice, capitalization, units and list \
formatting across sections so the report reads as one cohesive document.
- Smooth obvious cross-section seams, awkward transitions or verbatim repetition where \
one section repeats another unnecessarily, without dropping substantive findings.
- Ensure summary and recommendation sections use consistent names and terms with the \
technical sections they reference."""


def _proofread_instructions_request(raw: str | None, stage: str) -> str | None:
    """Validate optional ``proofread_instructions``: allowed only on ``proofread``."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    if stage != "proofread":
        raise HTTPException(400, f"Proofread instructions run with proofread, not with {stage}")
    text = raw.strip()
    if len(text) > _MAX_PROOFREAD_INSTRUCTIONS:
        raise HTTPException(
            400,
            f"Proofread instructions must be at most {_MAX_PROOFREAD_INSTRUCTIONS} characters",
        )
    return text


def _proofread_fallback(
    config: dict,
    spec,
    workspace: Path,
    *,
    instructions: str | None,
    progress_callback,
):
    """Run full-report proofreading directly via ``DraftReviewer`` when the installed
    PyPI ``gaik`` release does not yet ship ``ReportWriter.proofread()``."""
    from gaik.software_components.draft_reviewer import DraftReviewer
    from gaik.software_components.report_synthesizer.models import Report, ReportSection

    folder = workspace / "report"
    report = Report.load(folder)
    sample_path = workspace / "sample_report.md"
    sample = (
        sample_path.read_text(encoding="utf-8-sig")
        if getattr(spec, "sample_report", None) is not None and sample_path.is_file()
        else None
    )
    progress_callback("Proofreading full report")

    citations = getattr(spec.settings, "citations", True)
    citation_rule = (
        "Keep existing source citations consistent with the report rules in report_rules."
        if citations
        else "Ensure no inline source citations, file names or page references remain."
    )
    body = (instructions or "").strip() or _DEFAULT_PROOFREAD_INSTRUCTIONS
    checks = (
        f"Document language: {spec.language}.\n\n"
        f"{body}\n\n"
        "Allowed and disallowed operations:\n"
        "- Surgical edits only: never rewrite full sections or whole paragraphs; change "
        "only the specific phrase, sentence or Markdown syntax needed.\n"
        "- Do not invent, add or infer facts, numbers, dates, names or conclusions, and "
        "do not alter verified figures, dates or source attributions.\n"
        "- Preserve every (missing: <item>) marker and every Unresolved: conflict marker.\n"
        f"- {citation_rule}\n"
        "- Do not add, remove, rename or reorder the document title (`# ...`) or any "
        "top-level section heading (`## ...`), and do not leave a section empty.\n"
        "- Include enough surrounding words in each 'search' (typically 1-2 sentences or "
        "the nearest heading) so it matches letter-for-letter exactly once in the document."
    )
    section_lines = [
        f"{i}. ## {s.title} (id: {s.id})"
        + (f"\n   Instructions: {s.instructions.strip()}" if s.instructions.strip() else "")
        for i, s in enumerate(spec.sections, start=1)
    ]
    reference: dict[str, str] = {
        "report_rules": "\n\n".join(
            [
                f"Report title: {spec.title}",
                f"Language: {spec.language}",
                f"Citations enabled: {'yes' if citations else 'no'}",
                f"Report instructions:\n{spec.instructions.strip() or '(none)'}",
                "Sections (in exact order):\n" + "\n".join(section_lines),
            ]
        )
    }
    if sample and sample.strip():
        reference["format_reference"] = (
            "Format, length and tone reference only — contributes ZERO content:\n\n"
            + sample.strip()
        )

    reviewer = DraftReviewer(
        config,
        spec.models.reviewer,
        max_attempts=spec.settings.review_attempts,
        chat_options=spec.settings.reviewer.chat_kwargs(),
    )
    result = reviewer.review(report.markdown, reference=reference, instructions=checks)

    head, *blocks = re.split(r"^## ", result.text.strip(), flags=re.MULTILINE)
    expected_titles = [s.title for s in report.sections]
    found_titles = [b.partition("\n")[0].strip() for b in blocks]
    if head.strip() != f"# {report.title}" or found_titles != expected_titles:
        raise RuntimeError(
            "Proofread edit altered top-level report structure: "
            f"expected headings {expected_titles}, found {found_titles}"
        )
    sections = []
    for existing, block in zip(report.sections, blocks, strict=True):
        text = block.partition("\n")[2].strip()
        if not text:
            raise RuntimeError(f"Proofread edit left section {existing.title!r} empty")
        sections.append(ReportSection(id=existing.id, title=existing.title, text=text))

    updated = Report(
        title=report.title,
        sections=sections,
        review_log=report.review_log,
        usage=reviewer.client.usage.snapshot(),
    )
    updated.save(folder, docx=spec.settings.docx)
    (folder / "proofread_log.json").write_text(
        json.dumps(
            {
                "applied": [e.model_dump() for e in result.applied],
                "unresolved": [e.model_dump() for e in result.unresolved],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    progress_callback(
        f"Finished proofreading: {len(result.applied)} edits applied, "
        f"{len(result.unresolved)} unresolved"
    )
    return updated
