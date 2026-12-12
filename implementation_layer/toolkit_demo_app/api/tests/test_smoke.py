"""The live smoke test's runner, checked without a model.

The checks themselves call a real model and run with ``python -m api.smoke``. These
tests keep the runner honest: every check is registered, a failure fails the run, a
retry is visible, and an unexpected error does not leak its message. The newer checks'
own logic (skips, cleanup, what counts as an answer) runs against a fake API, and the
start-up run against a fake server and a fake GAIK ops.
"""

import base64
import inspect
import json
from pathlib import Path

import httpx
import pytest
from api import smoke
from api.main import app
from fastapi.testclient import TestClient


def test_every_check_function_is_registered_under_its_own_name():
    defined = {
        name.removeprefix("check_"): function
        for name, function in inspect.getmembers(smoke, inspect.isfunction)
        if name.startswith("check_")
    }

    assert smoke.CHECKS == defined
    assert all((function.__doc__ or name == "health") for name, function in defined.items())


def test_checks_that_need_no_model_pass_against_the_real_app():
    with TestClient(app) as client:
        report = smoke.run_checks(client, ["health", "parse_pdf"])

    assert [(entry["check"], entry["ok"], entry["attempts"]) for entry in report] == [
        ("health", True, 1),
        ("parse_pdf", True, 1),
    ]


def test_failed_check_is_retried_once_and_the_retry_shows_in_the_report(monkeypatch):
    calls = []

    def flaky(client):
        calls.append(1)
        if len(calls) == 1:
            raise AssertionError("first answer was short")
        return "fine"

    monkeypatch.setitem(smoke.CHECKS, "flaky", flaky)

    report = smoke.run_checks(None, ["flaky"])

    assert report[0]["ok"] is True
    assert report[0]["attempts"] == 2
    assert "(attempt 2)" in smoke.format_report(report)


def test_check_that_keeps_failing_fails_the_run_with_its_reason(monkeypatch):
    def broken(client):
        raise AssertionError("classification is 'contract'")

    monkeypatch.setitem(smoke.CHECKS, "broken", broken)

    report = smoke.run_checks(None, ["broken"])
    text = smoke.format_report(report)

    assert report[0]["ok"] is False
    assert report[0]["attempts"] == smoke.ATTEMPTS
    assert "FAIL  broken" in text
    assert "classification is 'contract'" in text
    assert "0 of 1 checks passed; failed: broken" in text


def test_unexpected_error_is_reported_by_type_without_its_message(monkeypatch):
    def crashing(client):
        raise RuntimeError("provider said: key sk-secret is invalid")

    monkeypatch.setitem(smoke.CHECKS, "crashing", crashing)

    report = smoke.run_checks(None, ["crashing"])

    assert report[0]["ok"] is False
    assert report[0]["detail"] == "RuntimeError raised"
    assert "sk-secret" not in smoke.format_report(report)


def test_list_prints_the_check_names_and_an_unknown_name_is_refused(capsys):
    assert smoke.main(["--list"]) == 0
    assert capsys.readouterr().out.split() == list(smoke.CHECKS)

    assert smoke.main(["--only", "extract,nope"]) == 2
    assert "Unknown checks: nope" in capsys.readouterr().out


@pytest.mark.parametrize(("failing", "expected"), [(False, 0), (True, 1)])
def test_exit_code_follows_the_checks(monkeypatch, failing, expected):
    def only_check(client):
        if failing:
            raise AssertionError("no")
        return "yes"

    monkeypatch.setattr(smoke, "CHECKS", {"only": only_check})

    assert smoke.main([]) == expected


# ---------- Skips, strict mode and the router list ----------


def test_every_router_has_a_check_or_a_reason_for_none():
    routers = {
        path.stem
        for path in (Path(smoke.__file__).parent / "routers").glob("*.py")
        if path.stem != "__init__"
    }

    assert set(smoke.ROUTER_CHECKS) | set(smoke.NO_CHECK) == routers
    assert not set(smoke.ROUTER_CHECKS) & set(smoke.NO_CHECK)
    assert set(smoke.ROUTER_CHECKS.values()) <= set(smoke.CHECKS)
    assert all(len(reason) > 40 for reason in smoke.NO_CHECK.values())


def _skipping(client):
    raise smoke.Skip("no demo database")


