"""PoC package generation for wizard_api sessions (#93).

Wraps the V1 scaffolder (``solution_wizard.scaffolder.scaffold_poc``) so the UI
can turn an approved blueprint into the runnable ``poc/`` package that #151's
listing and zip endpoints already serve. Deterministic: no API calls, no LLM.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib.util
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from wizard_api.services import artifact_sync, blueprint_service, scaffold_guard
from wizard_api.services.test_page_versions import TEST_PAGE_FILES, TEST_PAGE_VERSIONS

try:
    from solution_wizard.blueprint import Blueprint
    from solution_wizard.scaffolder import scaffold_poc
    from solution_wizard.v2_adapter import v2_to_v1_dict

    _SOLUTION_WIZARD_AVAILABLE = True
except ImportError:  # pragma: no cover - optional in minimal installs
    _SOLUTION_WIZARD_AVAILABLE = False

try:
    from solution_wizard.scaffolder import TEMPLATES_DIR as _TEMPLATES_DIR
    from solution_wizard.scaffolder import TEST_PAGE_TEMPLATES as _TEST_PAGE_TEMPLATES
except ImportError:  # pragma: no cover - without solution_wizard there is nothing to compare
    _TEMPLATES_DIR = None
    _TEST_PAGE_TEMPLATES = {}

logger = logging.getLogger(__name__)


class PlaceholderBlueprintError(RuntimeError):
    """Nothing has been designed yet: the blueprint is still the seed (#181)."""


class PocGenerationError(RuntimeError):
    pass


class UnscaffoldableBlueprintError(PocGenerationError):
    """A name in the blueprint would reach generated code unchecked (scaffold_guard)."""


class PackageFolderError(PocGenerationError):
    """``poc/`` is not a plain folder of the session, so nothing is written into it."""


#: Records what *we* scaffolded, so a later run can tell its own output apart
#: from files the agent wrote during the conversation. See ``_clear_previous``.
#: It lives beside ``poc/`` rather than inside it, so the package the user
#: downloads is exactly what the scaffolder produced — no wizard bookkeeping.
MANIFEST_NAME = ".wizard-scaffold.json"

#: Subtrees a regeneration must never touch: the user's sample inputs, the
#: results of an earlier run, and hand-curated eval ground truth.
#: Written as POSIX parts, the same form ``_normalise`` gives a manifest entry.
_PRESERVED_DIRS = ("sample_input", "output", "evals/ground_truth")

#: What makes ``poc/`` a package. The agent writes ``schemas/`` and ``prompts/``
#: already at the schema-design step, long before any package exists, so those
#: alone are work in progress for the scaffolder to build on — not a finished
#: PoC to keep.
_PACKAGE_ENTRYPOINT = "run_poc.py"


def solution_wizard_available() -> bool:
    return _SOLUTION_WIZARD_AVAILABLE


def regular_file(path: str | os.PathLike, root: str | os.PathLike) -> bool:
    """A real file inside ``root``: not a symlink, and not reached through one.

    Everything under the session directory may have been written by the agent,
    and only the session's own files are part of what the API hands out.
    """
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    real_root = os.path.realpath(root)
    real = os.path.realpath(path)
    return real.startswith(real_root + os.sep)


def package_files(poc_dir: str | os.PathLike) -> list[str]:
    """The real files of ``poc/`` that the API lists and zips.

    Without environment files that would hold keys (``is_secret_name``): one
    the agent or a tool left in the package is never listed, downloaded or
    sent to the sandbox. A package's settings without their values belong in
    ``.env.example``.
    """
    return [relative for relative in regular_files(poc_dir) if not is_secret_name(relative)]


def regular_files(root: str | os.PathLike) -> list[str]:
    """The real files under ``root``, relative to it; symlinked files and folders are skipped."""
    found = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(folder, d))]
        for name in names:
            path = os.path.join(folder, name)
            if regular_file(path, root):
                found.append(os.path.relpath(path, root))
    return sorted(found)


