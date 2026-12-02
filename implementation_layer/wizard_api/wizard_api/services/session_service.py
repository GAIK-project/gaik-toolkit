import hashlib
import logging
import os
import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from wizard_api import telemetry
from wizard_api.config import build_session_output_dir
from wizard_api.models import BlueprintVersion, WizardSession
from wizard_api.schemas.blueprint import (
    AssumptionItem,
    BusinessContext,
    PendingTurn,
    SessionDetailResponse,
)
from wizard_api.schemas.session import SessionCreate, SessionUpdate
from wizard_api.services import agent_service, artifact_sync, blueprint_service, usage_caps
from wizard_api.session_state import (
    GATE_KEY_TO_STEP,
    GATE_KEYS,
    MAX_STEP,
    NOTICE_WITHOUT_TEXT,
    RECORDING_NOT_ASKED,
    check_gates_for_step_change,
    default_gate_statuses,
    merge_gate_statuses,
)
from wizard_api.storage import ensure_output_dir

logger = logging.getLogger(__name__)

MAX_PROCESS_REFERENCE_PROBLEM_CHARS = 200

# Metadata keys the server writes as a record of what happened: the chat
# transcript, the refinement history, the run the deployable package is gated
# on (#143), the agent conversation the next chat turn resumes, the agent draft
# last adopted as the blueprint. A PATCH that sets them would forge that record
# — "a successful run happened" with no run, a turn resuming a conversation of
# the caller's choosing, a stale draft adopted again — so they are refused,
# whoever the caller is.
SERVER_OWNED_METADATA_KEYS = frozenset(
    {
        "messages",
        "refinements",
        "last_successful_run",
        "latest_run",
        "latest_run_package",
        "latest_run_inputs",
        "last_successful_run_package",
        "agent_seen_run",
        "agent_sdk_session_id",
        "agent_sdk_session_ids",
        "protected",
        artifact_sync.ADOPTED_DRAFT_KEY,
        artifact_sync.AI_STEPS_KEY,
        artifact_sync.USER_LANES_KEY,
        "gate_reopened",
        "gate_replay",
        "voided_runs",
        "approved_content",
        "user_edits",
        "agent_seen_edit",
        "pending_user_edits",
        blueprint_service.UNDO_CURSOR_KEY,
        # The diagram layout: only PUT /bpmn/layout writes it, with its checks
        # (bpmn_layout.clean_layout) and its 64 KB bound.
        "bpmn_layout",
        # The session's spend and its warning (services/usage_caps.py): a caller
        # that could set them could lift its own cap.
        "usage_cost_usd",
        "usage_warned",
    }
)

#: Session metadata key: the gate whose approval was taken back for a change,
#: with who did it and why. Kept until that gate is approved again; the page
#: says so, and the agent is told with every message meanwhile.
REOPENED_KEY = "gate_reopened"
#: Session metadata key: set while a session walks its gates again after one
#: was reopened. The artifacts of the later phases are already on disk then,
#: so the step follows them at once instead of waiting for a new one to appear.
REPLAY_KEY = "gate_replay"
#: Runs that were the session's latest when a gate was reopened: they tested
#: the solution as it was, so they are never recorded as its successful run.
VOIDED_RUNS_KEY = "voided_runs"
#: Session metadata key: the digest of the package the latest run was started on
#: (``approved_package_digest``, which covers ``prompts/``).
RUN_PACKAGE_KEY = "latest_run_package"
#: Session metadata key: the names of the files in ``sample_input/`` when the
#: latest run was started, the material it ran on. The PoC tab tells a result
#: from other material than what is listed now, also after a reload.
RUN_INPUTS_KEY = "latest_run_inputs"
#: Session metadata key: that digest for the run recorded as ``last_successful_run``.
#: Gate 3 is refused while the package on disk differs from it: the run that
#: passed tested another package. Absent in a session whose run was recorded
#: before the digest was kept; such a session is approved as it was.
SUCCESSFUL_RUN_PACKAGE_KEY = "last_successful_run_package"
#: That key's value for a successful run recorded without a digest in a session
#: that keeps digests: nothing says which package the run tested, so Gate 3 is
#: refused until a run with a known package succeeds. Never a digest (16 hex).
UNKNOWN_RUN_PACKAGE = "unknown"
#: Session metadata key: digests of the solution and of the package as they were
#: when Gate 3 was approved. A chat turn that leaves either different has
#: changed what the gates approved, and the gate that covers it reopens.
APPROVED_CONTENT_KEY = "approved_content"
#: Session metadata key: the package files the user saved in the PoC tab's
#: editor, each with its path and time, the latest last. The record of who
#: changed the package by hand; the agent is told of the ones it has not heard of.
USER_EDITS_KEY = "user_edits"
#: Session metadata key: the time of the latest of those edits the agent has
#: been told about (like ``agent_seen_run`` for a run).
AGENT_SEEN_EDIT_KEY = "agent_seen_edit"
#: How many edits the record keeps.
MAX_USER_EDITS = 50
#: Session metadata key: what the user changed in the blueprint through the
#: workspace's operations (one summary per change, the latest last), for the
#: agent to hear of with its next turn.
PENDING_USER_EDITS_KEY = "pending_user_edits"
#: How many of those summaries are kept.
MAX_PENDING_USER_EDITS = 50


