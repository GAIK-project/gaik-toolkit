"""The page server's run inputs: a next run on the files of an earlier one (a next
question asked of the same documents), and a preview of the uploaded document."""

from __future__ import annotations

import json

import pytest
from test_package_test_page import Page, _scaffold, takes_several  # noqa: E402

#: Stands in for the entrypoint: echoes what the run was given.
FAKE_ECHO_RUN_POC = """\
import json
from pathlib import Path

here = Path(__file__).parent
sample = here / "sample_input"
out = here / "output"
out.mkdir(exist_ok=True)
names = sorted(p.name for p in sample.iterdir() if p.is_file())
(out / "echo.json").write_text(json.dumps({"seen": names}), encoding="utf-8")
"""


@pytest.fixture
def page(tmp_path):
    served = Page(_scaffold(tmp_path))
    (served.poc / "run_poc.py").write_text(FAKE_ECHO_RUN_POC, encoding="utf-8")
    yield served
    served.close()


def _seen(page: Page, answer: dict) -> list[str]:
    url = next(o["url"] for o in answer["outputs"] if o["name"] == "echo.json")
    status, _, body = page.request("GET", url)
    assert status == 200
    return json.loads(body)["seen"]


def test_again_runs_on_the_files_of_an_earlier_run(page):
    _, first = page.run(files=[("a.pdf", b"%PDF-1")])

    status, second = page.run(again=first["run_id"], text="next question")

    assert status == 200 and second["ok"] is True
    assert _seen(page, second) == [".uploaded", "a.pdf", "input.txt"]


def test_again_with_an_unknown_run_is_refused(page):
    status, answer = page.run(again="0123456789abcdef")
    assert status == 404
    assert answer["error"]["code"] == "unknown_run"


def test_again_does_not_bring_the_last_text_along(page):
    _, first = page.run(files=[("a.pdf", b"%PDF-1")], text="first question")
    _, second = page.run(again=first["run_id"])
    assert _seen(page, second) == [".uploaded", "a.pdf"]


def test_the_answer_names_the_inputs_that_can_be_previewed(page):
    _, answer = page.run(files=[("a.pdf", b"%PDF-1")], text="a note")
    assert answer["inputs"] == [
        {"name": "a.pdf", "url": f"/api/runs/{answer['run_id']}/inputs/a.pdf"}
    ]


@pytest.mark.parametrize("other", ["z.pdf", "z.docx"])
def test_multiple_documents_do_not_preview_an_unmatched_original(page, other):
    # Output order need not match upload order. A Word file must count too,
    # even though it cannot itself be previewed.
    (page.poc / "run_poc.py").write_text(
        "from pathlib import Path\n"
        "import json\n"
        "Path('output/a_result.json').write_text(json.dumps({'invoice': 'a'}))\n",
        encoding="utf-8",
    )
    takes_several(page)

    status, answer = page.run(files=[(other, b"other document"), ("a.pdf", b"%PDF-a")])

    assert status == 200 and answer["ok"]
    assert answer["result"] == {"invoice": "a"}
    assert answer["inputs"] == []


@pytest.mark.parametrize(
    "name", ["config.yaml", "..%2Fapp.py", "%2E%2E/app.py", "input.txt", "b.pdf", ".uploaded"]
)
def test_the_input_route_serves_only_that_runs_uploads(page, name):
    _, first = page.run(files=[("a.pdf", b"%PDF-1")], text="a note")
    page.run(files=[("b.pdf", b"%PDF-2")])

    assert page.request("GET", f"/api/runs/{first['run_id']}/inputs/a.pdf")[0] == 200
    assert page.request("GET", f"/api/runs/{first['run_id']}/inputs/{name}")[0] == 404


def test_an_input_is_served_inline_with_a_policy_that_runs_nothing(page):
    takes_several(page)
    _, answer = page.run(files=[("a.pdf", b"%PDF-1"), ("scan.png", b"\x89PNG")])

    status, headers, body = page.request("GET", f"/api/runs/{answer['run_id']}/inputs/a.pdf")
    assert status == 200 and body == b"%PDF-1"
    assert headers["Content-Type"] == "application/pdf"
    assert headers["Content-Disposition"].startswith("inline")
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    assert "frame-ancestors 'self'" in headers["Content-Security-Policy"]

    status, headers, _ = page.request("GET", f"/api/runs/{answer['run_id']}/inputs/scan.png")
    assert status == 200
    assert headers["Content-Type"] == "image/png"
    assert "sandbox" in headers["Content-Security-Policy"]


def test_the_page_policy_allows_frames_from_itself_only(page):
    _, headers, _ = page.request("GET", "/")
    assert "frame-src 'self'" in headers["Content-Security-Policy"]


def test_a_next_question_on_the_same_documents_needs_no_upload(tmp_path):
    # Review finding 2: "again" with a question was refused as having no documents.
    from solution_wizard.blueprint import Blueprint
    from test_package_test_page import EXAMPLES

    served = Page(
        _scaffold(tmp_path, Blueprint.from_file(EXAMPLES / "rag_workflow_blueprint.json"))
    )
    (served.poc / "run_poc.py").write_text(FAKE_ECHO_RUN_POC, encoding="utf-8")
    try:
        status, first = served.run(files=[("a.pdf", b"%PDF-1")], question="first?")
        assert status == 200, first
        status, second = served.run(again=first["run_id"], question="second?")
        assert status == 200, second
        assert _seen(served, second) == [".uploaded", "a.pdf", "question.txt"]
    finally:
        served.close()


def test_a_question_without_documents_runs_when_the_solution_takes_none(tmp_path):
    # Review finding 3: a text-only solution shown as questions and answers.
    from test_package_test_page import _hybrid_blueprint, _with_page

    bp = _hybrid_blueprint()
    bp.technical_spec["input_types"] = ["text"]
    served = Page(_scaffold(tmp_path, _with_page(bp, view="access")))
    (served.poc / "run_poc.py").write_text(FAKE_ECHO_RUN_POC, encoding="utf-8")
    try:
        status, answer = served.run(question="How many orders last week?")
        assert status == 200, answer
        assert _seen(served, answer) == [".uploaded", "question.txt"]
    finally:
        served.close()


def test_an_output_file_in_a_folder_named_inputs_still_downloads(page):
    # Review finding 5: the preview route took every path with "/inputs/" in it.
    page.server.solution.package_dir.joinpath("run_poc.py").write_text(
        FAKE_ECHO_RUN_POC
        + "(out / 'inputs').mkdir(exist_ok=True)\n"
        + "(out / 'inputs' / 'a.json').write_text('{}', encoding='utf-8')\n",
        encoding="utf-8",
    )
    _, answer = page.run(files=[("a.pdf", b"%PDF-1")])
    status, _, body = page.request("GET", f"/api/runs/{answer['run_id']}/files/inputs/a.json")
    assert status == 200 and body == b"{}"


def test_the_page_has_no_state_to_reset(page):
    status, _, _ = page.request("POST", "/api/state/reset", body=b"")
    assert status == 404