def _blueprint_fingerprint(v1: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(v1, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _agent_v1_draft(output_dir: str | None) -> dict[str, Any] | None:
    """The agent's own V1 blueprint (``<output_dir>/use_case.blueprint.json``),
    when it is present and valid.

    The agent writes this complete V1 blueprint at spec generation. It carries
    ``selected_modules`` and the real ``input_types``, so scaffolding from it
    wires the case's own pattern (``audio_to_structured`` /
    ``document_to_structured`` / ``rag``). ``v2_to_v1_dict`` is minimal — it
    leaves ``selected_modules`` empty, drops the module into
    ``selected_building_blocks`` and hard-codes ``input_types`` to ``["text"]``
    — so ``_determine_pattern`` never matches and the scaffolder falls back to
    ``_generic`` (``template_wired: False``, a TODO stub for ``run_poc.py``).
    See #167. Returns None when there is no readable, valid draft, so the caller
    falls back to the conversion.
    """
    if not output_dir:
        return None
    try:
        with open(Path(output_dir) / "use_case.blueprint.json", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        Blueprint.model_validate(data)
    except Exception:  # noqa: BLE001 - not a valid V1 blueprint; convert instead
        return None
    return data


def build_v1_blueprint(
    v2_blueprint: dict[str, Any],
    *,
    session_id: str,
    output_dir: str | None = None,
    target_output_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The V1 blueprint the scaffolder expects.

    Prefers the agent's own draft (``use_case.blueprint.json``) when it is
    present and valid: it carries the selected module and real input types, so
    the scaffolder wires the case's own pattern. Only when there is no valid
    draft does it fall back to ``v2_to_v1_dict``, whose minimal output always
    scaffolds ``_generic`` (#167).

    ``v2_to_v1_dict`` fills ``target_output_spec`` with a placeholder
    (``schema_name: "Output"``, one ``result`` field) because a V2 blueprint
    does not carry the output fields — those are agreed separately at the
    Specification step and live on the session. The session override below
    keeps the agreed schema whichever source produced the blueprint; without it
    a converted blueprint would ship a one-field dummy schema.
    """
    v1 = _agent_v1_draft(output_dir)
    if v1 is None:
        v1 = v2_to_v1_dict(v2_blueprint, session_id=session_id)
    if target_output_spec and target_output_spec.get("fields"):
        v1["target_output_spec"] = target_output_spec
    return v1


def _normalise(relative: Any) -> str | None:
    """A manifest entry as a plain relative POSIX path, or None if it is not one.

    Every check on an entry uses this one value, so ``./sample_input/a.pdf`` and
    ``sample_input/a.pdf`` are the same file to all of them. Absolute paths and
    any ``..`` part are refused; ``.`` parts are dropped.
    """
    if not isinstance(relative, str) or not relative or "\x00" in relative:
        return None
    path = PurePosixPath(relative.replace(os.sep, "/"))
    if path.is_absolute() or os.path.isabs(relative):
        return None
    parts = [part for part in path.parts if part != "."]
    if not parts or ".." in parts:
        return None
    return "/".join(parts)


def _is_preserved(relative: str) -> bool:
    """Whether a normalised entry lies in a subtree regeneration must not touch."""
    return any(relative == keep or relative.startswith(keep + "/") for keep in _PRESERVED_DIRS)


def _valid_manifest(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    files = data.get("files", [])
    if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
        return False
    hashes = data.get("hashes", {})
    if not isinstance(hashes, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in hashes.items()
    ):
        return False
    blueprint = data.get("blueprint")
    return blueprint is None or isinstance(blueprint, str)


def _read_manifest(root: Path) -> dict[str, Any] | None:
    """The previous run's manifest, or None when there is none we can use.

    The manifest lives in the session directory, which the agent can write. A
    manifest of the wrong shape counts as no manifest at all, so it can never
    make a generation fail.
    """
    path = root / MANIFEST_NAME
    if not os.path.lexists(path):
        return None
    try:
        if os.path.islink(path) or not path.is_file():
            raise ValueError("not a regular file")
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not _valid_manifest(data):
            raise ValueError("unexpected shape")
    except (OSError, ValueError) as exc:
        logger.warning("ignoring the scaffold manifest of a session: %s", exc)
        return None
    return {
        "blueprint": data.get("blueprint"),
        "files": data.get("files", []),
        "hashes": data.get("hashes", {}),
    }


def _manifest_files(manifest: dict[str, Any]) -> set[str]:
    """The normalised package paths a manifest claims."""
    return {n for n in (_normalise(f) for f in manifest.get("files", [])) if n is not None}


def _linked_part(poc_dir: Path, relative: str) -> Path | None:
    """The first symlink on the way to ``relative`` inside ``poc_dir``, the entry included."""
    current = poc_dir
    for part in relative.split("/"):
        current = current / part
        if current.is_symlink():
            return current
    return None


def _manifest_file(poc_dir: Path, relative: Any) -> Path | None:
    """The package file a manifest entry names, if it is a real file inside ``poc/``."""
    normalised = _normalise(relative)
    if normalised is None or _linked_part(poc_dir, normalised) is not None:
        return None
    target = poc_dir / normalised
    return target if regular_file(target, poc_dir) else None


def _remove_links(poc_dir: Path) -> None:
    """Remove every symlink inside ``poc/``, without following any of them.

    The scaffolder writes its files with ``Path.write_text``, which follows a
    link, so a link left at a path it writes would send that file outside the
    package. A link is never part of a package (``regular_files`` skips them),
    so removing one loses nothing the user can download.
    """
    for folder, dirs, names in os.walk(poc_dir):
        for name in [*dirs, *names]:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                try:
                    os.unlink(path)
                except OSError:  # pragma: no cover - the write-through check below still holds
                    logger.warning("could not remove a link inside a PoC package")
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(folder, d))]


def _clear_previous(poc_dir: Path, manifest: dict[str, Any]) -> None:
    """Delete the files our own previous run wrote.

    The scaffolder deliberately leaves an existing ``schemas/output_schema.py``
    alone, so that a schema the user reviewed during the conversation is not
    overwritten. That guard would also freeze *our* schema, making a
    regeneration after a blueprint change a silent no-op. Clearing only what
    this manifest claims keeps both properties: the agent's files survive, ours
    are refreshed.

    A symlink at (or on the way to) a manifest path is removed as a link and
    never followed, so its target stays as it is.
    """
    for relative in sorted(_manifest_files(manifest)):
        if _is_preserved(relative):
            continue
        link = _linked_part(poc_dir, relative)
        try:
            if link is not None:
                link.unlink()
            elif regular_file(poc_dir / relative, poc_dir):
                (poc_dir / relative).unlink()
        except OSError:  # pragma: no cover - best effort, scaffolder rewrites anyway
            pass


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _agent_edited(poc_dir: Path, manifest: dict[str, Any]) -> bool:
    """Whether the agent rewrote any file our last run wrote.

    The agent finishes a composed pipeline by wiring the ``run_poc.py`` we
    scaffolded (there is no template for it). A regeneration that cleared "our"
    files would silently put the TODO stub back over that work. Manifests
    written before hashes were recorded cannot tell, and count as unedited.
    """
    hashes = manifest.get("hashes")
    for relative, digest in (hashes if isinstance(hashes, dict) else {}).items():
        normalised = _normalise(relative)
        if normalised is None or _is_preserved(normalised):
            continue
        target = _manifest_file(poc_dir, normalised)
        try:
            if target is not None and _file_hash(target) != digest:
                return True
        except OSError:  # pragma: no cover - unreadable counts as not ours to judge
            continue
    return False


def _agent_package(poc_dir: Path) -> dict[str, Any]:
    return {
        "generated": True,
        "source": "agent",
        "scaffolded": False,
        "pattern": "",
        "template_wired": True,
        "files": _relative_files(poc_dir),
        "regenerated": False,
        "blueprint_changed": False,
    }


def _relative_files(poc_dir: Path) -> list[str]:
    return [f for f in package_files(poc_dir) if "__pycache__" not in Path(f).parts]


def generate_poc(
    v2_blueprint: dict[str, Any],
    *,
    session_id: str,
    output_dir: str,
    target_output_spec: dict[str, Any] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Scaffold ``<output_dir>/poc`` from the session's active blueprint.

    Returns the pattern the scaffolder picked, the files now in the package,
    and whether this replaced an earlier scaffold of ours.

    A package the *agent* produced during the conversation is left alone unless
    ``force`` says otherwise: the agent wires the real GAIK component for the
    case's own pattern and can add synthetic test data and an eval rubric,
    which this deterministic scaffolder cannot reproduce. Overwriting it would
    trade a working, case-specific PoC for a generic template.
    """
    if not _SOLUTION_WIZARD_AVAILABLE:
        raise PocGenerationError("solution_wizard package is not installed")
    if not output_dir:
        raise PocGenerationError("session has no output_dir")

    root = Path(output_dir)
    poc_dir = root / "poc"
    if poc_dir.is_symlink() or (poc_dir.exists() and not poc_dir.is_dir()):
        logger.warning("refusing to generate a PoC: the package path is not a plain folder")
        raise PackageFolderError(
            "the PoC package location is not a plain folder, so it cannot be regenerated"
        )
    previous = _read_manifest(root)

    if not force:
        if previous is None and (poc_dir / _PACKAGE_ENTRYPOINT).is_file():
            # No manifest and an entrypoint of its own: the agent built the package.
            return _agent_package(poc_dir)
        if previous is not None and _agent_edited(poc_dir, previous):
            # We scaffolded it, then the agent wired it: the package is now theirs.
            return _agent_package(poc_dir)

    # The seed blueprint is editable scenery, not a design. Without the agent's
    # draft on disk there is nothing to scaffold from, and the skeleton this used
    # to write wired nothing and explained nothing (#181).
    if blueprint_service.is_placeholder(v2_blueprint) and not artifact_sync.has_draft_blueprint(
        output_dir
    ):
        raise PlaceholderBlueprintError(
            "the blueprint is still the placeholder: nothing has been designed yet, "
            "so there is nothing to scaffold. Work through the wizard to Gate 2 first."
        )

    try:
        v1 = build_v1_blueprint(
            v2_blueprint,
            session_id=session_id,
            output_dir=output_dir,
            target_output_spec=target_output_spec,
        )
    except Exception as exc:  # noqa: BLE001 - the adapter's own errors, named for the user
        raise PocGenerationError(
            f"blueprint could not be adapted for the scaffolder: {exc}"
        ) from exc
    try:
        # The scaffolder pastes these values into source it then executes; see
        # scaffold_guard. The fingerprint below stays on the blueprint as written.
        blueprint = Blueprint.model_validate(scaffold_guard.safe_for_scaffolding(v1))
    except scaffold_guard.UnsafeBlueprintError as exc:
        raise UnscaffoldableBlueprintError(f"blueprint is not scaffoldable: {exc}") from exc
    except Exception as exc:  # pydantic ValidationError and friends
        raise PocGenerationError(f"blueprint is not scaffoldable: {exc}") from exc

    # Files already here that our last run did not write are the agent's — the
    # schema and extraction prompt approved in the conversation. The scaffolder
    # builds on them, and leaving them out of the manifest keeps a later
    # regeneration from deleting them.
    ours_before = _manifest_files(previous) if previous else set()
    agent_files = set(_relative_files(poc_dir)) - ours_before if poc_dir.is_dir() else set()

    if previous:
        _clear_previous(poc_dir, previous)
    if poc_dir.is_dir():
        _remove_links(poc_dir)

    try:
        result = scaffold_poc(blueprint, root)
    except Exception as exc:
        raise PocGenerationError(f"scaffolding failed: {exc}") from exc

    files = _relative_files(poc_dir)
    fingerprint = _blueprint_fingerprint(v1)
    try:
        with open(root / MANIFEST_NAME, "w", encoding="utf-8") as fh:
            ours = [f for f in files if f not in agent_files]
            json.dump(
                {
                    "blueprint": fingerprint,
                    "files": ours,
                    "hashes": {f: _file_hash(poc_dir / f) for f in ours},
                },
                fh,
                indent=2,
            )
    except OSError as exc:  # pragma: no cover - the package itself is fine
        raise PocGenerationError(f"could not record the scaffold manifest: {exc}") from exc

    return {
        "generated": True,
        "source": "scaffolder",
        "scaffolded": True,
        "pattern": result.get("pattern", ""),
        "template_wired": bool(result.get("template_wired")),
        "files": files,
        "regenerated": previous is not None,
        "blueprint_changed": previous is None or previous.get("blueprint") != fingerprint,
    }


def discard_poc(output_dir: str) -> None:
    """Remove a generated package. Only used by tests and by callers that need
    a clean slate — never wired to a route, because losing a PoC should not be
    one request away."""
    if not output_dir:
        return
    shutil.rmtree(Path(output_dir) / "poc", ignore_errors=True)


#: What a package must have before it is offered as a download. The customer's
#: test report found the download button live as soon as *any* file existed, so
#: a package with no README, no requirements.txt and an unwired entrypoint could
#: be taken away and did nothing when run.
README_NAME = "README.md"
REQUIREMENTS_NAME = "requirements.txt"


def package_problems(poc_dir: str) -> list[str]:
    """What is missing or broken before this package can be handed to a user.

    Empty means ready. Nothing in the package is executed here: the entrypoint
    is parsed, not imported, because it is agent-written code and the api holds
    the model credentials. The checks cover what a first run would trip over at
    once: a missing file, an entrypoint that does not parse or wires no gaik
    component (a call that exists only in a comment does not count), an import
    that cannot be resolved, and a schema file gaik cannot load.
    """
    problems: list[str] = []

    entrypoint = os.path.join(poc_dir, _PACKAGE_ENTRYPOINT)
    if not regular_file(entrypoint, poc_dir):
        problems.append(f"{_PACKAGE_ENTRYPOINT} is missing")
    else:
        with open(entrypoint, encoding="utf-8", errors="replace") as fh:
            source = fh.read()
        problems.extend(_entrypoint_problems(source, poc_dir))

    requirements = os.path.join(poc_dir, REQUIREMENTS_NAME)
    if not regular_file(requirements, poc_dir):
        problems.append(f"{REQUIREMENTS_NAME} is missing")
    else:
        with open(requirements, encoding="utf-8", errors="replace") as fh:
            if "gaik" not in fh.read():
                problems.append(f"{REQUIREMENTS_NAME} does not require gaik")

    if not regular_file(os.path.join(poc_dir, README_NAME), poc_dir):
        problems.append(f"{README_NAME} is missing")

    problems.extend(_schema_problems(poc_dir))
    problems.extend(_transcription_problems(poc_dir))
    problems.extend(_test_page_problems(poc_dir))
    problems.extend(_page_trace_problems(poc_dir))
    return problems


#: The file the page's extraction view reads each value's source from.
_TRACE_ENDING = "_source_trace.json"
#: The scaffolder's own files at the package root: the page's server names the trace
#: file to read it, and none of them writes it, so they say nothing about the run.
_FIXED_PACKAGE_FILES = frozenset(
    {"app.py", "poc_output.py", "input_bundle.py", "document_manifest.py", "provider_config.py"}
)
_TRACE_SKIP_DIRS = frozenset(
    {"sample_input", "output", "evals", "ui", "__pycache__", "venv", "env", "node_modules"}
)


def _page_trace_problems(poc_dir: str) -> list[str]:
    """A page that shows each value's source with no run code that writes the sources.

    The page (``ui/solution.json``, ``page.evidence``) shows the quote and page of each
    value from ``output/<input>_source_trace.json``. Without that file it shows the
    values alone, and nothing says the sources are missing. The package's own Python
    files are read as text, not run: a name that ends in ``_source_trace.json``
    anywhere in them counts.
    """
    description = os.path.join(poc_dir, "ui", "solution.json")
    if not regular_file(description, poc_dir):
        return []
    try:
        with open(description, encoding="utf-8") as fh:
            page = json.load(fh).get("page")
    except (OSError, ValueError, AttributeError):
        return []
    if not isinstance(page, dict) or page.get("evidence") is not True:
        return []
    for current, dirs, names in os.walk(poc_dir):
        relative = os.path.relpath(current, poc_dir)
        # Not the run's folders, the test data or an environment.
        dirs[:] = [
            d
            for d in dirs
            if d not in _TRACE_SKIP_DIRS
            and not d.startswith(".")
            and not os.path.exists(os.path.join(current, d, "pyvenv.cfg"))
        ]
        for name in names:
            if not name.endswith(".py") or (relative == "." and name in _FIXED_PACKAGE_FILES):
                continue
            path = os.path.join(current, name)
            if not regular_file(path, poc_dir):
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                if _TRACE_ENDING in fh.read():
                    return []
    return [
        f"the page shows each value's source, but no file of the package writes "
        f"output/<input>{_TRACE_ENDING}: write it from SourceTracing's report as the "
        "templates do (SKILL.md, The PoC's browser page)"
    ]


def _page_digest(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def _test_page_problems(poc_dir: str) -> list[str]:
    """A test page file (``app.py``, ``ui/index.html``) that is not one the wizard wrote.

    The README tells the user to start ``app.py``, with the package's keys beside
    it, and the page and its server are the same files in every package. The page
    passes when its files are, together, the template as it is on this server or a
    page a release shipped (``TEST_PAGE_VERSIONS``): a package keeps the page it was
    generated with, so after an upgrade a package of an earlier session has an
    earlier page, which is still the wizard's own. Anything else was changed after
    generation, a change nobody reviewed, and so is a mix of two releases' files.
    Only lists kept with the server count: the scaffold manifest lives in the
    session folder, which the agent can write, so a hash recorded there could be
    made to match any file. A package without the page (one the agent built, or
    one from before the page) has nothing to compare.
    """
    if _TEMPLATES_DIR is None or not _TEST_PAGE_TEMPLATES:
        return []
    present: dict[str, str] = {}
    current: list[str] = []
    for relative in TEST_PAGE_FILES:
        template = _TEST_PAGE_TEMPLATES.get(relative)
        try:
            current.append(_page_digest((_TEMPLATES_DIR / template).read_bytes()))
        except (OSError, TypeError):
            return []  # nothing to compare with
        path = os.path.join(poc_dir, os.path.join(*relative.split("/")))
        if not regular_file(path, poc_dir):
            continue
        try:
            with open(path, "rb") as fh:
                present[relative] = _page_digest(fh.read())
        except OSError:
            continue
    if not present:
        return []
    pages = [tuple(current), *TEST_PAGE_VERSIONS]  # today's page first: named on a tie

    def matching(page: tuple[str, ...]) -> list[str]:
        return [name for name, digest in zip(TEST_PAGE_FILES, page) if present.get(name) == digest]

    closest = max(pages, key=lambda page: len(matching(page)))
    same = matching(closest)
    return [
        f"{relative} is not a test page the wizard wrote: the file was changed after "
        "the package was generated. Undo the change, or generate the package again"
        for relative in TEST_PAGE_FILES
        if relative in present and relative not in same
    ]


CONFIG_NAME = "config.yaml"
#: A config file larger than this is not one the scaffolder wrote; it is not parsed.
_MAX_CONFIG_BYTES = 256 * 1024
_TRANSCRIPTION_STAGE_CALL = re.compile(r"get_stage_config\([^()]*?[\"']transcription[\"']")
_TRANSCRIBING_NAME = re.compile(
    r"\b(" + "|".join(sorted(scaffold_guard.TRANSCRIBING_COMPONENTS)) + r")\b"
)


#: Stages that use gaik's structured extraction. It waits 30 seconds for a model
#: call unless the config says otherwise, and a long document takes more: every
#: try then times out and the run fails after about six minutes (UC05, R31).
_STRUCTURED_STAGES = ("extraction", "judge")
_DEFAULT_MODEL_TIMEOUT_SECONDS = 120


def model_timeout_seconds() -> int:
    raw = os.getenv("WIZARD_POC_MODEL_TIMEOUT_SECONDS", "").strip()
    try:
        value = int(raw)
    except ValueError:
        return _DEFAULT_MODEL_TIMEOUT_SECONDS
    return value if value > 0 else _DEFAULT_MODEL_TIMEOUT_SECONDS


def config_with_model_timeout(poc_dir: str) -> str | None:
    """The package's config.yaml with a model call limit on its structured stages.

    None when there is nothing to change: no readable config, or every such
    stage already names its own limit. A stage the config does not list is not
    added, because a listed stage no longer falls back to ``models:``.
    """
    path = os.path.join(poc_dir, CONFIG_NAME)
    if not regular_file(path, poc_dir) or os.path.getsize(path) > _MAX_CONFIG_BYTES:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            config = yaml.safe_load(fh)
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    stages = config.get("stages") if isinstance(config, dict) else None
    if not isinstance(stages, dict):
        return None
    changed = False
    for name in _STRUCTURED_STAGES:
        stage = stages.get(name)
        if isinstance(stage, dict) and "timeout" not in stage:
            stage["timeout"] = model_timeout_seconds()
            changed = True
    return yaml.safe_dump(config, sort_keys=False, allow_unicode=True) if changed else None


def _names_a_transcriber(source: str) -> bool:
    """Whether the code imports or uses a transcribing component.

    A docstring or comment that mentions one does not count: the scaffolder's own
    ``provider_config.py`` documents its Transcriber arguments in every package.
    Code that does not parse is searched as text.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return bool(_TRANSCRIBING_NAME.search(source))
    names = scaffold_guard.TRANSCRIBING_COMPONENTS
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in names:
            return True
        if isinstance(node, ast.Attribute) and node.attr in names:
            return True
        if isinstance(node, ast.alias) and node.name.rsplit(".", 1)[-1] in names:
            return True
    return False


def _package_transcribes(poc_dir: str) -> bool:
    """Whether the package's code reads the transcription stage or builds a transcriber."""
    for relative in regular_files(poc_dir):
        parts = Path(relative).parts
        if not relative.endswith(".py") or parts[0] in _NOT_CODE_DIRS:
            continue
        try:
            with open(os.path.join(poc_dir, relative), encoding="utf-8", errors="replace") as fh:
                source = fh.read()
        except OSError:
            continue
        if _TRANSCRIPTION_STAGE_CALL.search(source) or _names_a_transcriber(source):
            return True
    return False


def _transcription_problems(poc_dir: str) -> list[str]:
    """A transcription stage in config.yaml that would run on the chat model.

    The generated ``get_stage_config`` takes ``stages.transcription.model`` as
    the transcription model when ``transcription_model`` is not set. The
    scaffolder fills that ``model`` with the chat model when the blueprint
    names no transcription model, and the provider then refuses the first
    audio file. Only whether a transcription model is named is checked, not
    which one.
    """
    path = os.path.join(poc_dir, CONFIG_NAME)
    if not regular_file(path, poc_dir) or os.path.getsize(path) > _MAX_CONFIG_BYTES:
        return []
    try:
        import yaml

        with open(path, encoding="utf-8") as fh:
            config = yaml.safe_load(fh)
    except Exception:  # noqa: BLE001 - an unreadable config is the run's own error to report
        return []
    if not isinstance(config, dict):
        return []
    stages = config.get("stages") if isinstance(config.get("stages"), dict) else {}
    stage = stages.get("transcription")
    if not isinstance(stage, dict) or not _package_transcribes(poc_dir):
        return []

    def text(value: Any) -> str:
        return value.strip() if isinstance(value, str) else ""

    if text(stage.get("transcription_model")):
        return []
    models = config.get("models") if isinstance(config.get("models"), dict) else {}
    extraction = stages.get("extraction") if isinstance(stages.get("extraction"), dict) else {}
    chat = text(extraction.get("model")) or text(models.get("extraction"))
    stage_model = text(stage.get("model"))
    if stage_model and stage_model != chat:
        return []  # a model of its own, named for this stage
    if not stage_model and text(models.get("transcription")):
        return []  # the package's own transcription default applies
    return [
        f"{CONFIG_NAME} has no transcription model for the transcription stage, so audio "
        "would be sent to the chat model, which cannot transcribe. Set "
        "models.transcription_model in the blueprint and regenerate, or set "
        "stages.transcription.transcription_model in config.yaml"
    ]


def _imports(
    tree: ast.AST,
    caught_by: tuple[str, ...] = ("ImportError", "ModuleNotFoundError", "Exception", "bare"),
) -> list[tuple[str, int]]:
    """Every (module, line) the entrypoint imports, leaving out imports guarded by
    a ``try`` that catches ImportError: those are optional by the author's intent.

    ``caught_by``: the handlers that count as a guard ("bare" is ``except:``)."""
    found: list[tuple[str, int]] = []

    def guarded(node: ast.Try) -> bool:
        for handler in node.handlers:
            names = ast.dump(handler.type) if handler.type is not None else "bare"
            if any(n in names for n in caught_by):
                return True
        return False

    def visit(node: ast.AST) -> None:
        if isinstance(node, ast.Try) and guarded(node):
            for child in node.handlers + node.orelse + node.finalbody:
                visit(child)
            return
        if isinstance(node, ast.Import):
            found.extend((alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.append((node.module, node.lineno))
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return found


_TODO_MARKER = re.compile(r"\b(TODO|FIXME)\b")


def _todo_markers(source: str) -> list[int]:
    """Line numbers of the TODO/FIXME markers in ``source`` (comments and strings)."""
    return [n for n, line in enumerate(source.splitlines(), start=1) if _TODO_MARKER.search(line)]


def _entrypoint_problems(source: str, poc_dir: str) -> list[str]:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"{_PACKAGE_ENTRYPOINT} does not parse (line {exc.lineno}: {exc.msg})"]

    imports = _imports(tree)
    # The scaffolder's _generic fallback is a TODO stub, and a skeleton whose
    # component calls are comments names gaik in those comments. Only an import
    # statement counts as wiring a component.
    if not any(module.split(".")[0] == "gaik" for module, _ in imports):
        return [f"{_PACKAGE_ENTRYPOINT} does not wire any gaik component"]

    # The agent writes the entrypoint in steps and leaves TODO markers where it
    # has not been yet. A package that already imports gaik was offered as
    # ready while nine such markers were still in it (#252): the markers say
    # the author is not done, so the package is not.
    markers = _todo_markers(source)
    if markers:
        first = markers[0]
        return [
            f"{_PACKAGE_ENTRYPOINT} still has {len(markers)} TODO marker(s), "
            f"first at line {first}: the package is not finished"
        ]

    # Without gaik in this environment we cannot tell what the runner has.
    if not _gaik_available():
        return []
    problems: list[str] = []
    seen: set[str] = set()
    for module, line in imports:
        top = module.split(".")[0]
        if top in seen or top in sys.stdlib_module_names or _is_local_module(poc_dir, top):
            continue
        seen.add(top)
        if not _resolvable(module):
            problems.append(
                f"{_PACKAGE_ENTRYPOINT} line {line} imports {module}, "
                "which the sandbox image does not have"
            )
    problems.extend(_run_time_dependency_problems(tree))
    return problems


def _gaik_available() -> bool:
    return importlib.util.find_spec("gaik") is not None


#: gaik parts that import a heavy package only when they first run, so the
#: import of the part itself succeeds: (module prefix, class names, the package
#: they need at run time, the gaik extra that installs it). The sandbox image
#: leaves docling out on purpose (it brings PyTorch and models), and a package
#: built on RAGWorkflow passed every check and then failed on its first
#: document (UC03, 5 Nov 2026). Since gaik 0.8.10 RAGWorkflow(parser="text")
#: reads the documents' own text layer and needs no docling, so that use is
#: left alone (see _rag_workflow_reads_text_only).
_RUN_TIME_DEPENDENCIES = (
    (
        "gaik.software_modules.RAG_workflow",
        ("RAGWorkflow",),
        "docling",
        "rag-parser-vision",
    ),
    (
        "gaik.software_components.RAG.rag_parser_vision",
        ("VisionRagParser",),
        "docling",
        "rag-parser-vision",
    ),
    (
        "gaik.software_components.RAG.rag_parser_docling",
        ("DoclingRagParser",),
        "docling",
        "rag-parser-docling",
    ),
    # These two fail on import, with gaik's own message. find_spec finds the
    # module without running it, so the import check above lets them through.
    (
        "gaik.software_components.web_research",
        ("WebResearcher",),
        "trafilatura",
        "web-research",
    ),
    (
        "gaik.software_components.web_scraper",
        ("WebScraper",),
        "trafilatura",
        "web-scraper",
    ),
)

#: The gaik extras in _RUN_TIME_DEPENDENCIES whose part fails on import, so a
#: ``try`` around the import does catch it. gaik raises a plain ImportError there,
#: which ``except ModuleNotFoundError`` lets through.
_FAILS_ON_IMPORT = frozenset({"web-research", "web-scraper"})


def _rag_workflow_reads_text_only(tree: ast.AST) -> bool:
    """Every ``RAGWorkflow(...)`` call in the entrypoint passes ``parser="text"``.

    Only a literal counts: a value read from config can be "vision" at run time,
    and the default is "vision". With no call in sight (the class is aliased or
    built elsewhere) the answer is no, so the package is still held back.
    """
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id == "RAGWorkflow")
            or (isinstance(node.func, ast.Attribute) and node.func.attr == "RAGWorkflow")
        )
    ]
    return bool(calls) and all(
        any(
            keyword.arg == "parser"
            and isinstance(keyword.value, ast.Constant)
            and keyword.value.value == "text"
            for keyword in call.keywords
        )
        for call in calls
    )


def _run_time_dependency_problems(tree: ast.AST) -> list[str]:
    """A gaik part the entrypoint uses whose run-time package the image lacks.

    Matched on the module imported (``from gaik.software_modules.RAG_workflow
    import ...``) or on the class name imported from a gaik package
    (``from gaik.software_modules import RAGWorkflow``).
    """
    problems: list[str] = []
    reported: set[str] = set()
    unguarded = set(_imports(tree, caught_by=("ImportError", "Exception", "bare")))
    text_only_rag = _rag_workflow_reads_text_only(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            pairs = [(node.module, alias.name) for alias in node.names]
        elif isinstance(node, ast.Import):
            pairs = [(alias.name, "") for alias in node.names]
        else:
            continue
        for module, name in pairs:
            if not module.split(".")[0] == "gaik":
                continue
            for prefix, classes, needed, extra in _RUN_TIME_DEPENDENCIES:
                part = name if name in classes else prefix.rsplit(".", 1)[-1]
                uses = module == prefix or module.startswith(prefix + ".") or name in classes
                if extra in _FAILS_ON_IMPORT:
                    # Also ``from gaik.software_components import web_research``.
                    uses = uses or f"{module}.{name}" == prefix
                if not uses or part in reported or _resolvable(needed):
                    continue
                if extra in _FAILS_ON_IMPORT:
                    part = classes[0]
                    if part in reported or (module, node.lineno) not in unguarded:
                        continue
                if part in ("RAGWorkflow", "RAG_workflow"):
                    if text_only_rag:
                        continue
                    way_out = (
                        'pass parser="text" to RAGWorkflow (it then reads the '
                        "documents' text layer), or build the pipeline from components "
                        "the image has (for example PyMuPDFParser with the RAG components)"
                    )
                elif extra in _FAILS_ON_IMPORT:
                    way_out = (
                        "reach the web through an external service with a fallback "
                        "(technical_spec.external_services), which the run then uses"
                    )
                else:
                    way_out = (
                        "build the pipeline from components the image "
                        "has (for example PyMuPDFParser with the RAG components)"
                    )
                reported.add(part)
                problems.append(
                    f"{_PACKAGE_ENTRYPOINT} line {node.lineno} uses {part}, which needs "
                    f"{needed} (gaik extra {extra}) when it runs, and the sandbox image "
                    f"does not have it: {way_out}"
                )
    return problems


#: Package folders that hold inputs and results, never the package's own code.
_NOT_CODE_DIRS = {"sample_input", "output", "__pycache__", ".venv", "venv"}


def _is_local_module(poc_dir: str, name: str) -> bool:
    """A module the package ships itself: at its root, or one folder down.

    One folder down covers the wizard's own layout: ``schemas/output_schema.py``
    is imported after ``sys.path.insert(0, .../schemas)``, and a package that did
    so was refused as importing a module the sandbox lacks (UC03, 6 Oct 2026).
    """

    def _here(folder: str) -> bool:
        return os.path.isfile(os.path.join(folder, name + ".py")) or os.path.isdir(
            os.path.join(folder, name)
        )

    if _here(poc_dir):
        return True
    try:
        entries = os.scandir(poc_dir)
    except OSError:
        return False
    with entries:
        return any(
            entry.is_dir() and entry.name not in _NOT_CODE_DIRS and _here(entry.path)
            for entry in entries
        )


def _resolvable(module: str) -> bool:
    """The api image installs the same gaik extras as the runner (a test keeps the
    two lists equal), so a module the api cannot find is one the runner lacks."""
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError, AttributeError):
        return False


REQUIREMENTS_JSON = os.path.join("schemas", "output_schema_requirements.json")


def _null_non_string_defaults(node: Any) -> None:
    if isinstance(node, dict):
        if (
            "field_name" in node
            and node.get("default") is not None
            and not isinstance(node["default"], str)
        ):
            node["default"] = None
        for value in node.values():
            _null_non_string_defaults(value)
    elif isinstance(node, list):
        for value in node:
            _null_non_string_defaults(value)


def _schema_problems(poc_dir: str) -> list[str]:
    path = os.path.join(poc_dir, REQUIREMENTS_JSON)
    if not regular_file(path, poc_dir):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError:
        # The error text would name the file's place on the server.
        return [f"{REQUIREMENTS_JSON} could not be read"]
    except ValueError as exc:
        return [f"{REQUIREMENTS_JSON} is not valid JSON ({exc})"]
    try:
        from gaik.software_components.extractor import ExtractionRequirements
    except ImportError:
        return []
    # run_poc.py resets a non-string field default to null before loading, so a
    # default of that kind is not a reason to hold the package back.
    _null_non_string_defaults(data)
    # Composite files (parent_with_nested_list) have another body; only the
    # plain extraction layout is checked here.
    if isinstance(data, dict) and data.get("requirements_type", "extraction") != "extraction":
        return []
    body = data.get("requirements") if isinstance(data, dict) else None
    try:
        if not isinstance(body, dict):
            return [f'{REQUIREMENTS_JSON} has no "requirements" section']
        ExtractionRequirements(**body)
    except Exception as exc:  # pydantic.ValidationError, whatever the version
        first = str(exc).strip().splitlines()
        detail = " ".join(first[1:3]).strip() or (first[0] if first else "invalid")
        return [f"{REQUIREMENTS_JSON} cannot be loaded by gaik ({detail[:160]})"]
    return []


#: The files whose content decides whether a preflight is still current. The
#: agent rewrites ``run_poc.py`` after a package first reads as ready, so a check
#: is tied to what it looked at, not to the package merely existing.
_VERSION_FILES = (
    "run_poc.py",
    "config.yaml",
    "provider_config.py",
    "requirements.txt",
    os.path.join("schemas", "output_schema.py"),
    os.path.join("schemas", "output_schema_requirements.json"),
)


#: Folders of a package that hold a run's inputs and outputs, not the package.
_RUN_FOLDERS = frozenset({"sample_input", "output"})
#: Documentation for people, which no run reads: the one kind of package file
#: whose change leaves the tested package as it was. Only README files: the
#: prompts under ``prompts/`` are Markdown too, and a run reads them.
_README_NAME = "readme.md"
#: The temporary file a save in the editor writes beside its file, for a moment.
_EDIT_TEMP_PREFIX = ".edit-"
_EDIT_TEMP_SUFFIX = ".tmp"
#: The package's own test page: ``app.py`` at the root serves the page in
#: ``ui/`` (its HTML, the solution's description, fonts and the mark). The page
#: runs on the machine of whoever takes the package; no sandbox run reads
#: ``ui/``, so it is outside the version. ``app.py`` is Python of the package
#: and stays in it. Both are the scaffolder's templates, meant to stay as
#: written (the test page's package check compares them with the templates), so
#: the editor does not change them.
_TEST_PAGE_ENTRY = "app.py"
_TEST_PAGE_DIR = "ui"


def _in_version(parts: list[str]) -> bool:
    """Whether the package file at ``parts`` (POSIX parts, relative to poc/) counts for its version.

    Every file of the package does, whatever its kind: run_poc.py may read a
    data file (a root ``labels.json``), a setting or a template as much as a
    module, so a change to any of them may change what runs. Left out is what
    no run reads or is not part of the package: README files outside
    ``prompts/``, the test page's ``ui/`` folder, the AI marker the download
    writes, the wizard's own records, environment files with keys, the editor's
    temporary files, compiled Python, the run's own folders, hidden folders and
    ``__pycache__``.
    """
    folders, name = parts[:-1], parts[-1]
    if folders and folders[0] in _RUN_FOLDERS:
        return False
    if folders and folders[0] == _TEST_PAGE_DIR:
        return False
    if any(folder.startswith(".") or folder == "__pycache__" for folder in folders):
        return False
    if name in _HIDDEN_NAMES or name == AI_MARKER_NAME or is_secret_name(name):
        return False
    if name.endswith((".pyc", ".pyo")):
        return False
    if name.startswith(_EDIT_TEMP_PREFIX) and name.endswith(_EDIT_TEMP_SUFFIX):
        return False
    return not (name.lower() == _README_NAME and not (folders and folders[0] == _PROMPTS))


def _version_files(poc_dir: str) -> list[str]:
    """``_VERSION_FILES`` and every other file of the package that counts (``_in_version``).

    It covered Python files and ``schemas/`` only: an edit to a data file
    run_poc.py reads, in the PoC tab's editor or by the agent, left a test
    run and Gate 3's approval standing on a package that had changed.
    """
    names = set(_VERSION_FILES)
    for folder, dirs, files in os.walk(poc_dir):
        rel = os.path.relpath(folder, poc_dir)
        dirs[:] = sorted(
            d
            for d in dirs
            if not os.path.islink(os.path.join(folder, d))
            and not d.startswith(".")
            and d != "__pycache__"
            and not (rel == "." and d in _RUN_FOLDERS)
        )
        for name in files:
            path = os.path.join(folder, name)
            relpath = os.path.normpath(os.path.join(rel, name))
            if _in_version(relpath.split(os.sep)) and regular_file(path, poc_dir):
                names.add(relpath)
    return sorted(names)


def package_version(poc_dir: str) -> str:
    """A short digest of the files that decide what a run does; changes when any of them does."""
    digest = hashlib.sha256()
    for name in _version_files(poc_dir):
        path = os.path.join(poc_dir, name)
        digest.update(name.encode())
        if regular_file(path, poc_dir):
            with open(path, "rb") as fh:
                digest.update(fh.read())
    return digest.hexdigest()[:16]


def package_is_ready(poc_dir: str) -> bool:
    return not package_problems(poc_dir)


# ---------------------------------------------------------------------------
# Sample input for a sandbox run (#95)
# ---------------------------------------------------------------------------

#: Where an uploaded input lands. It is inside the package on purpose: the zip
#: endpoint already serves the whole poc/ folder and the Job's init container
#: unpacks it, so an upload reaches the run with no change to the manifest. It
#: also survives regeneration — `_PRESERVED_DIRS` keeps it.
SAMPLE_INPUT_DIR = "sample_input"

#: One file, not a corpus. The run has ten minutes and a 1 GiB scratch volume.
MAX_INPUT_BYTES = 50 * 1024 * 1024


class InputTooLargeError(ValueError):
    """An upload over the limit: refused before the rest of it is read (#297)."""


async def read_upload(file: Any, limit: int | None = None) -> bytes:
    """The upload's bytes, read a piece at a time and stopped at the limit.

    ``await file.read()`` held the whole upload in memory before any size
    check, so a body the relay did not measure (chunked, no content-length)
    cost its full size (#297). This stops at the first byte over the limit.
    """
    limit = MAX_INPUT_BYTES if limit is None else limit
    data = bytearray()
    while chunk := await file.read(1024 * 1024):
        data += chunk
        if len(data) > limit:
            raise InputTooLargeError(f"the file is larger than {limit // (1024 * 1024)} MB")
    return bytes(data)


class InputRejectedError(ValueError):
    """The upload is not something we will write into a package.

    ``reason`` is the stable code the api sends as ``detail.reason`` beside
    ``input_rejected``; the web branches on it, never on the message text (which
    is English, for the log and the case view).
    """

    reason: str = "rejected"

    def __init__(self, message: str = "", *, reason: str | None = None) -> None:
        super().__init__(message)
        if reason is not None:
            self.reason = reason


def safe_input_name(filename: str) -> str:
    """The name we will store, or refuse.

    Uploads go into ``sample_input/`` and nowhere else. The package root holds
    ``run_poc.py`` — the file the sandbox Job executes — so a name that can
    climb out of the input directory is the difference between handing the run
    some data and handing it a different program.
    """
    raw = (filename or "").strip()
    if not raw:
        raise InputRejectedError("the file has no name", reason="name")

    # A browser legitimately sends a path when the user picks a file from a
    # folder, so a directory prefix is stripped rather than refused. A ".."
    # segment is not that — it is an attempt to leave the input directory, and
    # quietly turning it into a plain name would hide what was asked for.
    parts = raw.replace("\\", "/").split("/")
    if any(part == ".." for part in parts):
        raise InputRejectedError(f"'{filename}' tries to leave the input directory", reason="name")
    if raw.startswith("/") or raw.startswith("\\") or (len(raw) > 1 and raw[1] == ":"):
        raise InputRejectedError(f"'{filename}' is an absolute path", reason="name")

    # The list of the user's files has one name a line (UPLOADED_NAMES_FILE): a name
    # is stored as it is read back there, with no space around it and no line break.
    name = parts[-1].strip()
    if name in {"", ".", ".."} or name.startswith("."):
        raise InputRejectedError(f"'{filename}' is not a usable file name", reason="name")
    if any(unicodedata.category(char) in {"Cc", "Zl", "Zp"} for char in name):
        raise InputRejectedError(
            "the file name has a control character or a line break", reason="name"
        )
    if os.sep in name or (os.altsep and os.altsep in name):
        raise InputRejectedError(f"'{filename}' is not a usable file name", reason="name")
    if len(name) > 200:
        raise InputRejectedError("the file name is too long", reason="name")
    return name


#: Beside the inputs: the names of the files the user added themselves, one a
#: line. The package's input helper (input_bundle.py) reads it and takes such a
#: file before the wizard's example of the same type; without it a run read
#: whichever name sorted first, and an uploaded file was often never read. It
#: lives in sample_input/, so it travels to the sandbox with the inputs and is
#: no part of the package's version.
UPLOADED_NAMES_FILE = ".uploaded"


def sample_input_dir(poc_dir: str) -> str:
    return os.path.join(poc_dir, SAMPLE_INPUT_DIR)


def uploaded_sample_inputs(poc_dir: str) -> list[str]:
    """The inputs the user added themselves and that are still there, oldest first."""
    folder = sample_input_dir(poc_dir)
    try:
        with open(os.path.join(folder, UPLOADED_NAMES_FILE), encoding="utf-8") as fh:
            names = [line.strip() for line in fh if line.strip()]
    except OSError:
        return []
    return [n for n in dict.fromkeys(names) if os.path.isfile(os.path.join(folder, n))]


def _record_uploaded(poc_dir: str, names: list[str]) -> None:
    path = os.path.join(sample_input_dir(poc_dir), UPLOADED_NAMES_FILE)
    # Never through a link: the list is written where the inputs are, or not at all.
    if os.path.islink(path) or not names:
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)
    if not names:
        return
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(names) + "\n")


def save_sample_input(poc_dir: str, filename: str, data: bytes) -> str:
    """Write one input file into the package, and return its stored name."""
    if len(data) > MAX_INPUT_BYTES:
        raise InputRejectedError(
            f"the file is larger than {MAX_INPUT_BYTES // (1024 * 1024)} MB", reason="too_large"
        )
    if not data:
        raise InputRejectedError("the file is empty", reason="empty")

    name = safe_input_name(filename)
    target_dir = sample_input_dir(poc_dir)
    os.makedirs(target_dir, exist_ok=True)

    target = os.path.realpath(os.path.join(target_dir, name))
    root = os.path.realpath(target_dir)
    # Belt and braces: even with the name checked, the resolved path must still
    # be inside the input directory — a symlinked sample_input would otherwise
    # let a write land elsewhere.
    if target != root and not target.startswith(root + os.sep):
        raise InputRejectedError(
            f"'{filename}' resolves outside the input directory", reason="storage"
        )

    with open(target, "wb") as fh:
        fh.write(data)
    _record_uploaded(poc_dir, [*(n for n in uploaded_sample_inputs(poc_dir) if n != name), name])
    return name


def list_sample_inputs(poc_dir: str) -> list[dict[str, object]]:
    """The files in ``sample_input/``, each with whether the user added it.

    The wizard writes example inputs there too. The PoC tab starts its test run
    by itself only on the user's own files: in a UC04 run it started on the
    wizard's examples before the user had added anything, and the report cited
    those examples beside the user's documents.
    """
    target_dir = sample_input_dir(poc_dir)
    try:
        names = sorted(os.listdir(target_dir))
    except (FileNotFoundError, NotADirectoryError):
        return []
    uploaded = set(uploaded_sample_inputs(poc_dir))
    entries = []
    for name in names:
        path = os.path.join(target_dir, name)
        if name == UPLOADED_NAMES_FILE or not os.path.isfile(path):
            continue
        # The agent can remove one of its examples at any moment: gone is not counted.
        try:
            size = os.path.getsize(path)
        except FileNotFoundError:
            continue
        entries.append({"name": name, "bytes": size, "uploaded": name in uploaded})
    return entries


def delete_sample_input(poc_dir: str, filename: str) -> bool:
    name = safe_input_name(filename)
    path = os.path.join(sample_input_dir(poc_dir), name)
    if not regular_file(path, poc_dir):
        return False
    os.remove(path)
    _record_uploaded(poc_dir, [n for n in uploaded_sample_inputs(poc_dir) if n != name])
    return True


_SYNTHESIZABLE_EXTENSIONS = (".pdf", ".txt", ".md", ".csv", ".json")
_FALLBACK_SLOT_GROUPS: tuple[tuple[str, str, frozenset[str]], ...] = (
    ("audio", "Audio recording", frozenset({"wav", "mp3", "m4a"})),
    (
        "document",
        "Document",
        frozenset({"pdf", "docx", "txt", "md", "png", "jpeg", "gif", "webp", "tiff"}),
    ),
    ("table", "Table file", frozenset({"csv", "xlsx"})),
    ("data", "Data file", frozenset({"json"})),
)


#: Bounds on what the tab takes from ``ui/solution.json``: the agent can edit the
#: package, and the slots are drawn as rows of the PoC tab.
_MAX_DESCRIPTOR_BYTES = 256 * 1024
_MAX_INPUT_SLOTS = 10
_MAX_SLOT_LABEL = 80
_MAX_SLOT_EXTENSIONS = 20
_SLOT_KIND_RE = re.compile(r"[a-z0-9_-]{1,40}")

# These shipped entrypoints always open this input. The promoted hybrid
# transcribes the audio and reads its accompanying PDF only if present.
_REQUIRED_TEMPLATE_INPUT = {
    "audio_to_structured": "audio",
    "document_to_structured": "document",
    "rag": "document",
    "hybrid_dataextractor_pymupdfparser_transcriber_831947a5": "audio",
}


def read_solution_descriptor(poc_dir: str) -> dict[str, Any]:
    path = os.path.join(poc_dir, "ui", "solution.json")
    if not regular_file(path, poc_dir):
        return {}
    try:
        with open(path, "rb") as fh:
            raw = fh.read(_MAX_DESCRIPTOR_BYTES + 1)
        if len(raw) > _MAX_DESCRIPTOR_BYTES:
            return {}
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _can_synthesize_slot(kind: str, extensions: list[str]) -> bool:
    if kind.lower() in {"audio", "video", "image"}:
        return False
    lowered = [ext.lower() for ext in extensions]
    return any(ext in _SYNTHESIZABLE_EXTENSIONS for ext in lowered)


def expected_poc_inputs(poc_dir: str, draft: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The input slots this package expects in ``sample_input/``.

    Reads ``poc/ui/solution.json`` when present, so that each input kind the
    package reads (such as audio and PDF) is listed apart. Falls back to grouping
    the draft blueprint's input contract when ``solution.json`` is absent.

    An explicit required flag takes precedence. Older descriptors omit it.
    Only the known entrypoints imply a required kind in that case.
    """
    from wizard_api.services import input_content

    allowed = input_content.allowed_kinds(draft)
    allowed_exts = {ext for key in allowed for ext in input_content.KINDS[key].extensions}
    descriptor = read_solution_descriptor(poc_dir)
    raw_inputs = descriptor.get("inputs")
    pattern = descriptor.get("pattern")
    required_kind = _REQUIRED_TEMPLATE_INPUT.get(pattern) if isinstance(pattern, str) else None
    slots: list[dict[str, Any]] = []
    if isinstance(raw_inputs, list) and raw_inputs:
        for item in raw_inputs:
            if len(slots) >= _MAX_INPUT_SLOTS:
                break
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind") or "file").strip().lower()
            if not _SLOT_KIND_RE.fullmatch(kind):
                kind = "file"
            label = " ".join(str(item.get("label") or kind).split())[:_MAX_SLOT_LABEL] or kind
            raw_exts = item.get("extensions", [])
            if not isinstance(raw_exts, list):
                continue
            extensions = list(
                dict.fromkeys(
                    ext.strip().lower()
                    for ext in raw_exts
                    if isinstance(ext, str) and ext.strip().lower() in allowed_exts
                )
            )[:_MAX_SLOT_EXTENSIONS]
            # Only what the upload accepts: a slot whose files upload_poc_input
            # refuses would invite a file (or offer an example) that is refused.
            if raw_exts and not extensions:
                continue
            slots.append(
                {
                    "kind": kind,
                    "label": label,
                    "extensions": extensions,
                    "multiple": item.get("multiple") is not False,
                    "required": item.get("required", kind == required_kind) is True,
                    "can_synthesize": _can_synthesize_slot(kind, extensions),
                }
            )
        return slots

    contract = input_content.contract_kinds(draft)
    if contract == input_content.ALL_KINDS:
        return []
    for kind, label, group_kinds in _FALLBACK_SLOT_GROUPS:
        matched = [k for k in input_content.KINDS if k in contract and k in group_kinds]
        if not matched:
            continue
        extensions = [ext for k in matched for ext in input_content.KINDS[k].extensions]
        slots.append(
            {
                "kind": kind,
                "label": label,
                "extensions": extensions,
                "multiple": True,
                # The contract lists what may be uploaded, not what must be.
                "required": False,
                "can_synthesize": _can_synthesize_slot(kind, extensions),
            }
        )
    return slots


def _pdf_escape(text: str) -> str:
    # The font is WinAnsi-encoded (cp1252): ä, ö, € and the like are kept, the
    # rest becomes "?".
    one_byte = text.encode("cp1252", "replace").decode("cp1252")
    return one_byte.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _minimal_pdf_bytes(title: str, lines: list[str]) -> bytes:
    """Build a valid, active-content-free PDF 1.4 document with plain Helvetica text."""
    stream_lines = ["BT", "/F1 14 Tf", "50 770 Td", f"({_pdf_escape(title)}) Tj", "/F1 10 Tf"]
    for idx, line in enumerate(lines[:35]):
        dy = -24 if idx == 0 else -16
        stream_lines.append(f"0 {dy} Td ({_pdf_escape(line)}) Tj")
    stream_lines.append("ET")
    stream = ("\n".join(stream_lines) + "\n").encode("cp1252")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        # Without an encoding the font draws nothing for ä and ö (StandardEncoding).
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"endstream\nendobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def create_synthetic_sample(
    poc_dir: str,
    draft: dict[str, Any] | None = None,
    *,
    kind: str | None = None,
    slot_index: int | None = None,
) -> dict[str, Any]:
    """Write a small synthetic sample file into ``poc/sample_input/`` for testing.

    Intended for document, text, table or JSON slots when the user does not have
    a real file at hand yet. Audio/video slots cannot be synthesized meaningfully
    and are refused clearly. The created file is NOT recorded in ``.uploaded``,
    so it stays visibly marked as a synthetic example and never triggers an
    unwanted auto-run on its own.
    """
    from wizard_api.services import input_content

    slots = expected_poc_inputs(poc_dir, draft)
    descriptor = read_solution_descriptor(poc_dir)
    if not slots and isinstance(descriptor.get("inputs"), list) and descriptor["inputs"]:
        raise InputRejectedError(
            "no package input accepts a sample in the uploadable formats",
            reason="sample_not_supported",
        )
    wanted_kind = kind.strip().lower() if isinstance(kind, str) and kind.strip() else None
    target_slot: dict[str, Any] | None = None
    if slot_index is not None:
        if 0 <= slot_index < len(slots):
            candidate = slots[slot_index]
            if wanted_kind is None or candidate["kind"] == wanted_kind:
                target_slot = candidate
    elif wanted_kind:
        target_slot = next((slot for slot in slots if slot["kind"] == wanted_kind), None)
    else:
        for slot in slots:
            if slot.get("can_synthesize"):
                target_slot = slot
                break
        if target_slot is None and not slots:
            target_slot = {
                "kind": "document",
                "label": "Document",
                "extensions": [".pdf"],
                "can_synthesize": True,
            }

    if target_slot is None or not target_slot.get("can_synthesize"):
        raise InputRejectedError(
            "this package has no matching input for which an example can be made",
            reason="sample_not_supported",
        )

    draft_use_case = (
        draft.get("use_case")
        if isinstance(draft, dict) and isinstance(draft.get("use_case"), dict)
        else {}
    )
    solution_name = (
        str(descriptor.get("name") or draft_use_case.get("name") or "").strip() or "GAIK PoC"
    )
    purpose = str(descriptor.get("purpose") or draft_use_case.get("description") or "").strip()
    output_fields = descriptor.get("output_fields") or []
    field_labels = [
        str(f.get("label") or f.get("key") or "").strip()
        for f in output_fields
        if isinstance(f, dict) and (f.get("label") or f.get("key"))
    ]

    exts = [str(e).lower() for e in target_slot.get("extensions") or []]
    chosen_ext = next((e for e in _SYNTHESIZABLE_EXTENSIONS if e in exts), ".txt")

    if chosen_ext == ".pdf":
        filename = "example_document.pdf"
        lines = [
            f"Use case: {solution_name}",
            "Status: Synthetic example document generated for PoC testing.",
            "Date: 2026-01-15 | Reference: EX-2026-001 | Contact: Example User",
        ]
        if purpose:
            lines.append(f"Summary: {purpose[:110]}")
        for idx, label in enumerate(field_labels[:10], start=1):
            lines.append(f"{label}: Sample value {idx} for PoC validation")
        if not field_labels:
            lines.extend(
                [
                    "Subject: Quarterly operations summary",
                    "Amount: 1,250.00 EUR",
                    "Notes: Replace this synthetic file with your own anonymised document.",
                ]
            )
        data = _minimal_pdf_bytes(f"Synthetic Sample - {solution_name}", lines)
    elif chosen_ext == ".csv":
        filename = "example_table.csv"
        headers = [f.replace(",", " ") for f in field_labels[:6]] or [
            "id",
            "title",
            "category",
            "amount",
            "date",
        ]
        rows = [
            ",".join(headers),
            ",".join(f"sample_{i + 1}_a" for i in range(len(headers))),
            ",".join(f"sample_{i + 1}_b" for i in range(len(headers))),
        ]
        data = ("\n".join(rows) + "\n").encode("utf-8")
    elif chosen_ext == ".json":
        filename = "example_data.json"
        sample_obj: dict[str, Any] = {
            "source": "synthetic_example",
            "use_case": solution_name,
            "items": [
                {
                    "id": "EX-001",
                    "summary": purpose or "Sample input item for PoC verification",
                }
            ],
        }
        data = (json.dumps(sample_obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    else:
        filename = "example_text.md" if chosen_ext == ".md" else "example_text.txt"
        body_lines = [
            f"# Synthetic Sample — {solution_name}"
            if chosen_ext == ".md"
            else f"SYNTHETIC SAMPLE - {solution_name}",
            "",
            "Date: 2026-01-15",
            "Reference: EX-2026-001",
        ]
        if purpose:
            body_lines.append(f"Context: {purpose}")
        for idx, label in enumerate(field_labels[:10], start=1):
            body_lines.append(f"{label}: Sample value {idx}")
        data = ("\n".join(body_lines) + "\n").encode("utf-8")

    allowed = input_content.allowed_kinds(draft)
    input_content.check(filename, data, allowed)

    name = safe_input_name(filename)
    poc_root = os.path.realpath(poc_dir)
    target_dir = sample_input_dir(poc_dir)
    if os.path.islink(target_dir):
        raise InputRejectedError("the sample_input folder cannot be a symbolic link")
    os.makedirs(target_dir, exist_ok=True)
    real_input_dir = os.path.realpath(target_dir)
    if not real_input_dir.startswith(poc_root + os.sep):
        raise InputRejectedError("sample_input resolves outside the PoC package")
    # The example never takes the place of a file already there: one the user
    # added (also one whose name .uploaded does not list yet, as
    # save_sample_input writes the file before the list) or one the agent wrote.
    # Each name is created exclusively ("xb"), so an upload landing in between
    # is not written over either; the next free name is taken instead.
    base = name
    stem, suffix = os.path.splitext(base)
    for counter in range(1, 100):
        name = base if counter == 1 else f"{stem}_{counter}{suffix}"
        target_path = os.path.join(target_dir, name)
        if os.path.islink(target_path):
            raise InputRejectedError(f"'{name}' cannot be a symbolic link")
        target = os.path.realpath(target_path)
        if not target.startswith(real_input_dir + os.sep) or not target.startswith(
            poc_root + os.sep
        ):
            raise InputRejectedError(f"'{name}' resolves outside the input directory")
        try:
            with open(target, "xb") as fh:
                fh.write(data)
        except FileExistsError:
            continue
        break
    else:
        raise InputRejectedError("no free name for the sample file", reason="storage")
    return {
        "name": name,
        "bytes": len(data),
        "path": f"sample_input/{name}",
        "uploaded": False,
        "kind": target_slot["kind"],
    }


# ---------------------------------------------------------------------------
# The deployable package (#143)
# ---------------------------------------------------------------------------

#: What belongs to developing the PoC but not to handing it over. The sample
#: input is the developer's test document, `output/` is the previous run's
#: result, and __pycache__ was found in a package during review — none of it is
#: part of what someone else installs.
_NOT_DEPLOYABLE_DIRS = (SAMPLE_INPUT_DIR, "output")
_NOT_DEPLOYABLE_NAMES = (MANIFEST_NAME, ".env")
_NOT_DEPLOYABLE_SUFFIXES = (".pyc", ".pyo")


def is_deployable_path(relative_path: str) -> bool:
    """Whether one file inside poc/ belongs in the deployable package."""
    parts = relative_path.replace("\\", "/").split("/")
    if any(part == "__pycache__" for part in parts):
        return False
    if parts[0] in _NOT_DEPLOYABLE_DIRS:
        return False
    name = parts[-1]
    # ``.env`` in any spelling: ``.env.local``, ``.env.production``, ``.envrc``,
    # ``.ENV``. Only ``.env.example`` is part of a package.
    if name in _NOT_DEPLOYABLE_NAMES or is_secret_name(relative_path):
        return False
    return not name.endswith(_NOT_DEPLOYABLE_SUFFIXES)


def deployable_files(poc_dir: str) -> list[str]:
    """The package as someone else receives it, relative to poc/."""
    return [rel for rel in regular_files(poc_dir) if is_deployable_path(rel)]


# ---------------------------------------------------------------------------
# One package file, read and saved in the PoC tab's editor
# ---------------------------------------------------------------------------

#: The files a person may change by hand: source, settings and documentation as text.
EDITABLE_SUFFIXES = (
    ".py",
    ".md",
    ".txt",
    ".yaml",
    ".yml",
    ".json",
    ".toml",
    ".cfg",
    ".ini",
    ".html",
    ".css",
    ".js",
)
#: The list of the variables the package needs, without their values. The one
#: ``.env*`` name the editor opens: it is where a key's *name* is added.
ENV_EXAMPLE_NAME = ".env.example"
#: The AI marker (``ai_marking.MARKER_FILE``, which imports the agent: a test
#: holds the two names together). The download writes it; nobody edits it.
AI_MARKER_NAME = "AI-GENERATED.json"
#: The largest file the editor reads or saves.
MAX_PACKAGE_FILE_BYTES = 256 * 1024
#: The longest path the editor is given.
MAX_PACKAGE_PATH_CHARS = 512
#: Folders whose files are shown but not changed by hand: the test material
#: (replaced through its own upload, which scans it) and a run's result.
_READ_ONLY_DIRS = (SAMPLE_INPUT_DIR, "output")
#: The wizard's own records inside or beside the package; never a file of it.
_HIDDEN_NAMES = (MANIFEST_NAME, UPLOADED_NAMES_FILE)
_PROMPTS = "prompts"
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


class PackageFileError(ValueError):
    """A package file the editor may not read or save, with the answer's status and code.

    ``extra`` goes into the error's detail as it is (``variables`` for a key
    given a value in ``.env.example``).
    """

    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None:
        self.status = status
        self.code = code
        self.extra = extra
        super().__init__(message)


# A variable of ``.env.example`` as the web app's form reads it (lib/env-file.ts):
# ``NAME=value`` and ``export NAME=value``, or commented out, ``# NAME=value``.
_ENV_ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_ENV_COMMENTED_ASSIGNMENT = re.compile(r"^\s*#\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
_ENV_QUOTED = re.compile(r"^([\"'])(.*)\1\s*(?:#.*)?$")
#: A part of a variable's name (between underscores) ending in one of these
#: names a credential: AZURE_API_KEY, HF_TOKEN, CLIENT_SECRET, OPENAI_APIKEY,
#: DOCLING_API_PASSWORD. ``MAX_TOKENS`` and ``KEYWORDS`` do not.
_CREDENTIAL_WORDS = ("KEY", "SECRET", "TOKEN", "PASSWORD")
#: Credentials the generated ``.env.example`` lists under a name with no such part.
_CREDENTIAL_NAMES = frozenset({"GOOGLE_SERVICE_ACCOUNT_JSON"})


def _env_value(raw: str) -> str:
    """A value as ``.env.example`` writes it, without its quotes or a trailing comment."""
    text = raw.strip()
    if text.startswith("#"):  # ``NAME=  # a comment``: no value
        return ""
    quoted = _ENV_QUOTED.match(text)
    if quoted:
        return quoted.group(2)
    # ``value  # a comment``: a ``#`` after white space starts the comment. Found
    # by a scan, not a regex, which backtracks on a long run of spaces.
    for at, char in enumerate(text):
        if char == "#" and at > 0 and text[at - 1].isspace():
            return text[:at].rstrip()
    return text


def _is_credential_name(name: str) -> bool:
    upper = name.upper()
    if upper in _CREDENTIAL_NAMES:
        return True
    return any(part.endswith(_CREDENTIAL_WORDS) for part in upper.split("_") if part)


def _is_placeholder(value: str) -> bool:
    """A value that is plainly no key: empty, ``<your key>``, ``your-key-here``, ``xxxx``."""
    value = value.strip()
    if not value:
        return True
    if value.startswith("<") and value.endswith(">"):
        return True
    if value.lower().startswith("your"):
        return True
    return set(value) <= set("xX*.-_")


def env_example_key_values(text: str) -> list[str]:
    """The variables of ``.env.example`` that give a credential a value, by name.

    ``.env.example`` lists what the package needs, without values: the keys
    are typed where the package is downloaded and go into its ``.env`` in the
    browser. A key typed into ``.env.example`` would be kept on the server and
    shipped in both zips. A credential (``_is_credential_name``) may stand
    there empty or with a placeholder (``_is_placeholder``), also commented
    out; any other value is refused. Other variables (a model name, an API
    version, an endpoint) keep their example values. A byte order mark before
    the first line (as Windows editors write one) is not part of its name.
    """
    found: list[str] = []
    for line in text.removeprefix("\ufeff").splitlines():
        match = _ENV_COMMENTED_ASSIGNMENT.match(line) or _ENV_ASSIGNMENT.match(line)
        if match is None:
            continue
        name, raw = match.group(1), match.group(2)
        if _is_credential_name(name) and not _is_placeholder(_env_value(raw)):
            if name not in found:
                found.append(name)
    return found


def is_secret_name(relative_path: str) -> bool:
    """Whether a path names an environment file that would hold keys.

    ``.env``, every ``.env*`` name but ``.env.example`` and every ``*.env``
    name, in any folder and any case. The server keeps no such file for a
    user: the keys are added to the downloaded package in the browser.
    """
    name = relative_path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name == ENV_EXAMPLE_NAME:
        return False
    # ``.env``, ``.env.local``, ``.envrc``, and the other way round:
    # ``prod.env``, ``local.env``, ``keys.env``.
    return name.startswith(".env") or name.endswith(".env")


def package_file_path(relative: Any) -> str:
    """``relative`` as a plain path inside ``poc/``; PackageFileError for anything else.

    No absolute path, no ``..``, no backslash (a Windows separator would be one
    file name here and another path there), no control character.
    """
    invalid = PackageFileError(422, "invalid_path", "the path is not a file of the package")
    if (
        not isinstance(relative, str)
        or len(relative) > MAX_PACKAGE_PATH_CHARS
        or "\\" in relative
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in relative)
        or relative.startswith("/")
        or _DRIVE_PREFIX.match(relative)
    ):
        raise invalid
    normalised = _normalise(relative)
    if normalised is None:
        raise invalid
    if is_secret_name(normalised):
        raise PackageFileError(
            422,
            "secrets_not_stored",
            "environment files with keys are not kept on the server; "
            "add the keys to the package when you download it",
        )
    return normalised


def _package_file(poc_dir: str, relative: Any) -> tuple[str, str]:
    """The normalised path and the real file it names inside ``poc_dir``.

    The file must be the session's own regular file: not a symlink and not
    reached through one (``_linked_part``, ``regular_file``).
    """
    normalised = package_file_path(relative)
    missing = PackageFileError(404, "not_found", "file not found")
    if normalised.rsplit("/", 1)[-1] in _HIDDEN_NAMES:
        raise missing
    root = Path(poc_dir)
    if _linked_part(root, normalised) is not None:
        raise missing
    target = root / normalised
    if not regular_file(target, poc_dir):
        raise missing
    return normalised, str(target)


def package_file_read_only(normalised: str) -> str | None:
    """Why the editor may not save this file, as an error code; None when it may.

    Nor a file in a hidden folder or ``__pycache__``: those are outside the
    package digest (``_in_version``), and every saved edit must count as a
    change to the package a test run is tied to, but a README's. Nor the test
    page (``app.py`` at the root and everything under ``ui/``), which is the
    scaffolder's template as it is. Nor, while the test runs use the project's
    shared runner key, the package's code and ``config.yaml``
    (``is_package_code``, ``code_edit_needs_own_runner_key``): user-written code
    and endpoints run only with a runner key of its own. The other files stay
    editable.
    """
    parts = normalised.split("/")
    if parts[-1] == AI_MARKER_NAME or parts[0] in _READ_ONLY_DIRS:
        return "file_read_only"
    if any(folder.startswith(".") or folder == "__pycache__" for folder in parts[:-1]):
        return "file_read_only"
    if parts == [_TEST_PAGE_ENTRY] or (len(parts) > 1 and parts[0] == _TEST_PAGE_DIR):
        return "file_read_only"
    if parts[-1] != ENV_EXAMPLE_NAME and not parts[-1].lower().endswith(EDITABLE_SUFFIXES):
        return "file_type_not_editable"
    if is_package_code(normalised) and _code_edits_wait():
        return CODE_NEEDS_OWN_RUNNER_KEY
    return None


#: Why code is not saved: the test runs use the project's shared runner key.
CODE_NEEDS_OWN_RUNNER_KEY = "code_edit_needs_own_runner_key"
#: Besides every Python file, what decides what a run installs (requirements.txt)
#: and where it sends its model calls, with the runner's key (config.yaml).
_CODE_LIKE_NAMES = frozenset({"requirements.txt", "config.yaml", "config.yml"})


def is_package_code(normalised: str) -> bool:
    """Whether a package file is code, or settings that decide where the key goes.

    Every Python file (the run imports the package's modules and loads
    ``schemas/output_schema.py`` with importlib), ``requirements.txt``, and
    ``config.yaml``, which names the model endpoints the run calls with the
    runner's key. The other files a run reads are data to it: the prompts as
    text and the schema's JSON files as JSON, and the run installs nothing
    (the runner image has its packages).
    """
    name = normalised.rsplit("/", 1)[-1].lower()
    return name.endswith(".py") or name in _CODE_LIKE_NAMES


def _code_edits_wait() -> bool:
    """True while the editor saves no code: user-written code runs only with a runner key
    of its own (``sandbox_runner.runs_use_shared_key``)."""
    from wizard_api.services import sandbox_runner

    return sandbox_runner.runs_use_shared_key()


def counts_for_package_digest(normalised: str) -> bool:
    """Whether a change to this file changes the digest a test run is tied to.

    By its name, the rule ``_version_files`` walks by (``_in_version``): every
    file of the package but a README outside ``prompts/`` and what is not part
    of the package. So every file the editor saves but a README does.
    """
    if normalised in {name.replace(os.sep, "/") for name in _VERSION_FILES}:
        return True
    return _in_version(normalised.split("/"))


def content_digest(data: bytes) -> str:
    """What a save is compared against: the file as the editor read it."""
    return hashlib.sha256(data).hexdigest()


def package_file_answer(normalised: str, data: bytes) -> dict[str, Any]:
    """What the editor is told about a file beside its text."""
    reason = package_file_read_only(normalised)
    return {
        "path": normalised,
        "digest": content_digest(data),
        "bytes": len(data),
        "editable": reason is None,
        "read_only_reason": reason,
        "affects_package": counts_for_package_digest(normalised),
    }


def _text(data: bytes) -> str:
    """``data`` as the text the editor shows; PackageFileError for anything but UTF-8 text."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    if text is None or "\x00" in text:
        raise PackageFileError(415, "file_not_text", "the file is not text and cannot be shown")
    return text


def _read_capped(target: str) -> bytes:
    """Up to one byte over the limit of ``target``, never through a link.

    The file was checked to be a regular one; ``O_NOFOLLOW`` (where the
    platform has it) keeps a link put in its place since then from being read.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(target, flags)
    except OSError as exc:  # gone, or a link now
        raise PackageFileError(404, "not_found", "file not found") from exc
    with os.fdopen(fd, "rb") as fh:
        return fh.read(MAX_PACKAGE_FILE_BYTES + 1)


def read_package_file(poc_dir: str, relative: Any) -> dict[str, Any]:
    """One file of the package as text, with the digest a later save names."""
    normalised, target = _package_file(poc_dir, relative)
    data = _read_capped(target)
    if len(data) > MAX_PACKAGE_FILE_BYTES:
        raise PackageFileError(413, "file_too_large", "the file is too large to open here")
    return {**package_file_answer(normalised, data), "content": _text(data)}


def write_package_file(
    poc_dir: str, relative: Any, content: str, base_digest: str
) -> dict[str, Any]:
    """Save the editor's text over an existing package file.

    Only a file that is already there, of a kind a person edits by hand, and
    only while it is still what the editor read (``base_digest``): the agent
    rewrites the package during its turns, and a save over its newer version
    would lose that silently. The new content replaces the file in one step (a
    temporary file beside it, then a rename), so a run or a zip never reads
    half of it, and a link put in the file's place is replaced, not followed.
    """
    # By its name first: the AI marker is refused whether or not one is on disk.
    reason = package_file_read_only(package_file_path(relative))
    if reason == "file_read_only":
        raise PackageFileError(403, reason, "this file is not changed by hand")
    if reason == CODE_NEEDS_OWN_RUNNER_KEY:
        raise PackageFileError(
            403,
            reason,
            "the package's code and config.yaml can be edited here once the test runs use "
            "their own key",
        )
    if reason is not None:
        raise PackageFileError(422, reason, "files of this type cannot be edited here")
    normalised, target = _package_file(poc_dir, relative)
    not_text = PackageFileError(422, "file_not_text", "the content is not text")
    if "\x00" in content:
        raise not_text
    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError as exc:  # a lone surrogate
        raise not_text from exc
    if len(data) > MAX_PACKAGE_FILE_BYTES:
        raise PackageFileError(413, "file_too_large", "the file is too large to save here")
    if normalised.rsplit("/", 1)[-1] == ENV_EXAMPLE_NAME:
        valued = env_example_key_values(content)
        if valued:
            raise PackageFileError(
                422,
                "key_value_not_stored",
                "a key's value is not kept on the server: leave "
                + ", ".join(valued)
                + " empty in .env.example and give the value when you download the package",
                variables=valued,
            )
    if content_digest(_read_capped(target)) != base_digest:
        raise PackageFileError(
            409,
            "file_changed",
            "the file was changed after you opened it; open it again to see the new version",
        )
    mode = os.stat(target).st_mode & 0o777
    fd, temporary = tempfile.mkstemp(
        dir=os.path.dirname(target), prefix=_EDIT_TEMP_PREFIX, suffix=_EDIT_TEMP_SUFFIX
    )
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
    return package_file_answer(normalised, data)


#: The folder the wizard writes the solution's documentation into (step 12).
SOLUTION_DOCS_DIR = "docs"
#: The documents ``generate_docs.py`` writes there, in its order: solution_wizard's
#: ``docs_generator.DOC_NAMES``. Kept here because the api hands the documents
#: over without solution_wizard installed; a test holds the two lists together.
SOLUTION_DOC_NAMES = (
    "genai_product_canvas",
    "technical_specification",
    "user_guide",
    "developer_guide",
    "evaluation_plan",
)
#: What the AI Act screening writes when the user asks for one (SKILL.md Phase 12): the
#: data beside the blueprint and the brief in ``docs/``. Optional, and not among the
#: documents ``generate_docs.py`` writes, so :data:`SOLUTION_DOC_NAMES` stays as that
#: script has it.
SCREENING_DATA_NAME = "ai_act_screening.json"
SCREENING_BRIEF_NAME = f"{SOLUTION_DOCS_DIR}/ai_act_screening.md"
#: The diagram's name in the deployable package. It is drawn from the session's
#: blueprint when the package is taken, not copied, see :func:`stored_bpmn`.
SOLUTION_BPMN_NAME = artifact_sync.WORKFLOW_BPMN_FILE
#: A solution file larger than this is left out of the package. The documents
#: and diagrams the wizard writes are a few kilobytes each.
MAX_SOLUTION_FILE_BYTES = 5 * 1024 * 1024


def _solution_file(root: str, relative: str) -> str | None:
    """The session's file at ``relative``, when it is a real file of a sane size."""
    path = os.path.join(root, relative)
    if not regular_file(path, root) or os.path.getsize(path) > MAX_SOLUTION_FILE_BYTES:
        return None
    return path


def solution_files(output_dir: str | None) -> list[tuple[str, str]]:
    """The files beside ``poc/`` that go into the deployable package as they are.

    Each entry is the name the file has in the package and where it is in the
    session: the blueprint the wizard wrote (the use case, the business and
    technical specification with the model provider and preferences, the
    components and the workflow), the workflow as a Mermaid diagram, and the
    documents ``generate_docs.py`` writes (:data:`SOLUTION_DOC_NAMES`), and the AI Act
    screening with its brief when the user asked for one. Only those: anything
    else in ``docs/`` (a ``.env``, ``__pycache__``, a copy of a test document)
    stays out. The BPMN diagram is not here; it is drawn when the
    package is taken (:data:`SOLUTION_BPMN_NAME`).

    Real files only, as in the package: a symlink the agent left is not
    followed, and neither is a linked ``docs/`` folder.
    """
    if not output_dir or not os.path.isdir(output_dir):
        return []
    root = os.path.realpath(output_dir)
    wanted = [artifact_sync.DRAFT_BLUEPRINT_FILE, artifact_sync.WORKFLOW_MMD_FILE]
    docs = os.path.join(root, SOLUTION_DOCS_DIR)
    docs_ok = os.path.isdir(docs) and not os.path.islink(docs)
    if docs_ok:
        wanted += [f"{SOLUTION_DOCS_DIR}/{name}.md" for name in SOLUTION_DOC_NAMES]
    wanted.append(SCREENING_DATA_NAME)
    if docs_ok:
        wanted.append(SCREENING_BRIEF_NAME)
    found: list[tuple[str, str]] = []
    for name in wanted:
        path = _solution_file(root, name)
        if path is not None:
            found.append((name, path))
    return found


def solution_file_names(output_dir: str | None, *, can_draw: bool) -> list[str]:
    """The names the deployable package carries beside ``poc/``, in its order.

    The BPMN diagram is named where the package can draw it from the session's
    blueprint (``can_draw``: solution_wizard is installed) or falls back to the
    one the session kept (:func:`stored_bpmn`).
    """
    if not output_dir or not os.path.isdir(output_dir):
        return []
    names = [name for name, _ in solution_files(output_dir)]
    if can_draw or stored_bpmn(output_dir) is not None:
        position = 1 if names[:1] == [artifact_sync.DRAFT_BLUEPRINT_FILE] else 0
        names.insert(position, SOLUTION_BPMN_NAME)
    return names


def solution_file_answer(name: str, data: bytes) -> dict[str, Any]:
    """A file beside ``poc/`` as the PoC tab's viewer is given it: text, never editable.

    The same shape as :func:`read_package_file`. These files are the wizard's
    own (the documents, the screening, the AI marker); a change to one goes
    through the wizard, so the viewer only shows them.
    """
    if len(data) > MAX_PACKAGE_FILE_BYTES:
        raise PackageFileError(413, "file_too_large", "the file is too large to open here")
    return {
        "path": name,
        "digest": content_digest(data),
        "bytes": len(data),
        "editable": False,
        "read_only_reason": "file_read_only",
        "affects_package": False,
        "content": _text(data),
    }


def read_solution_file(output_dir: str | None, name: str) -> dict[str, Any]:
    """One file the deployable package carries beside ``poc/``, by its name there.

    Only a name :func:`solution_files` lists for the session (the blueprint, the
    Mermaid diagram, the documents and the AI Act screening): any other path,
    a ``..`` or a file the package leaves out is ``not_found``, so nothing else
    in the session folder can be read this way. The BPMN diagram and the AI
    marker are drawn when the package is taken; the route gives those itself.
    """
    source = dict(solution_files(output_dir)).get(name)
    if source is None:
        raise PackageFileError(404, "not_found", "file not found")
    return solution_file_answer(name, _read_capped(source))


def stored_bpmn(output_dir: str | None) -> tuple[str, str] | None:
    """The diagram already drawn in the session, for when it cannot be drawn again.

    The workspace's (``ui_view/workflow.bpmn``, written on the last chat turn),
    else the agent's own ``workflow.bpmn``; with where it came from
    (``"workspace_view"`` or ``"agent_draft"``). Either may be older than the
    blueprint: a save in the Blueprint form or the diagram rewrites neither.
    """
    if not output_dir or not os.path.isdir(output_dir):
        return None
    root = os.path.realpath(output_dir)
    for relative, source in (
        (artifact_sync.UI_VIEW_BPMN_FILE, "workspace_view"),
        (artifact_sync.WORKFLOW_BPMN_FILE, "agent_draft"),
    ):
        path = _solution_file(root, relative)
        if path is not None:
            return path, source
    return None
