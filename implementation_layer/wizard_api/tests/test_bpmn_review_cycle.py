"""The automatic BPMN review cycle the host enforces: one review, at most one batch of
corrections, one verification, then stop. Retries do not reset it; a new cycle needs a
later user turn and a workflow that changed since the last verification."""

from __future__ import annotations

import json

import pytest
from wizard_api.services import bpmn_review
from wizard_api.services.bpmn_review import REVIEW, VERIFY, next_state


def _allowed(state, purpose, turn, digest, turn_digest=""):
    new, refusal = next_state(state, purpose, turn, digest, turn_digest)
    assert refusal is None, refusal
    return new


def _refused(state, purpose, turn, digest, turn_digest="") -> str:
    new, refusal = next_state(state, purpose, turn, digest, turn_digest)
    assert refusal, f"expected a refusal, got {new}"
    assert new == state  # a refusal never changes the stored state
    return refusal


def test_a_first_review_opens_cycle_one():
    state = _allowed(None, REVIEW, "t1", "d1")
    assert state["cycle"] == 1
    assert state["stage"] == "reviewed"
    assert state["review_digest"] == "d1"


def test_review_then_one_verification_then_stop():
    state = _allowed(None, REVIEW, "t1", "d1")
    state = _allowed(state, VERIFY, "t1", "d2")
    assert state["stage"] == "verified"
    assert state["verified_digest"] == "d2"
    # No further automatic round in the same turn, whatever changed.
    assert "finished" in _refused(state, REVIEW, "t1", "d3")
    assert "finished" in _refused(state, VERIFY, "t1", "d3")


def test_verify_needs_a_review_first():
    assert "review" in _refused(None, VERIFY, "t1", "d1")


def test_a_retry_of_the_same_review_returns_it_without_a_new_round():
    state = _allowed(None, REVIEW, "t1", "d1")
    again = _allowed(state, REVIEW, "t1", "d1")
    assert again == state


def test_a_second_review_after_corrections_is_refused_in_favour_of_verify():
    state = _allowed(None, REVIEW, "t1", "d1")
    refusal = _refused(state, REVIEW, "t1", "d2")
    assert "verify" in refusal


def test_a_retried_verification_does_not_open_another_round():
    state = _allowed(None, REVIEW, "t1", "d1")
    state = _allowed(state, VERIFY, "t1", "d2")
    _refused(state, VERIFY, "t1", "d2")
    _refused(state, REVIEW, "t1", "d2")


def test_a_later_turn_with_a_changed_workflow_opens_a_new_cycle():
    state = _allowed(None, REVIEW, "t1", "d1")
    state = _allowed(state, VERIFY, "t1", "d2")
    state = _allowed(state, REVIEW, "t2", "d3")
    assert state["cycle"] == 2
    assert state["stage"] == "reviewed"


def test_a_later_turn_without_a_change_opens_no_new_cycle():
    state = _allowed(None, REVIEW, "t1", "d1")
    state = _allowed(state, VERIFY, "t1", "d2")
    state = bpmn_review.turn_finished(state, "t1")
    assert "same as in the last automatic review" in _refused(state, REVIEW, "t2", "d2")


def test_a_review_stored_before_turn_ends_were_recorded_counts_as_finished():
    """A state from before the "finished" key opens no extra rounds after the upgrade."""
    state = _allowed(None, REVIEW, "t1", "d1")
    state = _allowed(state, VERIFY, "t1", "d2")
    state = {k: v for k, v in state.items() if k not in ("finished", "resumed")}
    assert "same as in the last automatic review" in _refused(state, REVIEW, "t2", "d2")


def test_a_change_corrected_before_the_first_call_still_opens_a_new_cycle():
    # The turn found the workflow broken (d9); the agent restored the reviewed d1
    # before it called the tool.
    state = _allowed(None, REVIEW, "t1", "d1")
    state = _allowed(state, REVIEW, "t2", "d1", "d9")
    assert state["cycle"] == 2