class ServerOwnedMetadataError(ValueError):
    def __init__(self, keys: list[str]):
        self.keys = keys
        super().__init__(f"metadata keys are set by the server, not the caller: {', '.join(keys)}")


def check_metadata_patch(metadata: dict) -> None:
    """For what an HTTP caller sends, on create and on PATCH: the server's own
    writes (feedback, artifact sync, a recorded run) go through update_session
    with these keys and must."""
    forbidden = sorted(SERVER_OWNED_METADATA_KEYS & set(metadata))
    if forbidden:
        raise ServerOwnedMetadataError(forbidden)


def _session_status(step: int, metadata: dict) -> str:
    if metadata.get("status") == "done" or step >= MAX_STEP:
        return "done"
    return "active"


def _session_title(metadata: dict) -> str:
    title = metadata.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return "Nimetön sessio"


#: Metadata the server keeps for itself and leaves out of session responses:
#: the diagram layout can grow to megabytes, and the web app reads it only
#: through ``GET /bpmn``, which lays it over the drawing.
_SERVER_ONLY_METADATA = frozenset({"bpmn_layout"})


def public_metadata(metadata: dict | None) -> dict:
    """``metadata`` without the keys only the server reads (``_SERVER_ONLY_METADATA``)."""
    return {k: v for k, v in (metadata or {}).items() if k not in _SERVER_ONLY_METADATA}


def _to_response(session: WizardSession) -> dict:
    return {
        "id": session.id,
        "user_id": session.user_id,
        "step": session.step,
        "gate_statuses": session.gate_statuses,
        "metadata": public_metadata(session.session_metadata),
        "output_dir": session.output_dir,
        "active_version": session.active_version,
        "aiops_recording": session.aiops_recording,
        "aiops_notice_version": session.aiops_notice_version,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    }


def _business_context_from_draft(data: dict | None) -> BusinessContext | None:
    """The business-facing framing from the agent's V1 draft blueprint, read for
    us by ``artifact_sync``. ``None`` when there is no draft yet, or no business
    framing in it."""
    if not data:
        return None
    business = data.get("business_spec") or {}
    use_case = data.get("use_case") or {}

    def _str(value: object) -> str:
        return value.strip() if isinstance(value, str) else ""

    def _list(value: object) -> list[str]:
        # The template says list, but the agent sometimes writes one sentence
        # as a plain string. Dropping it left Gate 1 reporting the field as
        # missing while the conversation had answered it.
        if isinstance(value, str):
            return [value.strip()] if value.strip() else []
        if not isinstance(value, list):
            return []
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]

    ctx = BusinessContext(
        current_process=_str(business.get("current_process")),
        pain_points=_list(business.get("pain_points")),
        intended_users=_list(business.get("intended_users")),
        reviewers=_list(business.get("reviewers")),
        expected_value=_list(business.get("expected_value")),
        knowledge_processes=_list(use_case.get("knowledge_processes")),
        domain=_str(use_case.get("domain")),
    )
    # Nothing worth surfacing if the file had no business framing at all.
    if not any(
        [
            ctx.current_process,
            ctx.pain_points,
            ctx.intended_users,
            ctx.reviewers,
            ctx.expected_value,
            ctx.knowledge_processes,
            ctx.domain,
        ]
    ):
        return None
    return ctx


#: What the agent writes for something it has not learned yet. The same rule as
#: the panel's (solution_wizard_v2/lib/known-values.ts): such a value is shown
#: as missing and does not count towards approving Gate 1.
_NOT_KNOWN = re.compile(
    r"^(unknown|n/?a|none|tbd|-|tuntematon|ei (vielä )?tiedossa|not known( yet)?)\.?$",
    re.IGNORECASE,
)


def _known(value: str) -> bool:
    return bool(value.strip()) and not _NOT_KNOWN.match(value.strip())


