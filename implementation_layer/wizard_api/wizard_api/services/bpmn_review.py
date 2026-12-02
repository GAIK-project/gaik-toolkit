"""The agent's self-review of the workflow diagram, and the limit the host puts on it.

Before Gate 2 the agent reviews the diagram the server draws from the current
blueprint (the one the Workflow tab shows) for consequential process errors,
corrects the clear ones in the blueprint in one batch, and checks the result
once. The ``review_bpmn`` tool hands it a fresh snapshot for each of those two
looks: the BPMN XML, the element → blueprint mapping and the blueprint they were
drawn from, under one digest of that blueprint.

The limit is kept here, by the host, not by the agent's instructions: one
review, at most one verification after it, then the cycle is finished. A retry
of the same review returns the same snapshot without a new round, and neither a
retry nor a change to the files resets the count. A new cycle needs a later user
turn (the user asked for a change) and a workflow that changed since the last
snapshot. Nothing here approves a gate or changes the blueprint.

Handing out a snapshot is not a finished review: the cycle counts as done only
when the turn that took it ended with a whole reply (:func:`turn_finished`). A
turn the user stopped, one that ended at the turn or cost limit, and one that
ended with nothing said leave its cycle unfinished, and a later turn may take the
same workflow up again, at most :data:`MAX_RESUMED_REVIEWS` times in a row.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

#: The two purposes the tool takes.
REVIEW = "review"
VERIFY = "verify"
#: Where the session keeps the cycle (``session_metadata``).
STATE_KEY = "bpmn_review"

_REVIEWED = "reviewed"
_VERIFIED = "verified"

#: How many later turns in a row may review an unchanged workflow again after
#: the turn that took its snapshot ended before its reply was whole.
MAX_RESUMED_REVIEWS = 2


def source_digest(blueprint: Any) -> str:
    """A digest of the blueprint a snapshot was drawn from: key order does not count."""
    text = json.dumps(blueprint, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _valid(state: Any) -> dict[str, Any] | None:
    if not isinstance(state, dict) or state.get("stage") not in (_REVIEWED, _VERIFIED):
        return None
    if not isinstance(state.get("cycle"), int) or isinstance(state.get("cycle"), bool):
        return None
    return state


def _last_digest(state: dict[str, Any]) -> str:
    if state["stage"] == _VERIFIED:
        return str(state.get("verified_digest") or "")
    return str(state.get("review_digest") or "")


def next_state(
    state: Any, purpose: Any, turn_key: str, digest: str, turn_digest: str = ""
) -> tuple[Any, str | None]:
    """The cycle after a call with ``purpose`` in turn ``turn_key`` on a workflow
    with ``digest``, and None; or the stored ``state`` unchanged and the refusal
    the agent is told. ``turn_key`` is "" outside a chat turn, which never opens
    a new cycle. ``turn_digest`` is the workflow as the turn found it: a later
    turn opens a new cycle when it or ``digest`` differs from the last snapshot,
    so a change the agent has already corrected before its first call still
    counts as one."""
    if purpose not in (REVIEW, VERIFY):
        return state, 'purpose must be "review" or "verify".'
    current = _valid(state)
    if current is None:
        if purpose == VERIFY:
            return state, 'There is no review to verify: call it with purpose "review" first.'
        return _opened(1, turn_key, digest), None

    same_turn = current.get("turn", "") == turn_key
    if not same_turn and turn_key:
        # A later user turn: the last cycle is over, whatever stage it reached.
        if purpose == VERIFY:
            return state, (
                "The last review belongs to an earlier message, so there is nothing to "
                'verify now. Call it with purpose "review" if the workflow changed.'
            )
        last = _last_digest(current)
        if digest == last and turn_digest in ("", last):
            if current.get("finished", True) is False:
                # The turn that took the snapshot was stopped or hit a limit
                # before its reply was whole: the review may not have happened.
                resumed = int(current.get("resumed") or 0)
                if resumed < MAX_RESUMED_REVIEWS:
                    return _opened(current["cycle"] + 1, turn_key, digest, resumed + 1), None
                return state, (
                    "The automatic review of this workflow was interrupted before it was "
                    "finished, and no new review round is open for the same workflow. Do not "
                    "say that it was reviewed: tell the user the automatic review did not "
                    "complete and leave the decision to the user at Gate 2."
                )
            return state, (
                f"The workflow is the same as in the last automatic review (cycle "
                f"{current['cycle']}), which already checked it, so no new review round is "
                "open. The Workflow tab shows this workflow. Present what that review found "
                "and leave the decision to the user at Gate 2."
            )
        return _opened(current["cycle"] + 1, turn_key, digest), None

    if current["stage"] == _VERIFIED:
        return state, (
            "The automatic review of this workflow is finished: one review and one "
            "verification have been done. This limit is the server's, not a sign that the "
            "workflow or the Workflow tab is out of date. Do not correct the workflow further "
            "on your own. Tell the user in a few lines what was fixed and what is still open, "
            "and leave the decision at Gate 2."
        )
    # Reviewed in this turn.
    if purpose == REVIEW:
        if digest == current.get("review_digest"):
            return current, None  # the same review again: no new round
        return state, (
            "The review of this cycle was already done and the workflow has changed "
            'since: call it once with purpose "verify" to check your corrections.'
        )
    return {**current, "stage": _VERIFIED, "verified_digest": digest}, None


def _opened(cycle: int, turn_key: str, digest: str, resumed: int = 0) -> dict[str, Any]:
    return {
        "cycle": cycle,
        "stage": _REVIEWED,
        "turn": turn_key,
        "review_digest": digest,
        "finished": False,
        "resumed": resumed,
    }


def turn_finished(state: Any, turn_key: str) -> Any:
    """The cycle after turn ``turn_key`` ended with a whole reply: marked finished
    when that turn opened it, else ``state`` unchanged. Only then does a later turn
    on the same workflow hear that the review already checked it."""
    current = _valid(state)
    if current is None or not turn_key or current.get("turn") != turn_key:
        return state
    if current.get("finished") is True:
        return state
    return {**current, "finished": True}


_REVIEW_HEADER = (
    "Review snapshot, cycle {cycle}: the diagram the user sees, drawn now from the current "
    "blueprint, its element mapping and that blueprint, under digest {digest}. Review it as "
    "the Gate 2 instructions say, for consequential process errors only. Correct the clear "
    "errors in the blueprint, all in one batch; then call review_bpmn once with purpose "
    '"verify". If you correct nothing, do not call it again. You have no rendered image: '
    "do not claim anything about how the diagram looks."
)
_VERIFY_HEADER = (
    "Verification snapshot, cycle {cycle}, digest {digest}: drawn now from the blueprint "
    "after your corrections. Check only the findings of the review and any problem your "
    "corrections introduced. This was the last automatic round: make no further correction "
    "on your own. Tell the user briefly what was fixed and, if anything is still wrong or "
    "uncertain, say so plainly and do not present the workflow as ready; the decision stays "
    "with the user at Gate 2."
)


_DIAGRAM_INTERCHANGE = re.compile(r"\s*<bpmndi:BPMNDiagram\b.*?</bpmndi:BPMNDiagram>", re.S)

#: Keep the serialized text response below the CLI's 50,000-character spill
#: threshold, with room for protocol metadata. Count UTF-8 bytes and JSON escaping
#: too, rather than only the snapshot body. Larger snapshots use session files.
MAX_INLINE_BYTES = 40_000
_SNAPSHOT_PARTS = ("xml", "mapping", "blueprint")


class SnapshotTooLargeError(ValueError):
    """The complete snapshot cannot be delivered inline or through session files."""


def _fits_inline(text: str) -> bool:
    response = {"content": [{"type": "text", "text": text}]}
    return len(json.dumps(response, ensure_ascii=False).encode("utf-8")) <= MAX_INLINE_BYTES


def process_xml(xml: str) -> str:
    """The BPMN without its diagram interchange (shape and edge coordinates): the
    process is all a review reads, and the coordinates are half of the file."""
    return _DIAGRAM_INTERCHANGE.sub("", xml)


def render(
    purpose: str,
    state: dict[str, Any],
    digest: str,
    xml: str,
    mapping: dict[str, Any],
    blueprint: dict[str, Any],
    files: dict[str, str] | None = None,
) -> str:
    """What the tool returns: one header paragraph, a blank line, then the snapshot as
    JSON. Small snapshots include the process XML, mapping and blueprint. Larger
    ones name all three files written by this call, under the same digest. Never
    return an oversized response or point at files that could not be written."""
    header = (_VERIFY_HEADER if purpose == VERIFY else _REVIEW_HEADER).format(
        cycle=state.get("cycle"), digest=digest
    )
    snapshot: dict[str, Any] = {
        "purpose": purpose,
        "cycle": state.get("cycle"),
        "digest": digest,
        "xml": process_xml(xml),
        "mapping": mapping,
        "blueprint": blueprint,
    }
    body = json.dumps(snapshot, ensure_ascii=False, default=str)
    text = f"{header}\n\n{body}"
    if _fits_inline(text):
        return text
    if files and all(isinstance(files.get(part), str) and files[part] for part in _SNAPSHOT_PARTS):
        manifest = {
            "purpose": purpose,
            "cycle": state.get("cycle"),
            "digest": digest,
            "files": {part: files[part] for part in _SNAPSHOT_PARTS},
        }
        header += (
            " The complete snapshot is in the three session files below, written by this "
            "call. Read all three with the Read tool, using offset/limit chunks until each "
            "file is complete. Do not review a truncated read or claim the review completed "
            "if you could not read the entire snapshot."
        )
        text = f"{header}\n\n{json.dumps(manifest, ensure_ascii=False)}"
        if _fits_inline(text):
            return text
    raise SnapshotTooLargeError(
        "The complete diagram snapshot is too large to return and its session files "
        "could not be made available within the response limit. The automatic review "
        "did not run; tell the user, and do not claim the workflow was checked."
    )