def test_an_unchanged_workflow_at_the_start_and_now_opens_no_new_cycle():
    state = _allowed(None, REVIEW, "t1", "d1")
    state = bpmn_review.turn_finished(state, "t1")
    refusal = _refused(state, REVIEW, "t2", "d1", "d1")
    assert "same as in the last automatic review" in refusal


def test_a_review_that_needed_no_correction_ends_its_cycle_at_the_next_turn():
    state = _allowed(None, REVIEW, "t1", "d1")
    # No corrections, so no verification; the user later asks for a change.
    state = _allowed(state, REVIEW, "t2", "d5")
    assert state["cycle"] == 2


# --- a snapshot handed out is not a finished review ----------------------------


def test_a_snapshot_handed_out_is_not_a_finished_review_until_its_turn_ends_whole():
    state = _allowed(None, REVIEW, "t1", "d1")
    assert state["finished"] is False
    # Another turn, or no turn, cannot finish it.
    assert bpmn_review.turn_finished(state, "t2") == state
    assert bpmn_review.turn_finished(state, "") == state
    assert bpmn_review.turn_finished(None, "t1") is None
    done = bpmn_review.turn_finished(state, "t1")
    assert done == {**state, "finished": True}
    assert "already checked" in _refused(done, REVIEW, "t2", "d1")


@pytest.mark.parametrize("verified", [False, True])
def test_after_an_interrupted_turn_the_next_one_may_review_the_same_workflow(verified):
    # t1 took the snapshot (and maybe verified) but was stopped or hit a limit.
    state = _allowed(None, REVIEW, "t1", "d1")
    if verified:
        state = _allowed(state, VERIFY, "t1", "d1")
    again, refusal = next_state(state, REVIEW, "t2", "d1", "d1")
    assert refusal is None
    assert again["cycle"] == 2
    assert again["stage"] == "reviewed"
    assert again["turn"] == "t2"
    assert again["finished"] is False


def test_reviews_after_interrupted_turns_are_bounded():
    state = _allowed(None, REVIEW, "t1", "d1")
    for n in range(bpmn_review.MAX_RESUMED_REVIEWS):
        state = _allowed(state, REVIEW, f"r{n}", "d1", "d1")
        assert state["resumed"] == n + 1
    refusal = _refused(state, REVIEW, "last", "d1", "d1")
    assert "interrupted" in refusal
    assert "already checked" not in refusal
    assert "Do not say that it was reviewed" in refusal


def test_a_resumed_review_that_finishes_ends_the_recovery():
    state = _allowed(None, REVIEW, "t1", "d1")
    state = _allowed(state, REVIEW, "t2", "d1", "d1")
    state = bpmn_review.turn_finished(state, "t2")
    assert "already checked" in _refused(state, REVIEW, "t3", "d1", "d1")


def test_a_changed_workflow_starts_the_count_of_resumed_reviews_again():
    state = _allowed(None, REVIEW, "t1", "d1")
    for n in range(bpmn_review.MAX_RESUMED_REVIEWS):
        state = _allowed(state, REVIEW, f"r{n}", "d1", "d1")
    state = _allowed(state, REVIEW, "t9", "d2", "d2")
    assert state["resumed"] == 0
    state = _allowed(state, REVIEW, "t10", "d2", "d2")
    assert state["resumed"] == 1


def test_no_turn_means_no_new_cycle_can_be_told_apart():
    # Without a turn (no chat turn running) a finished cycle stays finished.
    state = _allowed(None, REVIEW, "", "d1")
    state = _allowed(state, VERIFY, "", "d2")
    _refused(state, REVIEW, "", "d3")


@pytest.mark.parametrize("purpose", ["", "approve", "REVIEW!", None, 3])
def test_an_unknown_purpose_is_refused(purpose):
    assert "review" in _refused(None, purpose, "t1", "d1")


def test_a_broken_stored_state_starts_a_clean_first_cycle():
    state = _allowed({"stage": "nonsense"}, REVIEW, "t1", "d1")
    assert state["cycle"] == 1