def gate1_missing(ctx: BusinessContext | None) -> list[str]:
    """The draft fields Gate 1 still lacks, as the panel decides it
    (components/gate1-review.tsx ``gate1Missing``): its approve button stays
    disabled until both are there. Field paths in use_case.blueprint.json."""
    missing = []
    if ctx is None or not _known(ctx.current_process):
        missing.append("business_spec.current_process")
    if ctx is None or not any(_known(v) for v in ctx.expected_value):
        missing.append("business_spec.expected_value")
    return missing


def gate1_missing_from_draft(data: dict | None) -> list[str]:
    return gate1_missing(_business_context_from_draft(data))


def _dicts(value: object) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _ref(value: object) -> str:
    """An id as the diagram generator compares it: exactly, spaces and all."""
    return value if isinstance(value, str) else ""


def process_reference_problems(data: dict | None) -> list[tuple[str, str, str]]:
    """What in the draft's decisions and paths the diagram cannot draw.

    The diagram generator (solution_wizard's bpmn_generator) draws a decision
    point only after a step it finds, a branch only to a step or "end", and an
    exception path only on a step; anything else it leaves out without a word.
    In an invoice run the agent wrote a decision with an empty ``after`` and no
    branches and a rejection path with an empty ``attached_to``, and the first
    diagram lacked both. Each problem is ``(field path, the agent's name for it,
    what is wrong)``; the name is the agent's text, to be quoted as data.

    Nothing is reported before the workflow has steps: the skill collects the
    decisions (Phase 3.5) before it builds ``workflow.steps`` (Phase 6). Ids are
    compared exactly, as the generator does.
    """
    if not isinstance(data, dict):
        return []
    process = data.get("business_process")
    workflow = data.get("workflow")
    steps = _dicts(workflow.get("steps")) if isinstance(workflow, dict) else []
    if not steps:
        return []
    if not isinstance(process, dict):
        process = {}
    step_ids = {_ref(s.get("id")) for s in steps + _dicts(process.get("manual_steps"))}
    step_ids.discard("")
    # Steps of type "decision", and each step's dependents, for a choice written twice.
    decision_steps = {_ref(s.get("id")) for s in steps if _text(s.get("type")) == "decision"}
    dependents: dict[str, set[str]] = {}
    for s in steps:
        deps = s.get("depends_on")
        for dep in deps if isinstance(deps, list) else []:
            if isinstance(dep, str):
                dependents.setdefault(dep, set()).add(_ref(s.get("id")))
    seen_after: set[str] = set()

    problems: list[tuple[str, str, str]] = []
    for i, decision in enumerate(_dicts(process.get("decision_points"))):
        path = f"business_process.decision_points[{i}]"
        name = _text(decision.get("name")) or _text(decision.get("id"))
        after = _ref(decision.get("after"))
        branches = _dicts(decision.get("branches"))
        # "end" is kept: a point that lets some cases end is not a decision step's choice.
        targets = {_ref(b.get("target")) for b in branches} - {""}
        if not after.strip():
            problems.append((path, name, "after is empty"))
        elif after not in step_ids:
            problems.append((path, name, f'after names no step: "{after}"'))
        elif after in decision_steps:
            # Right after a decision step: the step's own gateway is left with one
            # way out, into this point's. One of them is enough.
            problems.append(
                (
                    path,
                    name,
                    f'comes right after the step of type "decision" "{after}", which already '
                    "decides there: write the choice once, as that step or as this decision point",
                )
            )
        else:
            # The same choice written twice is drawn twice (the point is its own
            # gateway): the point leads to two or more of the very steps a
            # decision step right after it chooses between, and nowhere else.
            repeated = next(
                (
                    d
                    for d in sorted(dependents.get(after, set()))
                    if d in decision_steps
                    and len(targets) >= 2
                    and targets <= dependents.get(d, set())
                ),
                None,
            )
            if repeated is not None:
                problems.append(
                    (
                        path,
                        name,
                        f'repeats the choice of the step of type "decision" "{repeated}": '
                        "write the choice once, as that step or as this decision point",
                    )
                )
        if after.strip() and after in step_ids:
            if after in seen_after:
                problems.append((path, name, f'another decision point is already after "{after}"'))
            seen_after.add(after)
        if len(branches) < 2:
            problems.append((path, name, f"has {len(branches)} branches, needs at least two"))
        for n, branch in enumerate(branches, start=1):
            target = _ref(branch.get("target"))
            if not target.strip():
                problems.append((path, name, f"branch {n} has no target"))
            elif target != "end" and target not in step_ids:
                problems.append((path, name, f'branch {n} target names no step: "{target}"'))
    for i, path_item in enumerate(_dicts(process.get("exceptions"))):
        path = f"business_process.exceptions[{i}]"
        name = _text(path_item.get("name")) or _text(path_item.get("id"))
        attached = _ref(path_item.get("attached_to"))
        if not attached.strip():
            problems.append((path, name, "attached_to is empty"))
        elif attached not in step_ids:
            problems.append((path, name, f'attached_to names no step: "{attached}"'))
        outcome = _ref(path_item.get("outcome"))
        if outcome.startswith("loop_to:") and outcome.split(":", 1)[1].strip() not in step_ids:
            problems.append((path, name, f'outcome names no step: "{outcome}"'))
    try:
        problems.extend(_integration_marker_problems(data, steps))
    except Exception:  # the marker check never takes the decision and path problems with it
        logger.warning("integration marker check failed", exc_info=True)
    return problems