def test_a_skipped_check_does_not_fail_the_run_and_is_not_retried(monkeypatch):
    calls = []

    def skipping(client):
        calls.append(1)
        raise smoke.Skip("no demo database")

    monkeypatch.setattr(smoke, "CHECKS", {"db": skipping})

    report = smoke.run_checks(None, ["db"])
    text = smoke.format_report(report)

    assert report[0]["ok"] is True and report[0]["skipped"] is True
    assert len(calls) == 1
    assert "SKIP  db" in text and "skipped: no demo database" in text
    assert "0 of 1 checks passed, 1 skipped (" in text
    assert smoke.main([]) == 0


def test_strict_turns_a_skip_into_a_failure(monkeypatch):
    monkeypatch.setattr(smoke, "CHECKS", {"db": _skipping})

    report = smoke.run_checks(None, ["db"], strict=True)

    assert report[0]["ok"] is False
    assert "FAIL  db" in smoke.format_report(report)
    assert "failed: db" in smoke.summary(report)
    assert smoke.main(["--strict"]) == 1


def test_except_leaves_checks_out(monkeypatch, capsys):
    ran = []
    monkeypatch.setattr(
        smoke,
        "CHECKS",
        {"a": lambda client: ran.append("a") or "ok", "b": lambda client: ran.append("b") or "ok"},
    )

    assert smoke.main(["--except", "b"]) == 0
    assert ran == ["a"]
    assert smoke.main(["--except", "nope"]) == 2


# ---------- The checks against a fake API ----------


class FakeResponse:
    def __init__(self, body=None, status_code=200, text=None):
        self._body = body
        self.status_code = status_code
        self.text = text if text is not None else json.dumps(body)

    def json(self):
        return self._body