def test_the_digest_follows_the_content_not_the_key_order():
    a = bpmn_review.source_digest({"b": 1, "a": [1, 2]})
    b = bpmn_review.source_digest({"a": [1, 2], "b": 1})
    c = bpmn_review.source_digest({"a": [2, 1], "b": 1})
    assert a == b
    assert a != c
    assert len(a) == 32


_XML = (
    '<?xml version="1.0"?><bpmn:definitions><bpmn:process id="p"/>'
    '<bpmndi:BPMNDiagram id="d"><bpmndi:BPMNPlane id="pl"/></bpmndi:BPMNDiagram>'
    "</bpmn:definitions>"
)


def _body(text: str) -> dict:
    response = {"content": [{"type": "text", "text": text}]}
    assert (
        len(json.dumps(response, ensure_ascii=False).encode("utf-8"))
        <= bpmn_review.MAX_INLINE_BYTES
    )
    return json.loads(text.split("\n\n", 1)[1])


def test_the_snapshot_carries_the_process_without_its_coordinates():
    state = {"cycle": 1}
    body = _body(bpmn_review.render(REVIEW, state, "d1", _XML, {}, {"workflow": {}}))
    assert '<bpmn:process id="p"/>' in body["xml"]
    assert "BPMNDiagram" not in body["xml"]
    assert body["blueprint"] == {"workflow": {}}
    assert (body["purpose"], body["cycle"], body["digest"]) == (REVIEW, 1, "d1")


@pytest.mark.parametrize(
    "large_part", ["xml", "mapping", "blueprint", "combined", "unicode", "escaping"]
)
def test_an_oversized_snapshot_names_all_three_files(large_part):
    xml, mapping, blueprint = _XML, {}, {"workflow": {}}
    big = "x" * 45_000
    if large_part == "xml":
        xml += f"<!--{big}-->"
    elif large_part == "mapping":
        mapping = {"node": {"name": big}}
    elif large_part == "blueprint":
        blueprint = {"notes": big}
    elif large_part == "unicode":
        blueprint = {"notes": "\U0001f600" * 15_000}
    elif large_part == "escaping":
        blueprint = {"notes": '"' * 15_000}
    else:
        xml += f"<!--{big[:15_000]}-->"
        mapping = {"node": {"name": big[:15_000]}}
        blueprint = {"notes": big[:15_000]}
    files = {part: f"/out/ui_view/{part}" for part in ("xml", "mapping", "blueprint")}
    text = bpmn_review.render(VERIFY, {"cycle": 1}, "d2", xml, mapping, blueprint, files)
    body = _body(text)
    assert body["files"] == files
    assert not {"xml", "mapping", "blueprint"} & body.keys()
    assert body["digest"] == "d2"
    assert "Read" in text and "chunks" in text
    assert len(text.encode("utf-8")) <= bpmn_review.MAX_INLINE_BYTES < 50_000


def test_the_size_limit_includes_the_header():
    # The body alone fits; with the instructions it must use the files.
    blueprint = {"notes": "x" * 39_700}
    files = {part: f"/out/ui_view/{part}" for part in ("xml", "mapping", "blueprint")}
    text = bpmn_review.render(REVIEW, {"cycle": 1}, "d", _XML, {}, blueprint, files)
    assert _body(text)["files"] == files
    assert len(text.encode("utf-8")) <= bpmn_review.MAX_INLINE_BYTES


@pytest.mark.parametrize("files", [None, {}, {"blueprint": "/out/ui_view/blueprint.json"}])
def test_a_large_snapshot_without_all_written_files_is_refused(files):
    with pytest.raises(bpmn_review.SnapshotTooLargeError, match="review did not run"):
        bpmn_review.render(REVIEW, {"cycle": 1}, "d", _XML + "x" * 45_000, {}, {}, files)


def test_even_the_file_manifest_must_fit_the_limit():
    files = {part: "/" + "x" * 45_000 for part in ("xml", "mapping", "blueprint")}
    with pytest.raises(bpmn_review.SnapshotTooLargeError):
        bpmn_review.render(REVIEW, {"cycle": 1}, "d", _XML + "x" * 45_000, {}, {}, files)