def _integration_marker_problems(data: dict, steps: list[dict]) -> list[tuple[str, str, str]]:
    """Markers that name no integration target.

    A step that sends to an integration target itself says so in
    ``parameters.integration_target``, with the target's exact name, and the
    diagram then draws no generated "Submit to …" task beside it
    (solution_wizard's bpmn_generator, ``integration_marker``). A marker that
    matches no name in ``technical_spec.integration_targets`` is not read, so
    the exact names are quoted for the agent to copy. Without solution_wizard
    there is no diagram, and nothing to check.
    """
    try:
        from solution_wizard.bpmn_generator import integration_marker
    except ImportError:  # pragma: no cover - optional in minimal installs
        return []
    spec = data.get("technical_spec")
    spec = spec if isinstance(spec, dict) else {}
    raw_targets = spec.get("integration_targets")
    targets = [str(t) for t in raw_targets] if isinstance(raw_targets, list) else []
    exact = ", ".join(f'"{t}"' for t in targets)
    problems: list[tuple[str, str, str]] = []
    for i, step in enumerate(steps):
        marker = integration_marker(step)
        if marker is None or marker in targets:
            continue
        problem = (
            f'names no integration target: "{marker}"; use one of the exact names '
            f"in technical_spec.integration_targets: {exact}"
            if targets
            else f'names no integration target: "{marker}"; '
            "technical_spec.integration_targets is empty"
        )
        if len(problem) > MAX_PROCESS_REFERENCE_PROBLEM_CHARS:
            prefix = 'names no integration target: "'
            suffix = (
                '". Read technical_spec.integration_targets '
                f"in {artifact_sync.DRAFT_BLUEPRINT_FILE} and copy an exact name."
                if targets
                else '"; technical_spec.integration_targets is empty'
            )
            room = MAX_PROCESS_REFERENCE_PROBLEM_CHARS - len(prefix) - len(suffix)
            preview = marker if len(marker) <= room else marker[: room - 1] + "…"
            problem = prefix + preview + suffix
        problems.append(
            (
                f"workflow.steps[{i}].parameters.integration_target",
                _text(step.get("name")) or _text(step.get("id")),
                problem,
            )
        )
    return problems


def _assumptions_from_draft(data: dict | None) -> list[AssumptionItem]:
    """The draft blueprint's ``assumptions[]``, or an empty list when there is
    no draft yet."""
    raw = data.get("assumptions") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        return []
    out: list[AssumptionItem] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        out.append(
            AssumptionItem(
                id=str(item.get("id") or ""),
                text=text.strip(),
                status=str(item.get("status") or "unconfirmed"),
                impact=str(item.get("impact") or ""),
            )
        )
    return out


def _pending_turn(session: WizardSession) -> PendingTurn | None:
    """The chat turn in progress for this session, for a page loaded mid-reply."""
    turn = agent_service.running_turn(str(session.id))
    if turn is None:
        return None
    return PendingTurn(
        user_message=turn.user_message,
        started_at=datetime.fromtimestamp(turn.started_at, UTC),
    )


def session_detail(
    db: Session,
    session: WizardSession,
    versions: list[BlueprintVersion] | None = None,
    active: BlueprintVersion | None = None,
) -> SessionDetailResponse:
    if versions is None:
        versions = blueprint_service.list_versions(db, session.id)
    if active is None:
        active = blueprint_service.get_active_version(db, session)
    metadata = session.session_metadata
    # One read of the agent's draft for every field derived from it.
    draft = artifact_sync.read_draft_blueprint(session.output_dir)
    messages = metadata.get("messages")
    if not isinstance(messages, list):
        messages = []
    blueprint = (
        active.content
        if active
        else blueprint_service.default_blueprint_content(_session_title(metadata))
    )
    return SessionDetailResponse(
        id=str(session.id),
        user_id=session.user_id,
        title=_session_title(metadata),
        step=session.step,
        status=_session_status(session.step, metadata),
        gate_statuses=session.gate_statuses,
        metadata=public_metadata(metadata),
        output_dir=session.output_dir,
        active_version=session.active_version,
        aiops_recording=session.aiops_recording,
        aiops_notice_version=session.aiops_notice_version,
        versions=[
            {"version": v.version, "note": v.note, "created_at": v.created_at} for v in versions
        ],
        blueprint=blueprint,
        business_context=_business_context_from_draft(draft),
        target_output_spec=artifact_sync.target_output_spec_from_draft(draft) if draft else None,
        extraction_proposal=artifact_sync.read_extraction_proposal(session.output_dir),
        assumptions=_assumptions_from_draft(draft),
        messages=messages,
        pending_turn=_pending_turn(session),
        agent_live=agent_service.is_live(str(session.id)),
        created_at=session.created_at,
        updated_at=session.updated_at,
    )