class FakeClient:
    """Answers each ``(method, path)`` from ``routes``; a callable gets the request kwargs."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def _call(self, method, path, **kwargs):
        self.calls.append((method, path))
        answer = self.routes[(method, path)]
        return answer(**kwargs) if callable(answer) else answer

    def get(self, path, **kwargs):
        return self._call("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self._call("POST", path, **kwargs)

    def delete(self, path, **kwargs):
        return self._call("DELETE", path, **kwargs)


def test_postgres_agent_is_skipped_without_a_database_and_asks_nothing():
    client = FakeClient(
        {("GET", "/postgres-agent/status"): FakeResponse({"database_configured": False})}
    )

    with pytest.raises(smoke.Skip, match="no demo database"):
        smoke.check_postgres_agent(client)
    assert client.calls == [("GET", "/postgres-agent/status")]


@pytest.mark.parametrize(
    ("sql", "rows", "answer", "passes"),
    [
        ("SELECT SUM(amount) FROM orders", [{"sum": "1891.40"}], "The total is 1891.40.", True),
        ("SELECT SUM(amount) FROM orders", [{"sum": 1891.4}], "The total is 1,891.40 EUR.", True),
        ("SELECT SUM(amount) FROM orders", [{"sum": 1789.0}], "The total is 1789.00.", False),
        # The rows and the answer each have to give the total; one cannot stand in.
        ("SELECT SUM(amount) FROM orders", [], "The total is 1891.40.", False),
        ("SELECT SUM(amount) FROM orders", [{"sum": 1891.4}], "I could not tell.", False),
        ("DELETE FROM orders", [{"sum": 1891.4}], "The total is 1891.40.", False),
    ],
)
def test_postgres_agent_wants_a_query_and_the_total_of_the_demo_orders(sql, rows, answer, passes):
    client = FakeClient(
        {
            ("GET", "/postgres-agent/status"): FakeResponse({"database_configured": True}),
            ("POST", "/postgres-agent/ask"): FakeResponse(
                {"succeeded": True, "sql": sql, "rows": rows, "answer": answer}
            ),
        }
    )

    if passes:
        assert "1891.40" in smoke.check_postgres_agent(client)
    else:
        with pytest.raises(AssertionError):
            smoke.check_postgres_agent(client)


def _sse(*events):
    return "".join(f"event: {kind}\ndata: {json.dumps(data)}\n\n" for kind, data in events)


def test_web_scraper_is_skipped_when_scraping_is_off():
    client = FakeClient(
        {("GET", "/web-scraper/sites"): FakeResponse({"allowed_domains": [], "sites": []})}
    )

    with pytest.raises(smoke.Skip, match="web scraping is off"):
        smoke.check_web_scraper(client)


@pytest.mark.parametrize(
    ("allowed", "sites", "expected_url"),
    [
        (["github.io"], [], smoke.DOCS_SITE),
        (["gaik-project.github.io"], [], smoke.DOCS_SITE),
        (["gaik.ai"], [{"url": "https://gaik.ai/"}], "https://gaik.ai/"),
        (["example.org"], [], "https://example.org/"),
    ],
)
def test_web_scraper_reads_one_page_of_an_allowed_site(allowed, sites, expected_url):
    sent = {}

    def run(json):
        sent.update(json)
        return FakeResponse(
            text=": heartbeat\n\n"
            + _sse(
                ("request", {"url": json["url"]}),
                ("page", {"url": json["url"], "word_count": 250}),
                ("crawl_done", {"pages": 1}),
                ("done", {}),
            )
        )

    client = FakeClient(
        {
            ("GET", "/web-scraper/sites"): FakeResponse(
                {"allowed_domains": allowed, "sites": sites}
            ),
            ("POST", "/web-scraper/run"): run,
        }
    )

    assert "250 words" in smoke.check_web_scraper(client)
    assert sent == {"url": expected_url, "max_pages": 1, "max_depth": 0}


def test_web_scraper_fails_on_an_error_event():
    client = FakeClient(
        {
            ("GET", "/web-scraper/sites"): FakeResponse(
                {"allowed_domains": ["gaik.ai"], "sites": [{"url": "https://gaik.ai/"}]}
            ),
            ("POST", "/web-scraper/run"): FakeResponse(
                text=_sse(("error", {"message": "fetch timed out"}), ("done", {}))
            ),
        }
    )

    with pytest.raises(AssertionError, match="fetch timed out"):
        smoke.check_web_scraper(client)


def _indexed(*names):
    return [{"filename": name, "status": "indexed", "chunk_count": 1} for name in names]


def _rag_routes(result, deleted, documents=None, clear_drops=True, clear_status=200):
    def clear(**kwargs):
        deleted.append(True)
        # Like the real route: 200 whether or not anything was dropped.
        return FakeResponse({"status": "success"}, status_code=clear_status)

    def status(**kwargs):
        gone = bool(deleted) and clear_drops
        return FakeResponse(
            {"collection_id": None if gone else "c1", "chunk_count": 0 if gone else 2}
        )

    return {
        ("POST", "/rag/index"): FakeResponse(
            {
                "collection_id": "c1",
                "status": "success",
                "documents": documents or _indexed(*smoke.RAG_DOCUMENTS),
            }
        ),
        ("POST", "/rag/query/stream"): FakeResponse(
            text=_sse(("answer_chunk", {"chunk": "x"}), ("result", result))
        ),
        ("DELETE", "/rag/clear/c1"): clear,
        ("GET", "/rag/status/c1"): status,
    }


WARRANTY_ANSWER = {
    "answer": "The warranty is 36 months [1].",
    "sources": [{"document_name": "northwind_warranty.pdf"}],
}


def test_rag_answer_cites_the_warranty_document_and_the_collection_is_deleted():
    deleted = []
    client = FakeClient(_rag_routes(WARRANTY_ANSWER, deleted))

    assert "collection deleted" in smoke.check_rag(client)
    assert deleted == [True]


@pytest.mark.parametrize(
    ("result", "documents", "reason"),
    [
        ({"answer": "I could not find this.", "sources": []}, None, "36-month"),
        (
            {
                "answer": "The warranty is 36 months [1][2].",
                "sources": [
                    {"document_name": "northwind_warranty.pdf"},
                    {"document_name": "contoso_support.pdf"},
                ],
            },
            None,
            "not only the warranty document",
        ),
        (
            WARRANTY_ANSWER,
            _indexed("northwind_warranty.pdf")
            + [{"filename": "contoso_support.pdf", "status": "error", "chunk_count": 0}],
            "not both documents",
        ),
    ],
)
def test_rag_fails_and_still_deletes_the_collection(result, documents, reason):
    deleted = []
    client = FakeClient(_rag_routes(result, deleted, documents))

    with pytest.raises(AssertionError, match=reason):
        smoke.check_rag(client)
    assert deleted == [True]


@pytest.mark.parametrize(
    ("clear_status", "clear_drops", "reason"),
    [
        # /rag/clear answers 200 also when it dropped nothing: the status must tell.
        (200, False, "still there after the clear"),
        # A failed clear fails the check even when the collection is gone anyway.
        (500, True, "DELETE /rag/clear returned HTTP 500"),
    ],
)
def test_rag_fails_when_the_clear_does_not_delete_the_collection(clear_status, clear_drops, reason):
    client = FakeClient(
        _rag_routes(WARRANTY_ANSWER, [], clear_drops=clear_drops, clear_status=clear_status)
    )

    with pytest.raises(AssertionError, match=reason):
        smoke.check_rag(client)


def test_pipeline_check_reads_the_streamed_result_and_fails_on_an_error_event():
    ok = FakeClient(
        {
            ("POST", "/pipeline/text/stream"): FakeResponse(
                text=_sse(
                    ("steps", {"steps": []}),
                    (
                        "result",
                        {"extracted_data": [{"po_number": "PO-7741"}], "pdf_available": True},
                    ),
                )
            )
        }
    )
    broken = FakeClient(
        {
            ("POST", "/pipeline/text/stream"): FakeResponse(
                text=_sse(("error", {"message": "Extraction failed"}))
            )
        }
    )

    assert "PDF written" in smoke.check_pipeline_text(ok)
    with pytest.raises(AssertionError, match="Extraction failed"):
        smoke.check_pipeline_text(broken)


def _speech_routes(tts_calls):
    def tts(data):
        tts_calls.append(data)
        audio = base64.b64encode(b"ID3" + bytes(4000)).decode()
        return FakeResponse({"audio_base64": audio, "filename": "job.mp3", "ai_generated": True})

    return {
        ("POST", "/text-to-speech"): tts,
        ("POST", "/transcribe"): FakeResponse(
            {
                "raw_transcript": "Purchase order 7741 is due on the tenth of August.",
                "transcription_model": "gpt-4o-transcribe",
            }
        ),
    }


def test_transcription_reuses_the_speech_the_tts_check_made(monkeypatch):
    monkeypatch.setenv("AZURE_API_KEY", "test")
    tts_calls = []
    monkeypatch.setattr(
        smoke,
        "CHECKS",
        {"text_to_speech": smoke.check_text_to_speech, "transcribe": smoke.check_transcribe},
    )

    report = smoke.run_checks(FakeClient(_speech_routes(tts_calls)), list(smoke.CHECKS))

    assert [entry["ok"] for entry in report] == [True, True]
    assert len(tts_calls) == 1
    assert tts_calls[0]["language"] == "en"
    assert smoke._speech == {}, "the speech is kept for one run only"


def test_speech_checks_are_skipped_without_a_speech_provider_key(monkeypatch):
    monkeypatch.delenv("AZURE_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = FakeClient({})

    with pytest.raises(smoke.Skip, match="speech"):
        smoke.check_text_to_speech(client)
    with pytest.raises(smoke.Skip, match="needs speech from the text-to-speech route"):
        smoke.check_transcribe(client)
    assert client.calls == []


WITHOUT_SPEECH = [name for name in smoke.CHECKS if name not in ("text_to_speech", "transcribe")]


@pytest.mark.parametrize(
    ("argv", "leave_out", "expected"),
    [
        # transcribe makes its speech with the TTS route, so it goes with it: no TTS
        # call, and no strict skip that would fail every start-up run.
        (["--except", "text_to_speech"], "", WITHOUT_SPEECH),
        (["--on-start"], "text_to_speech", WITHOUT_SPEECH),
        # Asked for on its own, transcribe still runs (and makes its own speech).
        (["--only", "transcribe"], "", ["transcribe"]),
    ],
)
def test_leaving_text_to_speech_out_leaves_transcribe_out(monkeypatch, argv, leave_out, expected):
    monkeypatch.setenv("OPS_URL", "https://ops.invalid")
    monkeypatch.setenv("OPS_INGEST_KEY", "key")
    monkeypatch.setenv("DEMO_SMOKE_EXCEPT", leave_out)
    monkeypatch.delenv("DEMO_SMOKE_ON_START", raising=False)
    monkeypatch.setattr(httpx, "post", lambda url, **kwargs: FakeResponse({}))
    selected = []
    monkeypatch.setattr(smoke, "_run", lambda args, names: selected.append(names) or [])

    assert smoke.main(argv) == 0
    assert selected == [expected]


def test_vision_extract_is_skipped_when_the_default_model_reads_no_images():
    client = FakeClient(
        {
            ("GET", "/model-settings/server"): FakeResponse(
                {
                    "default": "aitta:gpt-oss",
                    "models": [{"id": "aitta:gpt-oss", "model": "gpt-oss", "vision": False}],
                }
            )
        }
    )

    with pytest.raises(smoke.Skip, match="reads no images"):
        smoke.check_vision_extract(client)
    assert client.calls == [("GET", "/model-settings/server")]


def test_vision_extract_sends_an_image_without_a_text_layer():
    sent = {}

    def extract(files, data):
        sent.update(files=files, data=data)
        return FakeResponse({"data": {"po_number": "PO-7741"}, "model": "gpt-6-luna"})

    client = FakeClient(
        {
            ("GET", "/model-settings/server"): FakeResponse(
                {
                    "default": "azure:gpt-6-luna",
                    "models": [{"id": "azure:gpt-6-luna", "model": "gpt-6-luna", "vision": True}],
                }
            ),
            ("POST", "/extract-vision/generate-schema"): FakeResponse({"schema_id": "s1"}),
            ("POST", "/extract-vision"): extract,
        }
    )

    assert "image" in smoke.check_vision_extract(client)
    name, content, content_type = sent["files"]["files"]
    assert (name, content_type) == ("order.png", "image/png")
    assert content.startswith(b"\x89PNG")
    assert sent["data"]["schema_id"] == "s1"


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        ({"database_connected": False, "total_segments": 0, "total_videos": 0}, "database"),
        ({"database_connected": True, "total_segments": 0, "total_videos": 0}, "no video"),
    ],
)
def test_video_search_is_skipped_without_its_index(status, reason):
    client = FakeClient({("GET", "/video-search/status"): FakeResponse(status)})

    with pytest.raises(smoke.Skip, match=reason):
        smoke.check_video_search(client)


@pytest.mark.parametrize(("hit_video", "passes"), [("v1", True), ("v2", False)])
def test_video_search_wants_segments_of_the_video_it_searched(hit_video, passes):
    sent = {}

    def search(data):
        sent.update(data)
        return FakeResponse({"results": [{"video_id": hit_video}], "total_results": 1})

    client = FakeClient(
        {
            ("GET", "/video-search/status"): FakeResponse(
                {"database_connected": True, "total_segments": 40, "total_videos": 1}
            ),
            ("GET", "/video-search/videos"): FakeResponse(
                [{"video_id": "v1", "video_title": "Example", "segment_count": 40}]
            ),
            ("POST", "/video-search/search"): search,
        }
    )

    if passes:
        assert "1 segments" in smoke.check_video_search(client)
    else:
        with pytest.raises(AssertionError, match="none of its segments"):
            smoke.check_video_search(client)
    assert sent["video_id"] == "v1"


# ---------- The start-up run and GAIK ops ----------


def test_on_start_does_nothing_without_ops_reporting(monkeypatch, capsys):
    monkeypatch.delenv("OPS_URL", raising=False)
    monkeypatch.delenv("OPS_INGEST_KEY", raising=False)
    monkeypatch.setattr(smoke, "_run", lambda *a: pytest.fail("must not run"))

    assert smoke.main(["--on-start"]) == 0
    assert "off" in capsys.readouterr().out


@pytest.mark.parametrize("value", ["0", "false", "No", " OFF "])
def test_on_start_can_be_turned_off(monkeypatch, value):
    monkeypatch.setenv("OPS_URL", "https://ops.invalid")
    monkeypatch.setenv("OPS_INGEST_KEY", "key")
    monkeypatch.setenv("DEMO_SMOKE_ON_START", value)
    monkeypatch.setattr(smoke, "_run", lambda *a: pytest.fail("must not run"))

    assert smoke.main(["--on-start"]) == 0


def test_on_start_runs_strictly_against_the_local_server_and_reports_to_ops(monkeypatch):
    monkeypatch.setenv("OPS_URL", "https://ops.invalid/")
    monkeypatch.setenv("OPS_INGEST_KEY", "key")
    monkeypatch.setenv("DEMO_SMOKE_EXCEPT", "web_scraper")
    monkeypatch.setenv("OPENSHIFT_BUILD_COMMIT", "0123456789abcdef")
    monkeypatch.delenv("DEMO_SMOKE_ON_START", raising=False)
    monkeypatch.setattr(
        smoke,
        "CHECKS",
        {"health": lambda client: "ok", "db": _skipping, "web_scraper": lambda c: "ok"},
    )
    seen = {}

    class Client:
        def __init__(self, base_url, timeout):
            seen["base_url"] = base_url

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, path):
            return FakeResponse({"status": "ok"})

    posted = []

    def post(url, headers, json, timeout, follow_redirects):
        posted.append((url, headers, json))
        return FakeResponse({"stored": 1})

    monkeypatch.setattr(httpx, "Client", Client)
    monkeypatch.setattr(httpx, "post", post)

    assert smoke.main(["--on-start"]) == 1

    assert seen["base_url"] == smoke.LOCAL_API
    [(url, headers, event)] = posted
    assert url == "https://ops.invalid/api/ingest"
    assert headers == {"authorization": "Bearer key"}
    assert event["app"] == "gaik-demo-api"
    assert (event["kind"], event["level"]) == ("error", "error")
    assert "failed: db" in event["message"]
    assert [entry["check"] for entry in event["data"]["smoke"]] == ["health", "db"]
    assert event["data"]["commit"] == "0123456789ab"
    assert "key" not in json.dumps(event)


def test_a_passing_run_goes_to_ops_as_a_log_event(monkeypatch):
    monkeypatch.setenv("OPS_URL", "https://ops.invalid")
    monkeypatch.setenv("OPS_INGEST_KEY", "key")
    posted = []
    monkeypatch.setattr(
        httpx, "post", lambda url, **kwargs: posted.append(kwargs["json"]) or FakeResponse({})
    )
    monkeypatch.setattr(smoke, "CHECKS", {"health": lambda client: "ok"})
    report = smoke.run_checks(None, ["health"])

    assert smoke.report_to_ops(report) is True
    assert (posted[0]["kind"], posted[0]["level"]) == ("log", "info")


def test_ops_reporting_failure_does_not_raise(monkeypatch):
    monkeypatch.setenv("OPS_URL", "https://ops.invalid")
    monkeypatch.setenv("OPS_INGEST_KEY", "key")

    def down(*args, **kwargs):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(httpx, "post", down)

    assert smoke.report_to_ops([]) is False


def test_on_start_reports_a_server_that_never_answers(monkeypatch, capsys):
    monkeypatch.setenv("OPS_URL", "https://ops.invalid")
    monkeypatch.setenv("OPS_INGEST_KEY", "key")
    monkeypatch.setattr(smoke, "_wait_for_health", lambda client, seconds: False)
    posted = []
    monkeypatch.setattr(httpx, "post", lambda url, **kwargs: posted.append(kwargs["json"]))

    assert smoke.main(["--on-start"]) == 1
    assert "did not answer /health" in capsys.readouterr().out
    assert "failed: health" in posted[0]["message"]


def test_ops_gets_no_failure_reason_since_it_can_quote_a_model_answer(monkeypatch):
    monkeypatch.setenv("OPS_URL", "https://ops.invalid")
    monkeypatch.setenv("OPS_INGEST_KEY", "key")
    posted = []
    monkeypatch.setattr(
        httpx, "post", lambda url, **kwargs: posted.append(kwargs["json"]) or FakeResponse({})
    )

    def wrong(client):
        raise AssertionError("po_number is 'what the model said'")

    monkeypatch.setattr(smoke, "CHECKS", {"wrong": wrong, "db": _skipping})
    smoke.report_to_ops(smoke.run_checks(None, ["wrong", "db"]))

    event = json.dumps(posted[0])
    assert "what the model said" not in event
    assert posted[0]["data"]["smoke"][1]["reason"] == "skipped: no demo database"


@pytest.mark.parametrize(
    ("leave_out", "problem"), [("web_scrapr", "Unknown"), ("health", "No check")]
)
def test_a_bad_start_up_selection_is_reported_to_ops(monkeypatch, leave_out, problem):
    monkeypatch.setenv("OPS_URL", "https://ops.invalid")
    monkeypatch.setenv("OPS_INGEST_KEY", "key")
    monkeypatch.setenv("DEMO_SMOKE_EXCEPT", leave_out)
    monkeypatch.setattr(smoke, "CHECKS", {"health": lambda client: "ok"})
    monkeypatch.setattr(smoke, "_run", lambda *a: pytest.fail("must not run"))
    posted = []
    monkeypatch.setattr(
        httpx, "post", lambda url, **kwargs: posted.append(kwargs["json"]) or FakeResponse({})
    )

    assert smoke.main(["--on-start"]) == 2
    assert posted[0]["kind"] == "error"
    assert problem in posted[0]["message"]


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:8000", "http://localhost:8000", "http://[::1]:8000"]
)
def test_a_run_against_the_api_in_its_own_pod_names_no_user(url):
    assert smoke.user_headers(url) == {}


def test_a_run_against_an_api_in_another_pod_names_its_user():
    assert smoke.user_headers("http://gaik-demo-api:8000") == {"x-gaik-user": smoke.SMOKE_USER}
