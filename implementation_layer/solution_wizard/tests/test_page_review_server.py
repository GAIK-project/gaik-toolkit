"""The page server's review support: state kept while the page runs, decisions bound
to the decision they answer, and a preview of the uploaded document."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from test_package_test_page import Page, _scaffold  # noqa: E402

DECISION_ID = "dec_3f9a1c0b7e2d4a51"

#: Stands in for a review workflow's entrypoint: counts its runs in the state folder,
#: stops at a pending decision until sample_input/decisions.json answers it, and
#: echoes what it saw.
FAKE_REVIEW_RUN_POC = """\
import json, os, time
from pathlib import Path

here = Path(__file__).parent
sample = here / "sample_input"
out = here / "output"
out.mkdir(exist_ok=True)
state = Path(os.environ.get("POC_STATE_DIR") or here / "state")
state.mkdir(exist_ok=True)
names = sorted(p.name for p in sample.iterdir() if p.is_file())
if "slow.pdf" in names:
    time.sleep(3)
marker = state / "runs.txt"
before = marker.read_text(encoding="utf-8") if marker.exists() else ""
marker.write_text(before + "x", encoding="utf-8")
echo = {"state_dir": str(state), "state_was_empty": before == "", "seen": names}
decisions = sample / "decisions.json"
if decisions.exists():
    echo["decisions"] = json.loads(decisions.read_text(encoding="utf-8"))
    (out / "status.json").write_text(json.dumps({"status": "completed"}), encoding="utf-8")
else:
    pending = os.environ.get("POC_TEST_PENDING") or json.dumps({
        "decision_id": "dec_3f9a1c0b7e2d4a51",
        "item": "a.pdf",
        "case_id": "CASE-1",
        "status": "on_hold_missing_information",
        "missing_fields": ["due_date"],
        "questions": [{
            "id": "clarify",
            "question": "Ask the supplier for the due date?",
            "answer_key": "confirm_clarification_request",
            "kind": "confirm",
        }],
    })
    (out / "a_pending_decision.json").write_text(pending, encoding="utf-8")