def create_session(db: Session, payload: SessionCreate) -> WizardSession:
    session_id = uuid.uuid4()
    output_dir = build_session_output_dir(payload.user_id, session_id)
    ensure_output_dir(output_dir)

    title = (payload.title or "").strip() or "Nimetön sessio"
    metadata = dict(payload.metadata)
    metadata.setdefault("title", title)
    metadata.setdefault("status", "active")
    metadata.setdefault("messages", [])

    session = WizardSession(
        id=session_id,
        user_id=payload.user_id,
        output_dir=output_dir,
        session_metadata=metadata,
        aiops_recording=payload.aiops_recording or RECORDING_NOT_ASKED,
        # A notice version without an answer says nothing: the chat still asks.
        aiops_notice_version=(
            payload.aiops_notice_version if payload.aiops_recording else NOTICE_WITHOUT_TEXT
        ),
    )
    db.add(session)
    db.flush()
    blueprint_service.create_initial_version(db, session, title=title)
    db.commit()
    db.refresh(session)
    return session


def answer_recording(
    db: Session, session: WizardSession, answer: str, notice_version: int = NOTICE_WITHOUT_TEXT
) -> str:
    """Give ``session`` its recording answer, once; returns the answer in force.

    One conditional UPDATE, so two answers given at the same moment cannot both
    be taken: only the first finds the row ``not_asked``. The other reads back
    the answer that stands, which the caller compares with its own.

    ``notice_version`` is the notice that answer was given to and is set with it,
    so the same answer given again to a later notice does not change what the
    user agreed to.
    """
    db.execute(
        update(WizardSession)
        .where(
            WizardSession.id == session.id,
            WizardSession.aiops_recording == RECORDING_NOT_ASKED,
        )
        .values(aiops_recording=answer, aiops_notice_version=notice_version)
    )
    db.commit()
    db.refresh(session)
    return session.aiops_recording


def get_session(db: Session, session_id: uuid.UUID) -> WizardSession | None:
    return db.get(WizardSession, session_id)


def list_sessions(db: Session, user_id: str) -> list[WizardSession]:
    stmt = (
        select(WizardSession)
        .where(WizardSession.user_id == user_id)
        .order_by(WizardSession.updated_at.desc())
    )
    return list(db.scalars(stmt).all())


def move_owner(db: Session, legacy_user_id: str, owner: str) -> int:
    """Move the sessions saved under ``legacy_user_id`` (an e-mail address, from
    before owner ids) to ``owner``; how many moved.

    ``updated_at`` stays as it was, so the move does not restart the retention
    period. The folders keep their paths: a session made before owner ids keeps
    its files where they are until it is removed.
    """
    result = db.execute(
        update(WizardSession)
        .where(WizardSession.user_id == legacy_user_id)
        .values(user_id=owner, updated_at=WizardSession.updated_at)
        .execution_options(synchronize_session=False)
    )
    # The usage caps' spend and session count go with the sessions.
    usage_caps.move_user(db, legacy_user_id, owner)
    db.commit()
    return result.rowcount or 0


def lock_fresh(db: Session, session: WizardSession) -> WizardSession:
    """Re-read the row from the database and hold it until the next commit.

    ``metadata`` is one JSONB object, and every writer builds the *whole* new
    object from the copy it holds. A chat turn holds its copy for minutes while
    the agent works; a sandbox run recorded in the meantime (``last_successful_run``)
    was then written over by the turn's own ``append_messages``, so the run the
    UI had reported as succeeded was unknown to the api and the deployable
    package answered 409 (#253). Reading the row again under ``FOR UPDATE``
    makes each read–modify–write start from what is stored now and keeps a
    second writer waiting until the first has committed.
    """
    db.refresh(session, with_for_update=True)
    return session


