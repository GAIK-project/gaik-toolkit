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
    ("sql", "total", "passes"),
    [
        ("SELECT SUM(amount) FROM orders", "1891.40", True),
        ("SELECT SUM(amount) FROM orders", "1,891.40", True),
        ("SELECT SUM(amount) FROM orders", "1789.00", False),
        ("DELETE FROM orders", "1891.40", False),
    ],
)
def test_postgres_agent_wants_a_query_and_the_total_of_the_demo_orders(sql, total, passes):
    client = FakeClient(
        {
            ("GET", "/postgres-agent/status"): FakeResponse({"database_configured": True}),
            ("POST", "/postgres-agent/ask"): FakeResponse(
                {"succeeded": True, "sql": sql, "rows": [], "answer": f"The total is {total}."}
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


def _rag_routes(answer, deleted):
    def clear(**kwargs):
        deleted.append(True)
        return FakeResponse({"status": "success"})

    return {
        ("POST", "/rag/index"): FakeResponse(
            {"collection_id": "c1", "status": "success", "document_count": 2, "chunk_count": 2}
        ),
        ("POST", "/rag/query"): FakeResponse(answer),
        ("DELETE", "/rag/clear/c1"): clear,
    }


def test_rag_answers_from_the_warranty_document_and_deletes_the_collection():
    deleted = []
    answer = {
        "answer": "The warranty is 36 months [1].",
        "sources": [{"document_name": "northwind_warranty.pdf"}],
    }
    client = FakeClient(_rag_routes(answer, deleted))

    assert "collection deleted" in smoke.check_rag(client)
    assert deleted == [True]


def test_rag_deletes_the_collection_also_when_the_answer_is_wrong():
    deleted = []
    answer = {"answer": "I could not find this.", "sources": []}
    client = FakeClient(_rag_routes(answer, deleted))

    with pytest.raises(AssertionError, match="36-month"):
        smoke.check_rag(client)
    assert deleted == [True]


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


# ---------- The start-up run and GAIK ops ----------


def test_on_start_does_nothing_without_ops_reporting(monkeypatch, capsys):
    monkeypatch.delenv("OPS_URL", raising=False)
    monkeypatch.delenv("OPS_INGEST_KEY", raising=False)
    monkeypatch.setattr(smoke, "_run", lambda *a: pytest.fail("must not run"))

    assert smoke.main(["--on-start"]) == 0
    assert "off" in capsys.readouterr().out


def test_on_start_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("OPS_URL", "https://ops.invalid")
    monkeypatch.setenv("OPS_INGEST_KEY", "key")
    monkeypatch.setenv("DEMO_SMOKE_ON_START", "0")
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


def test_on_start_reports_a_server_that_never_answers(monkeypatch):
    monkeypatch.setenv("OPS_URL", "https://ops.invalid")
    monkeypatch.setenv("OPS_INGEST_KEY", "key")
    monkeypatch.setattr(smoke, "_wait_for_health", lambda client, seconds: False)
    posted = []
    monkeypatch.setattr(httpx, "post", lambda url, **kwargs: posted.append(kwargs["json"]))

    assert smoke.main(["--on-start"]) == 1
    assert "did not answer /health" in json.dumps(posted[0]["data"])