(out / "echo.json").write_text(json.dumps(echo), encoding="utf-8")
"""


@pytest.fixture
def review_page(tmp_path):
    served = Page(_scaffold(tmp_path))
    (served.poc / "run_poc.py").write_text(FAKE_REVIEW_RUN_POC, encoding="utf-8")
    yield served
    served.close()


def _output(page: Page, answer: dict, name: str) -> dict:
    url = next(o["url"] for o in answer["outputs"] if o["name"] == name)
    status, _, body = page.request("GET", url)
    assert status == 200
    return json.loads(body)


def _decision(**changes) -> str:
    decision = {
        "decision_id": DECISION_ID,
        "item": "a.pdf",
        "case_id": "CASE-1",
        "answers": {"confirm_clarification_request": True},
    }
    decision.update(changes)
    return json.dumps(decision)


def test_state_starts_empty_and_the_answer_says_it_is_kept(review_page):
    status, first = review_page.run(files=[("a.pdf", b"%PDF-1")])
    assert status == 200 and first["ok"] is True
    assert first["state_kept"] is True
    echo = _output(review_page, first, "echo.json")
    assert echo["state_was_empty"] is True
    assert Path(echo["state_dir"]) == review_page.server.solution.state_dir

    _, second = review_page.run(files=[("b.pdf", b"%PDF-2")])
    assert _output(review_page, second, "echo.json")["state_was_empty"] is False


def test_a_pending_decision_is_returned_in_the_answer(review_page):
    _, answer = review_page.run(files=[("a.pdf", b"%PDF-1")])
    (pending,) = answer["pending"]
    assert pending["decision_id"] == DECISION_ID
    assert pending["item"] == "a.pdf"
    assert pending["missing_fields"] == ["due_date"]
    assert pending["questions"][0]["kind"] == "confirm"
    assert pending["questions"][0]["answer_key"] == "confirm_clarification_request"


def test_a_pending_file_with_extra_keys_is_cut_to_the_contract(review_page, monkeypatch):
    monkeypatch.setenv(
        "POC_TEST_PENDING",
        json.dumps(
            {
                "decision_id": DECISION_ID,
                "item": "a.pdf",
                "case_id": "CASE-1",
                "status": "pending_review",
                "script": "<script>alert(1)</script>",
                "questions": [
                    {
                        "id": "q",
                        "question": "Duplicate?",
                        "answer_key": "duplicate",
                        "kind": "choice",
                        "answers": ["confirmed", "not_duplicate"],
                        "onclick": "x",
                    }
                ],
            }
        ),
    )
    _, answer = review_page.run(files=[("a.pdf", b"%PDF-1")])
    (pending,) = answer["pending"]
    assert "script" not in pending
    assert "onclick" not in pending["questions"][0]
    assert pending["questions"][0]["answers"] == ["confirmed", "not_duplicate"]


@pytest.mark.parametrize(
    "pending",
    [
        {"decision_id": "../x", "item": "a.pdf", "case_id": "C", "questions": []},
        {"item": "a.pdf", "case_id": "C", "questions": []},
        {"decision_id": DECISION_ID, "item": "a.pdf", "case_id": "C", "questions": "no"},
        ["not", "an", "object"],
    ],
)
def test_a_pending_decision_without_a_valid_shape_is_dropped(review_page, monkeypatch, pending):
    monkeypatch.setenv("POC_TEST_PENDING", json.dumps(pending))
    _, answer = review_page.run(files=[("a.pdf", b"%PDF-1")])
    assert answer["ok"] is True
    assert answer["pending"] == []


def test_a_question_of_an_unknown_kind_is_dropped(review_page, monkeypatch):
    monkeypatch.setenv(
        "POC_TEST_PENDING",
        json.dumps(
            {
                "decision_id": DECISION_ID,
                "item": "a.pdf",
                "case_id": "C",
                "questions": [
                    {"id": "a", "question": "?", "answer_key": "k", "kind": "html"},
                    {"id": "b", "question": "?", "answer_key": "k", "kind": "text"},
                ],
            }
        ),
    )
    _, answer = review_page.run(files=[("a.pdf", b"%PDF-1")])
    assert [q["id"] for q in answer["pending"][0]["questions"]] == ["b"]


def test_decisions_carry_the_decision_id_they_answer(review_page):
    _, first = review_page.run(files=[("a.pdf", b"%PDF-1")])

    status, second = review_page.run(again=first["run_id"], decisions=_decision())

    assert status == 200 and second["ok"] is True
    echo = _output(review_page, second, "echo.json")
    assert echo["decisions"] == json.loads(_decision())
    # The document came along from the first run without being sent again.
    assert "a.pdf" in echo["seen"]
    assert "decisions.json" in echo["seen"]
    assert second["pending"] == []


def test_a_decision_needs_a_run_to_answer(review_page):
    status, answer = review_page.run(decisions=_decision())
    assert status == 400
    assert answer["error"]["code"] == "no_input"


@pytest.mark.parametrize(
    ("decisions", "code"),
    [
        ("[1]", "bad_decisions"),
        ("{not json", "bad_decisions"),
        (_decision(decision_id="../x"), "bad_decisions"),
        (_decision(answers="yes"), "bad_decisions"),
        (_decision(item=5), "bad_decisions"),
    ],
)
def test_bad_decisions_are_refused(review_page, decisions, code):
    _, first = review_page.run(files=[("a.pdf", b"%PDF-1")])
    status, answer = review_page.run(again=first["run_id"], decisions=decisions)
    assert status == 400
    assert answer["error"]["code"] == code


def test_a_decision_over_the_text_limit_is_refused(review_page):
    _, first = review_page.run(files=[("a.pdf", b"%PDF-1")])
    huge = _decision(answers={"note": "x" * 20_001})
    status, answer = review_page.run(again=first["run_id"], decisions=huge)
    assert status == 413


def test_again_with_an_unknown_run_is_refused(review_page):
    status, answer = review_page.run(again="0123456789abcdef")
    assert status == 404
    assert answer["error"]["code"] == "unknown_run"


def test_again_does_not_bring_the_last_question_along(review_page):
    _, first = review_page.run(files=[("a.pdf", b"%PDF-1")], text="first question")
    _, second = review_page.run(again=first["run_id"])
    assert _output(review_page, second, "echo.json")["seen"] == [".uploaded", "a.pdf"]


def test_the_state_reset_empties_the_folder(review_page):
    review_page.run(files=[("a.pdf", b"%PDF-1")])
    state = review_page.server.solution.state_dir
    assert any(state.iterdir())

    status, _, body = review_page.request("POST", "/api/state/reset", body=b"")

    assert status == 200
    assert json.loads(body) == {"ok": True}
    assert state.is_dir() and not any(state.iterdir())


def test_the_state_reset_waits_for_a_running_run(review_page):
    thread = threading.Thread(target=lambda: review_page.run(files=[("slow.pdf", b"%PDF")]))
    thread.start()
    deadline = time.monotonic() + 20
    while not review_page.get_json("/api/status")[1]["busy"]:
        assert time.monotonic() < deadline, "the run never started"
        time.sleep(0.05)

    status, _, body = review_page.request("POST", "/api/state/reset", body=b"")
    thread.join(timeout=60)

    assert status == 409
    assert json.loads(body)["error"]["code"] == "busy"


def test_the_state_reset_is_refused_from_another_site(review_page):
    status, _, _ = review_page.request(
        "POST", "/api/state/reset", body=b"", headers={"Origin": "http://evil.example"}
    )
    assert status == 403


def test_the_answer_names_the_inputs_that_can_be_previewed(review_page):
    _, answer = review_page.run(files=[("a.pdf", b"%PDF-1")], text="a note")
    assert answer["inputs"] == [
        {"name": "a.pdf", "url": f"/api/runs/{answer['run_id']}/inputs/a.pdf"}
    ]


@pytest.mark.parametrize(
    "name", ["config.yaml", "..%2Fapp.py", "%2E%2E/app.py", "input.txt", "b.pdf", ".uploaded"]
)
def test_the_input_route_serves_only_that_runs_uploads(review_page, name):
    _, first = review_page.run(files=[("a.pdf", b"%PDF-1")], text="a note")
    review_page.run(files=[("b.pdf", b"%PDF-2")])

    assert review_page.request("GET", f"/api/runs/{first['run_id']}/inputs/a.pdf")[0] == 200
    assert review_page.request("GET", f"/api/runs/{first['run_id']}/inputs/{name}")[0] == 404


def test_an_input_is_served_inline_with_a_policy_that_runs_nothing(review_page):
    _, answer = review_page.run(files=[("a.pdf", b"%PDF-1"), ("scan.png", b"\x89PNG")])

    status, headers, body = review_page.request("GET", f"/api/runs/{answer['run_id']}/inputs/a.pdf")
    assert status == 200 and body == b"%PDF-1"
    assert headers["Content-Type"] == "application/pdf"
    assert headers["Content-Disposition"].startswith("inline")
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    assert "frame-ancestors 'self'" in headers["Content-Security-Policy"]

    status, headers, _ = review_page.request("GET", f"/api/runs/{answer['run_id']}/inputs/scan.png")
    assert status == 200
    assert headers["Content-Type"] == "image/png"
    assert "sandbox" in headers["Content-Security-Policy"]


def test_the_page_policy_allows_frames_from_itself_only(review_page):
    _, headers, _ = review_page.request("GET", "/")
    assert "frame-src 'self'" in headers["Content-Security-Policy"]


def test_the_state_goes_when_the_page_stops(tmp_path):
    served = Page(_scaffold(tmp_path))
    state = served.server.solution.state_dir
    (state / "case.json").write_text("{}", encoding="utf-8")
    served.close()
    assert not state.exists()