def update_session(db: Session, session: WizardSession, payload: SessionUpdate) -> WizardSession:
    lock_fresh(db, session)
    # Gates are checked against what the session looks like *after* this patch,
    # so a request that approves a gate and advances in one go is allowed, while
    # one that only advances is not. Raises GateNotApprovedError, which the
    # router turns into a 409.
    effective_gates = (
        merge_gate_statuses(session.gate_statuses, payload.gate_statuses)
        if payload.gate_statuses is not None
        else session.gate_statuses
    )
    if payload.step is not None:
        check_gates_for_step_change(session.step, payload.step, effective_gates)
        session.step = payload.step
        metadata = dict(session.session_metadata)
        metadata["status"] = _session_status(session.step, metadata)
        session.session_metadata = metadata
    if payload.gate_statuses is not None:
        session.gate_statuses = effective_gates
    if payload.metadata is not None:
        session.session_metadata = {**session.session_metadata, **payload.metadata}
    reopened = session.session_metadata.get(REOPENED_KEY)
    if isinstance(reopened, dict) and effective_gates.get(reopened.get("gate")) == "approved":
        # The reopened gate has its approval again: nothing is left to say about it.
        session.session_metadata = {
            key: value for key, value in session.session_metadata.items() if key != REOPENED_KEY
        }
    session.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(session)
    return session


def record_user_edit(db: Session, session: WizardSession, path: str) -> WizardSession:
    """Add a file the user saved in the editor to the session's record of edits.

    Read under the row lock like every other metadata write (``lock_fresh``):
    a chat turn or a run recorded meanwhile is kept.
    """
    lock_fresh(db, session)
    metadata = dict(session.session_metadata)
    edits = [e for e in metadata.get(USER_EDITS_KEY) or [] if isinstance(e, dict)]
    # Always with microseconds, so two times compare as text.
    edits.append({"path": path, "at": datetime.now(UTC).isoformat(timespec="microseconds")})
    metadata[USER_EDITS_KEY] = edits[-MAX_USER_EDITS:]
    session.session_metadata = metadata
    session.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(session)
    return session


def pending_user_edits(metadata: dict | None) -> list[str]:
    """The summaries of the user's blueprint changes the agent has not been told of."""
    return [e for e in (metadata or {}).get(PENDING_USER_EDITS_KEY) or [] if isinstance(e, str)]


def clear_told_user_edits(db: Session, session: WizardSession, told: list[str]) -> WizardSession:
    """Drop the summaries the agent was told of from ``pending_user_edits``.

    Read under the row lock (``lock_fresh``). Only the told ones go: a summary
    recorded since stays for the next turn. The list keeps its last
    ``MAX_PENDING_USER_EDITS`` only, so the head of what was told may have left
    it meanwhile; the longest tail of ``told`` that the list starts with is
    what is dropped.
    """
    if not told:
        return session
    lock_fresh(db, session)
    current = pending_user_edits(session.session_metadata)
    kept = current
    for size in range(min(len(told), len(current)), 0, -1):
        if current[:size] == told[-size:]:
            kept = current[size:]
            break
    if kept != current:
        session.session_metadata = {**session.session_metadata, PENDING_USER_EDITS_KEY: kept}
        session.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(session)
    return session


def unseen_user_edits(metadata: dict | None) -> list[dict[str, str]]:
    """The recorded edits the agent has not been told of: one per file, its latest."""
    metadata = metadata or {}
    seen = metadata.get(AGENT_SEEN_EDIT_KEY)
    seen = seen if isinstance(seen, str) else ""
    latest: dict[str, str] = {}
    for edit in metadata.get(USER_EDITS_KEY) or []:
        if not isinstance(edit, dict):
            continue
        path, at = edit.get("path"), edit.get("at")
        if isinstance(path, str) and isinstance(at, str) and at > seen:
            latest[path] = max(at, latest.get(path, ""))
    return [{"path": path, "at": at} for path, at in sorted(latest.items(), key=lambda e: e[1])]


class GateNotReopenableError(ValueError):
    """Only an approved gate can be reopened."""

    def __init__(self, gate_key: str, status: str) -> None:
        self.gate_key = gate_key
        self.status = status
        super().__init__(f"{gate_key} is {status}, not approved; there is nothing to reopen")


def reopen_gate(
    db: Session,
    session: WizardSession,
    gate_key: str,
    *,
    reason: str = "",
    by: str = "user",
) -> WizardSession:
    """Take back the approval of ``gate_key`` and of every gate after it.

    An approval was final: a user who asked in the chat for another field after
    Gate 3 got "ok" from the agent and changed files, while every gate stayed
    approved, the step stayed where it was and the package the session offered
    was the old one. The agent, asked to reopen a gate, could only answer "if
    the panel has a way to reopen it, do that" - it had none.

    Reopening puts the session back on the gate's step with that gate and the
    later ones pending, so the change is reviewed and approved the way the
    first version was. A run that passed before tested the old solution, so
    unless only the handover is reopened it no longer opens Gate 3 or the
    deployable package. ``by`` is "user" (the panel), "agent" (its tool) or
    "change" (a chat turn changed what was approved; see the sessions router).
    """
    if gate_key not in GATE_KEYS:
        raise ValueError(f"unknown gate: {gate_key!r}")
    lock_fresh(db, session)
    status = session.gate_statuses.get(gate_key, "pending")
    if status != "approved":
        db.commit()  # releases the row
        raise GateNotReopenableError(gate_key, status)
    index = GATE_KEYS.index(gate_key)
    gates = {**default_gate_statuses(), **session.gate_statuses}
    # For the trace: the gates whose status this changes, with what they were.
    taken_back = {
        key: (gates[key], "pending") for key in GATE_KEYS[index:] if gates[key] != "pending"
    }
    for key in GATE_KEYS[index:]:
        gates[key] = "pending"
    session.gate_statuses = gates
    # Onto the reopened gate, or onto an earlier one that is not approved (only
    # a direct PATCH leaves one behind): never onto a step past a pending gate.
    earlier_open = [key for key in GATE_KEYS[:index] if gates.get(key) != "approved"]
    session.step = GATE_KEY_TO_STEP[earlier_open[0] if earlier_open else gate_key]
    metadata = dict(session.session_metadata)
    metadata["status"] = "active"
    metadata["status"] = _session_status(session.step, metadata)
    metadata[REOPENED_KEY] = {
        "gate": gate_key,
        "by": by,
        "reason": reason.strip()[:500],
        "at": datetime.now(UTC).isoformat(),
    }
    metadata[REPLAY_KEY] = True
    if gate_key != GATE_KEYS[-1]:
        metadata["last_successful_run"] = None
        # The digests and the inputs go with the runs they describe; only
        # where one was kept.
        for key in (RUN_PACKAGE_KEY, SUCCESSFUL_RUN_PACKAGE_KEY, RUN_INPUTS_KEY):
            if key in metadata:
                metadata[key] = None
        # A run still going tests the solution as it was: when it ends it is
        # no longer the session's latest, and is not recorded as its proof. It
        # is also remembered by name: the note of the reopening goes when the
        # gate is approved again, which can happen before that run ends.
        if metadata.get("latest_run"):
            voided = [r for r in metadata.get(VOIDED_RUNS_KEY) or [] if isinstance(r, str)]
            metadata[VOIDED_RUNS_KEY] = [*voided, metadata["latest_run"]][-20:]
        metadata["latest_run"] = None
        # Kept again when Gate 3 is next approved.
        metadata.pop(APPROVED_CONTENT_KEY, None)
    session.session_metadata = metadata
    session.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(session)
    try:
        telemetry.record_gates_reopened(session.id, taken_back, by, session.active_version)
    except Exception:  # noqa: BLE001 - the gate is reopened; a span must not undo that
        logger.warning("could not record the reopened gates on a span", exc_info=True)
    return session


def append_messages(
    db: Session,
    session: WizardSession,
    user_content: str,
    assistant_content: str,
    *,
    stopped: dict | None = None,
    from_client: bool = False,
) -> WizardSession:
    """Store one exchange. ``stopped`` marks a reply the user stopped.

    ``from_client``: the reply was written by a caller of the API, not by the
    agent. It is marked so (``fromClient``), and a restored transcript gives it
    to the agent as material, not as its own words (``restore_context_prompt``).

    Its ``note`` is the short line the stored text ends with ("(Pysäytetty)"),
    so a reader that does not know the flag still sees that the reply is not
    whole, and ``tool`` the kind of tool call that was running, if one was.
    """
    lock_fresh(db, session)
    metadata = dict(session.session_metadata)
    messages = list(metadata.get("messages") or [])
    ts = datetime.now(UTC).isoformat()
    messages.append(
        {
            "id": f"msg_{uuid.uuid4().hex[:8]}",
            "role": "user",
            "content": user_content,
            "createdAt": ts,
        }
    )
    reply = {
        "id": f"msg_{uuid.uuid4().hex[:8]}",
        "role": "assistant",
        "content": assistant_content,
        "createdAt": ts,
    }
    if from_client:
        reply["fromClient"] = True
    if stopped is not None:
        reply["stopped"] = True
        reply["stoppedNote"] = stopped.get("note") or ""
        if stopped.get("tool"):
            reply["stoppedDuring"] = stopped["tool"]
    messages.append(reply)
    metadata["messages"] = messages
    session.session_metadata = metadata
    session.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(session)
    return session


def append_to_last_reply(db: Session, session: WizardSession, text: str) -> WizardSession:
    """Add ``text`` as a paragraph of its own to the latest stored reply.

    For a line the server adds after the reply was stored (a usage notice), so a
    reload shows what the chat showed. Nothing is done without a stored reply.
    """
    lock_fresh(db, session)
    metadata = dict(session.session_metadata)
    messages = list(metadata.get("messages") or [])
    if not messages or messages[-1].get("role") != "assistant":
        db.commit()
        return session
    last = dict(messages[-1])
    last["content"] = f"{last.get('content') or ''}\n\n{text}".lstrip()
    messages[-1] = last
    metadata["messages"] = messages
    session.session_metadata = metadata
    db.commit()
    db.refresh(session)
    return session


def session_response(session: WizardSession) -> dict:
    return _to_response(session)


def poc_dir(output_dir: str) -> str | None:
    """Resolve the session's generated PoC folder (``<output_dir>/poc``), guarding
    against path escapes. Returns None if output_dir is unset or the resolved poc
    path would fall outside it."""
    if not output_dir:
        return None
    base = os.path.realpath(output_dir)
    poc = os.path.realpath(os.path.join(base, "poc"))
    if poc != base and not poc.startswith(base + os.sep):
        return None
    return poc


#: What the package digest covers. 3: every file of the package but its
#: README files (``poc_service._in_version``); 2: every Python file and every
#: file in ``schemas/``, and the prompts; 1: a fixed list and the prompts. A
#: package approved under another scheme is not comparable with today's digest.
PACKAGE_DIGEST_SCHEME = 3


def approved_content(session) -> dict[str, str | int] | None:
    """Digests of the solution and of the package as they are now, or None without a draft."""

    solution = artifact_sync.solution_digest(artifact_sync.read_draft_blueprint(session.output_dir))
    if solution is None:
        return None
    poc = poc_dir(session.output_dir)
    package = approved_package_digest(poc) if poc and os.path.isdir(poc) else ""
    return {"solution": solution, "package": package, "package_scheme": PACKAGE_DIGEST_SCHEME}


def approved_package_digest(poc: str) -> str:
    """The package as approved and tested: every file of it but its README files.

    ``package_version`` covers the code, the settings, the schema, the
    extraction instructions under ``prompts/`` and the data files the run
    reads, so a change to any of them after a test run or Gate 3 is a change
    to what was tested and accepted.
    """
    from wizard_api.services import poc_service

    return hashlib.sha256(poc_service.package_version(poc).encode()).hexdigest()[:16]


def reopen_if_approved_content_changed(db: Session, session) -> bool:
    """After a chat turn or an edit: reopen the gate whose approved content it changed.

    Once Gate 3 is approved the solution and its package are what the user
    accepted. Asked in the chat for another field after that, the agent
    changed its files and said "ok", and every gate stayed approved: the
    approvals then covered a solution nobody had reviewed, and the deployable
    package was offered on a test run of the old one. The agent has a tool to
    reopen a gate and is told to use it, but an approval must not depend on
    that, so the server compares what is on disk with what was approved.

    A changed solution (fields, steps, components, participants) reopens Gate
    2; a changed package alone reopens Gate 3. Before Gate 3 is approved
    nothing is compared: refining the PoC is what that gate's loop is for
    (#96). Best-effort, like the rest of the sync. True when a gate was reopened.
    """
    if session.gate_statuses.get("gate_3") != "approved":
        return False
    now = approved_content(session)
    if now is None:
        return False
    approved = session.session_metadata.get(APPROVED_CONTENT_KEY)
    if not isinstance(approved, dict):
        # A session approved before this was kept: start from what is there now.
        update_session(db, session, SessionUpdate(metadata={APPROVED_CONTENT_KEY: now}))
        return False
    if approved.get("solution") != now["solution"]:
        gate_key = "gate_2"
    elif approved.get("package_scheme") != now["package_scheme"]:
        # Approved under a digest that covered fewer files: it differs from
        # today's for a package nobody changed. Start from the package as it is,
        # as for a session approved before this was kept.
        update_session(db, session, SessionUpdate(metadata={APPROVED_CONTENT_KEY: now}))
        return False
    elif approved.get("package") != now["package"]:
        gate_key = "gate_3"
    else:
        return False
    try:
        reopen_gate(db, session, gate_key, by="change")
    except GateNotReopenableError:
        return False
    logger.info("session %s: %s reopened, its approved content changed", session.id, gate_key)
    return True
