"""Live smoke test of the demo API: one small real request per use case.

It answers one question after a build, a deployment or a gaik release: do the demo's
use cases still work end to end with the gaik that is installed and the model that is
configured? Each check sends a few lines of synthetic text, a generated PDF or image, or
speech made by the text-to-speech route through the real route and looks at the answer.
Nothing is mocked, so it needs the provider keys the API needs.

Run it where the API runs:

    python -m api.smoke                    from toolkit_demo_app/, local environment
    python smoke.py                        in the API image (its working directory is api/)
    oc exec -n <namespace> deployment/gaik-demo-api -- python smoke.py     after a rollout

The API image also runs it by itself once its server is up (``--on-start``, see the
Dockerfile): every rollout, so every push to ``deploy/demo-app``, is checked, and the
result goes to GAIK ops as an ``error`` event when a check failed and as a ``log`` event
when all passed. It runs only where GAIK ops reporting is set up (``OPS_URL`` and
``OPS_INGEST_KEY``); ``DEMO_SMOKE_ON_START=0`` (or ``false``, ``no``, ``off``) turns it
off, and ``DEMO_SMOKE_EXCEPT`` names checks a deployment leaves out on purpose
(comma-separated; leaving out ``text_to_speech`` also leaves out ``transcribe``, which
transcribes that check's speech). A pod restart runs it again, so when a check crashes
the API, turn it off until the crash is fixed.

Options: ``--list`` names the checks, ``--only a,b`` runs some of them, ``--except a,b``
leaves some out, ``--url`` sends the requests to a running server instead of calling the
app in process, ``--strict`` counts a skipped check as failed, ``--json FILE`` writes the
report. The exit code is 0 only when every selected check passed or was skipped.

A check that needs a service the environment lacks (no speech provider, no database, web
scraping off) is reported as "skipped: <reason>" and does not fail the run; ``--strict``,
which the start-up run uses, makes it fail. Whether a service is there is read from the
API (its status routes) or from this process's environment, so run the script where the
API runs.

In process no sign-in is involved and the running server is not touched; with ``--url``
the requests go straight to the API, past the web app's proxy, so point it only at the
API itself (the start-up run uses ``http://127.0.0.1:8000``). A check gets a second
attempt when the first one fails, because a single model answer can be off; the report
shows the attempts, so a check that needs two is visible. The report holds check names,
timings and short reasons, never keys or provider replies.

Time and cost per run (all checks, the default model gpt-6-luna at 0.10 / 0.50 USD per
million input / output tokens): about 25 chat calls with some 50 000 input and 20 000
output tokens, one sentence of speech (about 80 characters), five seconds of
transcription and a few embeddings. That is about 0.02 USD, at most twice that when every
check needs its second attempt; a deployment whose default model costs more pays
accordingly (gpt-6-sol is 20 times the token price). The run takes one to two minutes and
should stay under three; the report gives each check's seconds and the total.

Routers without a check are listed in ``NO_CHECK`` with the reason; ``ROUTER_CHECKS``
says which check covers which router, and a test fails when a router is in neither.

Adding a use case: write a ``check_<name>(client)`` function that raises
``AssertionError`` with a short reason (or ``Skip`` when its service is missing), add it
to ``CHECKS`` and name its router in ``ROUTER_CHECKS``.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import time
from collections.abc import Callable

ATTEMPTS = 2
# The API's own address in its pod, for the start-up run.
LOCAL_API = "http://127.0.0.1:8000"
# The user this run names to an API in another pod, which refuses a state-changing
# request without one (utils/caller.py); the API's own pod needs none.
SMOKE_USER = "smoke"
# How long the start-up run waits for the server to answer /health.
START_WAIT_SECONDS = 600
REQUEST_TIMEOUT_SECONDS = 180

PURCHASE_ORDER = (
    "Purchase order PO-7741 was placed on 2 August 2026 by Northwind Tools Oy.\n"
    "Delivery is due on 10 August 2026.\n"
)
EXTRACTION_TASK = (
    "Extract these fields from a purchase order.\n\n"
    "- `po_number`: the purchase order number as written.\n"
    "- `order_date`: the date the order was placed.\n"
    "- `delivery_date`: the delivery date, formatted `DD/MM/YYYY` (for example `05/03/2027`).\n"
)
PO_NUMBER_TASK = (
    "Extract one field from a purchase order.\n\n"
    "- `po_number`: the purchase order number as written.\n"
)
INVOICE = (
    "INVOICE\n\nInvoice number: INV-2026-0042\nInvoice date: 3 August 2026\n"
    "Bill to: Northwind Tools Oy\n\n2 x torque wrench, 120.00 EUR each\n"
    "Total due: 240.00 EUR. Payment terms: 14 days net.\n"
)
ORDER_LINES_CSV = "item,quantity,unit_price\nwrench,10,12.50\nhammer,12,8.00\npliers,20,6.25\n"
SPEECH = "Purchase order seven seven four one is due on the tenth of August."
RAG_DOCUMENTS = {
    "northwind_warranty.pdf": (
        "Northwind Tools Oy warranty terms.\n\n"
        "Every Northwind torque wrench carries a warranty of 36 months from delivery.\n"
        "A claim is made by email to the Northwind service desk.\n"
    ),
    "contoso_support.pdf": (
        "Contoso Ltd support hours.\n\n"
        "The Contoso help line answers on weekdays from 8 to 16 Finnish time.\n"
    ),
}
RAG_QUESTION = "How long is the warranty of a Northwind torque wrench?"
# The docs site is ours and stable; the scraper crawls it when the deployment allows it.
DOCS_SITE = "https://gaik-project.github.io/gaik-toolkit/"


class Skip(Exception):  # noqa: N818 - a skip is a result, not an error
    """The environment lacks the service a check needs; the message says which."""


def _expect(condition: bool, reason: str) -> None:
    if not condition:
        raise AssertionError(reason)


def _json(response, where: str) -> dict:
    """The JSON body of a 200 response; anything else fails the check with the status."""
    if response.status_code != 200:
        try:
            detail = str(response.json().get("detail", ""))[:160]
        except Exception:  # noqa: BLE001 - a non-JSON error body is reported by status alone
            detail = ""
        raise AssertionError(f"{where} returned HTTP {response.status_code} {detail}".strip())
    return response.json()


def _pdf(text: str) -> bytes:
    """A one-page PDF with a text layer."""
    import fitz

    document = fitz.open()
    page = document.new_page()
    page.insert_textbox(fitz.Rect(50, 50, 550, 750), text, fontsize=11)
    data = document.tobytes()
    document.close()
    return data


def _png(text: str) -> bytes:
    """The one-page PDF of ``text`` rendered as a PNG: an image with no text layer."""
    import fitz

    document = fitz.open(stream=_pdf(text), filetype="pdf")
    data = document[0].get_pixmap(dpi=110).tobytes("png")
    document.close()
    return data


def _value(row: dict, *words: str):
    """The value of the one key whose name contains every word; the model names the keys."""
    keys = [key for key in row if all(word in key.lower() for word in words)]
    _expect(len(keys) == 1, f"expected one field named like {'_'.join(words)}, got {sorted(row)}")
    return row[keys[0]]


def _sse_events(text: str) -> list[tuple[str, dict]]:
    """The ``(event, data)`` pairs of a Server-Sent Events body."""
    events = []
    for block in text.split("\n\n"):
        kind, data = "message", None
        for line in block.splitlines():
            if line.startswith("event:"):
                kind = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data = line.removeprefix("data:").strip()
        if data is not None:
            events.append((kind, json.loads(data)))
    return events


def _server_models(client) -> dict:
    return _json(client.get("/model-settings/server"), "GET /model-settings/server")


def check_health(client) -> str:
    body = _json(client.get("/health"), "GET /health")
    _expect(body.get("status") == "ok", f"status is {body.get('status')!r}")
    return "ok"


def check_model_settings(client) -> str:
    """Model settings: the server lists its models, the default among them (no model call)."""
    body = _server_models(client)
    ids = [model["id"] for model in body["models"]]
    if not ids:
        raise Skip("the deployment has no model credentials")
    _expect(body["default"] in ids, f"the default {body['default']!r} is not among {ids}")
    return f"default {body['default']}, {len(ids)} models"


def check_parse_pdf(client) -> str:
    """Parser: a PDF's text layer comes back (no model call)."""
    response = client.post(
        "/parse",
        files={"file": ("order.pdf", _pdf(PURCHASE_ORDER), "application/pdf")},
        data={"parser_type": "pymupdf"},
    )
    body = _json(response, "POST /parse")
    _expect("PO-7741" in json.dumps(body), "the parsed text does not contain PO-7741")
    return "text layer read"


def check_schema_generator(client) -> str:
    """Schema Generator: three requested fields give a three-field schema."""
    body = _json(
        client.post("/schema-generator", json={"user_requirements": EXTRACTION_TASK}),
        "POST /schema-generator",
    )
    _expect(body["field_count"] == 3, f"field_count is {body['field_count']}, expected 3")
    _expect("delivery" in body["schema_code"], "schema_code has no delivery field")
    return f"{body['field_count']} fields, model {body['model']}"


def check_extract(client) -> str:
    """Extractor: a schema from the task, then values, an ISO date and a requested format."""
    schema = _json(
        client.post("/extract/generate-schema", json={"user_requirements": EXTRACTION_TASK}),
        "POST /extract/generate-schema",
    )
    _expect(len(schema["fields"]) == 3, f"the schema has {len(schema['fields'])} fields, not 3")
    body = _json(
        client.post(
            "/extract/plain-language",
            json={
                "documents": [PURCHASE_ORDER],
                "user_requirements": EXTRACTION_TASK,
                "schema_id": schema["schema_id"],
            },
        ),
        "POST /extract/plain-language",
    )
    _expect(body["document_count"] == 1 and len(body["results"]) == 1, "expected one result")
    row = body["results"][0]
    po_number = _value(row, "po")
    delivery = _value(row, "delivery")
    order = _value(row, "order", "date")
    _expect(po_number == "PO-7741", f"po_number is {po_number!r}")
    _expect(delivery == "10/08/2026", f"delivery_date is {delivery!r}, expected '10/08/2026'")
    _expect(order == "2026-08-02", f"order_date is {order!r}, expected '2026-08-02'")
    return "3 values, requested date format kept"


def _stream(response, where: str) -> list[tuple[str, dict]]:
    """The events of a streamed route; an ``error`` event fails the check."""
    _expect(response.status_code == 200, f"{where} returned HTTP {response.status_code}")
    events = _sse_events(response.text)
    errors = [data.get("message", "") for kind, data in events if kind == "error"]
    _expect(not errors, f"{where} streamed an error: {errors[:1]}"[:160])
    return events


def _stream_result(response, where: str) -> dict:
    """The one ``result`` event of a streamed route."""
    results = [data for kind, data in _stream(response, where) if kind == "result"]
    _expect(len(results) == 1, f"{where} streamed {len(results)} results, expected 1")
    return results[0]


def check_pipeline_text(client) -> str:
    """Pipeline: the page's text pipeline extracts the order number and writes its PDF."""
    result = _stream_result(
        client.post(
            "/pipeline/text/stream",
            data={
                "text": PURCHASE_ORDER,
                "user_requirements": PO_NUMBER_TASK,
                "generate_pdf": "true",
            },
        ),
        "POST /pipeline/text/stream",
    )
    rows = result.get("extracted_data") or []
    _expect(len(rows) == 1, f"expected one extracted item, got {len(rows)}")
    po_number = _value(rows[0], "po")
    _expect(po_number == "PO-7741", f"po_number is {po_number!r}")
    _expect(result["pdf_available"] is True, "no PDF report was written")
    return "order number extracted, PDF written"


def check_classify(client) -> str:
    """Document Classifier: an invoice is classified as an invoice."""
    response = client.post(
        "/classify",
        files={"file": ("document.pdf", _pdf(INVOICE), "application/pdf")},
        data={"classes": "invoice,contract,report", "parser": "pymupdf"},
    )
    body = _json(response, "POST /classify")
    _expect(body["classification"] == "invoice", f"classification is {body['classification']!r}")
    return f"invoice, confidence {body['confidence']}"


def check_llm_judge(client) -> str:
    """LLM Judge: the same date in two notations is equivalent, two dates are not."""
    same = _json(
        client.post(
            "/llm-judge/text-pair",
            json={
                "extracted_text": "10 August 2026",
                "expected_text": "2026-08-10",
                "field_name": "delivery_date",
            },
        ),
        "POST /llm-judge/text-pair",
    )
    _expect(same["equivalent"] is True, "the same date in two notations was judged different")
    different = _json(
        client.post(
            "/llm-judge/text-pair",
            json={
                "extracted_text": "10 August 2026",
                "expected_text": "2026-09-12",
                "field_name": "delivery_date",
            },
        ),
        "POST /llm-judge/text-pair",
    )
    _expect(different["equivalent"] is False, "two different dates were judged equivalent")
    return "equivalent and different pairs told apart"


def check_tabular_agent(client) -> str:
    """Tabular Agent: a CSV is loaded and a question about it is answered from the data."""
    upload = _json(
        client.post(
            "/tabular-agent/upload",
            files={"file": ("order_lines.csv", io.BytesIO(ORDER_LINES_CSV.encode()), "text/csv")},
        ),
        "POST /tabular-agent/upload",
    )
    session_id = upload["session_id"]
    try:
        answer = _json(
            client.post(
                "/tabular-agent/ask",
                json={"session_id": session_id, "question": "What is the total quantity?"},
            ),
            "POST /tabular-agent/ask",
        )
        _expect(answer["succeeded"] is True, f"the question failed: {answer.get('error')}"[:160])
        evidence = json.dumps(answer["rows"]) + " " + answer["answer"]
        _expect("42" in evidence, "the answer does not contain the total, 42")
    finally:
        client.delete(f"/tabular-agent/session/{session_id}")
    return "total quantity 42"


def check_ai_act_screening(client) -> str:
    """EU AI Act screening: the skill's checker accepts a valid screening and rejects a bad one.

    The screening agent itself runs in Next.js (``/api/ai-act-screening``) and is not reached
    from here; this covers the FastAPI side, the checker that decides what the page shows.
    """
    try:
        from utils.ai_act_sample import sample
    except ImportError:
        from api.utils.ai_act_sample import sample

    intake, screening = sample()
    good = _json(
        client.post("/ai-act-screening/check", json={"intake": intake, "screening": screening}),
        "POST /ai-act-screening/check",
    )
    _expect(good["ok"] is True, f"a valid screening failed: {good['errors'][:2]}"[:160])
    _expect(
        good["screening"]["summary"]["risk_class"] == "minimal",
        "the checked screening lost its class",
    )
    screening["findings"][0]["evidence"][0]["quote"] = "Words nobody wrote."
    bad = _json(
        client.post("/ai-act-screening/check", json={"intake": intake, "screening": screening}),
        "POST /ai-act-screening/check",
    )
    _expect(bad["ok"] is False, "an invented quote was accepted")
    return "valid screening accepted, invented quote refused"


# Speech the text-to-speech check made in this run, reused by the transcription check.
_speech: dict[str, tuple[bytes, str]] = {}


def _synthesize(client) -> tuple[bytes, str]:
    """The audio of ``SPEECH`` and its file name, made once per run by the TTS route."""
    if "audio" in _speech:
        return _speech["audio"]
    if not (os.getenv("AZURE_API_KEY") or os.getenv("OPENAI_API_KEY")):
        raise Skip("no Azure or OpenAI key for the speech deployment")
    body = _json(
        client.post("/text-to-speech", data={"text": SPEECH, "language": "en", "voice": "alloy"}),
        "POST /text-to-speech",
    )
    audio = base64.b64decode(body["audio_base64"])
    _expect(len(audio) > 2000, f"the audio is only {len(audio)} bytes")
    _expect(body["ai_generated"] is True, "the speech is not marked as AI-generated")
    _speech["audio"] = (audio, body["filename"])
    return _speech["audio"]


def check_text_to_speech(client) -> str:
    """Text to Speech: one English sentence comes back as marked audio."""
    audio, filename = _synthesize(client)
    return f"{len(audio)} bytes of {filename.rsplit('.', 1)[-1]}"


def check_transcribe(client) -> str:
    """Transcriber: the speech the TTS route made is transcribed back to its words."""
    try:
        audio, filename = _synthesize(client)
    except Skip as skip:
        raise Skip(f"needs speech from the text-to-speech route: {skip}") from None
    except AssertionError as error:
        raise AssertionError(f"could not make speech to transcribe: {error}") from None
    body = _json(
        client.post(
            "/transcribe",
            files={"file": (filename, audio, "audio/mpeg")},
            data={"language": "en"},
        ),
        "POST /transcribe",
    )
    text = body["raw_transcript"].lower()
    _expect("august" in text, "the transcript does not say August")
    _expect("purchase order" in text, "the transcript does not say purchase order")
    return f"transcribed with {body.get('transcription_model')}"


def check_vision_extract(client) -> str:
    """Vision Extractor: the order number is read from an image of the order (no text layer)."""
    models = _server_models(client)
    default = next((m for m in models["models"] if m["id"] == models["default"]), None)
    if default is None:
        raise Skip("the deployment has no model credentials")
    if not default["vision"]:
        raise Skip(f"the default model {default['model']} reads no images")
    schema = _json(
        client.post("/extract-vision/generate-schema", json={"user_requirements": PO_NUMBER_TASK}),
        "POST /extract-vision/generate-schema",
    )
    body = _json(
        client.post(
            "/extract-vision",
            files={"files": ("order.png", _png(PURCHASE_ORDER), "image/png")},
            data={
                "user_requirements": PO_NUMBER_TASK,
                "schema_id": schema["schema_id"],
                "reasoning_effort": "low",
            },
        ),
        "POST /extract-vision",
    )
    evidence = json.dumps(body["data"])
    _expect("PO-7741" in evidence, "the extracted data does not contain PO-7741")
    return f"order number read from an image, model {body['model']}"


def check_rag(client) -> str:
    """RAG: two documents indexed, the answer cites the right one, the collection deleted."""
    files = [
        ("files", (name, _pdf(text), "application/pdf")) for name, text in RAG_DOCUMENTS.items()
    ]
    index = _json(
        client.post("/rag/index", files=files, data={"parser_choice": "pymupdf"}), "POST /rag/index"
    )
    collection_id = index["collection_id"]
    try:
        indexed = {
            document["filename"]
            for document in index["documents"]
            if document["status"] == "indexed" and document["chunk_count"] > 0
        }
        _expect(
            indexed == set(RAG_DOCUMENTS),
            f"indexed {sorted(indexed)}, not both documents: {index.get('error')}"[:160],
        )
        # The page asks through the stream, whose result cites only the sources used.
        result = _stream_result(
            client.post(
                "/rag/query/stream",
                data={"question": RAG_QUESTION, "collection_id": collection_id, "top_k": "3"},
            ),
            "POST /rag/query/stream",
        )
        _expect("36" in result["answer"], "the answer does not give the 36-month warranty")
        cited = sorted({source["document_name"].lower() for source in result["sources"]})
        _expect(
            bool(cited) and all("northwind" in name for name in cited),
            f"the answer cites {cited}, not only the warranty document",
        )
    finally:
        cleared = client.delete(f"/rag/clear/{collection_id}")
    _expect(cleared.status_code == 200, f"DELETE /rag/clear returned HTTP {cleared.status_code}")
    # The clear answers 200 whether or not it dropped anything; the status tells.
    status = _json(client.get(f"/rag/status/{collection_id}"), "GET /rag/status")
    _expect(status["collection_id"] is None, "the collection is still there after the clear")
    return "answer cites the warranty document, collection deleted"


def check_postgres_agent(client) -> str:
    """Postgres Agent: one read-only question about the demo tables is answered from the data."""
    status = _json(client.get("/postgres-agent/status"), "GET /postgres-agent/status")
    if not status["database_configured"]:
        raise Skip("no demo database (DATABASE_URL is not set)")
    answer = _json(
        client.post(
            "/postgres-agent/ask",
            json={"question": "What is the total amount of all orders?"},
        ),
        "POST /postgres-agent/ask",
    )
    _expect(answer["succeeded"] is True, f"the question failed: {answer.get('error')}"[:160])
    sql = (answer.get("sql") or "").lstrip().lower()
    _expect(sql.startswith(("select", "with")), "the agent's SQL is not a query")
    # The query's result and the answer the page shows must each give the total.
    values = [value for row in answer["rows"] for value in row.values()]
    _expect(
        any(_number(value) == 1891.4 for value in values),
        f"the query returned {len(values)} values, none the total 1891.40",
    )
    _expect(
        "1891.4" in answer["answer"].replace(",", "").replace(" ", ""),
        "the answer does not give the total, 1891.40",
    )
    return "total of the demo orders 1891.40"


def _number(value) -> float | None:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def check_web_scraper(client) -> str:
    """Web Scraper: one page of an allowed site of ours is fetched and read (no model call)."""
    sites = _json(client.get("/web-scraper/sites"), "GET /web-scraper/sites")
    allowed = sites["allowed_domains"]
    if not allowed:
        raise Skip("web scraping is off (WEB_SCRAPER_ALLOWED_DOMAINS is not set)")
    docs_host = DOCS_SITE.split("/")[2]
    if any(docs_host == domain or docs_host.endswith(f".{domain}") for domain in allowed):
        url = DOCS_SITE
    elif sites["sites"]:
        url = sites["sites"][0]["url"]
    else:
        url = f"https://{allowed[0]}/"
    events = _stream(
        client.post("/web-scraper/run", json={"url": url, "max_pages": 1, "max_depth": 0}),
        "POST /web-scraper/run",
    )
    pages = [data for kind, data in events if kind == "page"]
    _expect(len(pages) == 1, f"{len(pages)} pages came back, expected 1")
    _expect(pages[0]["word_count"] > 20, f"the page has {pages[0]['word_count']} words")
    return f"{pages[0]['word_count']} words from {url}"


def check_video_search(client) -> str:
    """Video Search: a search for an indexed video's title finds segments of that video."""
    status = _json(client.get("/video-search/status"), "GET /video-search/status")
    if not status["database_connected"]:
        raise Skip("no video database (DATABASE_URL is not set or not reachable)")
    if not status["total_segments"]:
        raise Skip("no video is indexed")
    videos = _json(client.get("/video-search/videos"), "GET /video-search/videos")
    _expect(bool(videos), "the status counts segments but no video is listed")
    video = videos[0]
    body = _json(
        client.post(
            "/video-search/search",
            data={"query": video["video_title"], "top_k": "3", "video_id": video["video_id"]},
        ),
        "POST /video-search/search",
    )
    hits = [result for result in body["results"] if result["video_id"] == video["video_id"]]
    _expect(bool(hits), f"a search for {video['video_title']!r} found none of its segments")
    return f"{status['total_videos']} videos, search found {len(hits)} segments"


CHECKS: dict[str, Callable] = {
    "health": check_health,
    "model_settings": check_model_settings,
    "parse_pdf": check_parse_pdf,
    "schema_generator": check_schema_generator,
    "extract": check_extract,
    "pipeline_text": check_pipeline_text,
    "classify": check_classify,
    "llm_judge": check_llm_judge,
    "tabular_agent": check_tabular_agent,
    "ai_act_screening": check_ai_act_screening,
    "text_to_speech": check_text_to_speech,
    "transcribe": check_transcribe,
    "vision_extract": check_vision_extract,
    "rag": check_rag,
    "postgres_agent": check_postgres_agent,
    "web_scraper": check_web_scraper,
    "video_search": check_video_search,
}

# Which check covers each module in routers/.
ROUTER_CHECKS: dict[str, str] = {
    "ai_act_screening": "ai_act_screening",
    "classifier": "classify",
    "extractor": "extract",
    "llm_judge": "llm_judge",
    "model_settings": "model_settings",
    "parser": "parse_pdf",
    "pipeline": "pipeline_text",
    "postgres_agent": "postgres_agent",
    "rag": "rag",
    "schema_generator": "schema_generator",
    "tabular_agent": "tabular_agent",
    "text_to_speech": "text_to_speech",
    "transcriber": "transcribe",
    "video_search": "video_search",
    "vision_extractor": "vision_extract",
    "web_scraper": "web_scraper",
}

# The modules in routers/ without a check of their own, and why.
_REPORT_RUN = (
    "several minutes and dozens of model calls per run, too slow and costly for every "
    "rollout; the library's release smoke (scripts/release_smoke.py) runs the report writer"
)
NO_CHECK: dict[str, str] = {
    "diary": (
        "a recording through the Transcriber and an extraction, which transcribe and extract "
        "check; its own part is the streamed steps and the PDF, a run of a minute or more"
    ),
    "dental_transcription": (
        "the Transcriber, which transcribe checks, on the example dental video; a run "
        "streams for minutes"
    ),
    "luvata_order": (
        "needs a multi-page order PDF and a price list and parses them with Docling or a "
        "vision model for one to two minutes; its parsing and extraction steps are what "
        "parse_pdf, vision_extract and extract check"
    ),
    "report_writer": _REPORT_RUN,
    "report_writer_v2": _REPORT_RUN,
    "source_normalizer": f"the first stage of the report writer v2: {_REPORT_RUN}",
    "knowledge_curator": f"the second stage of the report writer v2: {_REPORT_RUN}",
    "knowledge_synthesis": f"the last stage of the report writer v2: {_REPORT_RUN}",
    "solution_wizard": (
        "a Claude Agent SDK session with shell tools for one signed-in user with wizard "
        "access; a turn takes minutes and costs dollars, and Solution Wizard v2 has its "
        "own acceptance workflow"
    ),
}


def run_checks(
    client, names: list[str], attempts: int = ATTEMPTS, strict: bool = False
) -> list[dict]:
    """Run the named checks in order and return one report entry per check.

    A skipped check has ``skipped`` set; it counts as passed unless ``strict``. Speech
    made in the run is kept for the run only.
    """
    _speech.clear()
    try:
        return [_run_check(client, name, attempts, strict) for name in names]
    finally:
        _speech.clear()


def _run_check(client, name: str, attempts: int, strict: bool) -> dict:
    entry: dict = {"check": name, "ok": False, "skipped": False, "attempts": 0}
    started = time.monotonic()
    for attempt in range(1, attempts + 1):
        entry["attempts"] = attempt
        try:
            entry["detail"] = CHECKS[name](client)
            entry["ok"] = True
            break
        except Skip as skip:
            # A missing service stays missing: no second attempt.
            entry["skipped"] = True
            entry["ok"] = not strict
            entry["detail"] = f"skipped: {skip}"[:200]
            break
        except AssertionError as error:
            entry["detail"] = str(error)[:200]
        except Exception as error:  # noqa: BLE001 - a crash is a failed check, not a crash
            # The message may quote a provider reply; the type is enough to find it.
            entry["detail"] = f"{type(error).__name__} raised"
    entry["seconds"] = round(time.monotonic() - started, 1)
    return entry


def summary(report: list[dict]) -> str:
    """One line: how many passed, how many were skipped, which failed, how long it took."""
    failed = [entry["check"] for entry in report if not entry["ok"]]
    skipped = sum(1 for entry in report if entry.get("skipped") and entry["ok"])
    passed = len(report) - len(failed) - skipped
    seconds = sum(entry["seconds"] for entry in report)
    return (
        f"{passed} of {len(report)} checks passed"
        + (f", {skipped} skipped" if skipped else "")
        + (f"; failed: {', '.join(failed)}" if failed else "")
        + f" ({seconds:.0f} s)"
    )


def format_report(report: list[dict]) -> str:
    lines = []
    for entry in report:
        if not entry["ok"]:
            status = "FAIL"
        elif entry.get("skipped"):
            status = "SKIP"
        else:
            status = "PASS"
        retried = f" (attempt {entry['attempts']})" if entry["attempts"] > 1 else ""
        lines.append(
            f"{status}  {entry['check']:<18} {entry['seconds']:>6.1f}s  {entry['detail']}{retried}"
        )
    lines.append(summary(report))
    return "\n".join(lines)


def report_to_ops(report: list[dict], message: str | None = None) -> bool:
    """Send the result to GAIK ops: an ``error`` event when a check failed, else a ``log``.

    Synchronous and best effort: the start-up run ends right after it. Returns whether
    GAIK ops took the event. Only check names, status, attempts and timings go out, and
    a skip's reason, which is the check's own text: a failure's reason can quote a model
    answer, so it stays in the pod log.
    """
    url = os.getenv("OPS_URL", "").rstrip("/")
    key = os.getenv("OPS_INGEST_KEY", "")
    if not url or not key:
        return False
    failed = any(not entry["ok"] for entry in report)
    commit = os.getenv("OPENSHIFT_BUILD_COMMIT", "")[:12]
    data: dict = {
        "smoke": [
            {
                **{k: entry[k] for k in ("check", "ok", "skipped", "attempts", "seconds")},
                **({"reason": entry["detail"]} if entry["skipped"] else {}),
            }
            for entry in report
        ]
    }
    if commit:
        data["commit"] = commit
    try:
        import httpx

        response = httpx.post(
            f"{url}/api/ingest",
            headers={"authorization": f"Bearer {key}"},
            json={
                "app": "gaik-demo-api",
                "kind": "error" if failed else "log",
                "level": "error" if failed else "info",
                "message": message or f"Smoke test after start: {summary(report)}",
                "data": data,
            },
            timeout=10,
            follow_redirects=False,
        )
        return response.status_code == 200
    except Exception:  # noqa: BLE001 - reporting must never fail the run
        return False


def _wait_for_health(client, seconds: float) -> bool:
    """Poll /health until it answers 200, for at most ``seconds``."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            if client.get("/health").status_code == 200:
                return True
        except Exception:  # noqa: BLE001 - the server is not listening yet
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(5)


def _load_app():
    """The API image runs from api/ (``main``); a checkout runs from toolkit_demo_app/."""
    try:
        from main import app
    except ImportError:
        from api.main import app
    return app


def _names(text: str) -> list[str]:
    return [name.strip() for name in text.split(",") if name.strip()]


def user_headers(url: str) -> dict[str, str]:
    """The headers of a run against ``url``: its user, unless the API is in this pod."""
    from urllib.parse import urlsplit

    inside = urlsplit(url).hostname in {"127.0.0.1", "::1", "localhost"}
    return {} if inside else {"x-gaik-user": SMOKE_USER}


def _run(args, names: list[str]) -> list[dict]:
    if args.url:
        import httpx

        # A header only when there is one: the pod's own run passes none.
        named = {"headers": user_headers(args.url)} if user_headers(args.url) else {}
        with httpx.Client(base_url=args.url, timeout=REQUEST_TIMEOUT_SECONDS, **named) as client:
            if args.on_start and not _wait_for_health(client, START_WAIT_SECONDS):
                return [
                    {
                        "check": "health",
                        "ok": False,
                        "skipped": False,
                        "attempts": 1,
                        "seconds": float(START_WAIT_SECONDS),
                        "detail": f"the server did not answer /health in {START_WAIT_SECONDS} s",
                    }
                ]
            return run_checks(client, names, strict=args.strict)

    from fastapi.testclient import TestClient

    with TestClient(_load_app()) as client:
        return run_checks(client, names, strict=args.strict)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Live smoke test of the demo API's use cases.")
    parser.add_argument("--list", action="store_true", help="print the check names and exit")
    parser.add_argument("--only", default="", help="comma-separated check names to run")
    parser.add_argument("--except", dest="leave_out", default="", help="checks to leave out")
    parser.add_argument("--url", help="send the requests to this running API instead")
    parser.add_argument("--strict", action="store_true", help="count a skipped check as failed")
    parser.add_argument("--json", dest="json_path", help="write the report to this file")
    parser.add_argument(
        "--on-start",
        action="store_true",
        help="the API image's start-up run: wait for the local server, run strictly, "
        "report to GAIK ops; only where GAIK ops reporting is set up",
    )
    args = parser.parse_args(argv)

    if args.list:
        print("\n".join(CHECKS))
        return 0
    if args.on_start:
        setting = os.getenv("DEMO_SMOKE_ON_START", "").strip()
        if setting.lower() in {"0", "false", "no", "off"}:
            print(f"Smoke test after start: off (DEMO_SMOKE_ON_START={setting})")
            return 0
        if not (os.getenv("OPS_URL") and os.getenv("OPS_INGEST_KEY")):
            print("Smoke test after start: off (no GAIK ops reporting to show the result)")
            return 0
        args.url = args.url or LOCAL_API
        args.strict = True
        args.leave_out = ",".join(
            [*_names(args.leave_out), *_names(os.getenv("DEMO_SMOKE_EXCEPT", ""))]
        )
    names = _names(args.only) or list(CHECKS)
    leave_out = _names(args.leave_out)
    if "text_to_speech" in leave_out:
        # transcribe makes its speech with the TTS route: leaving TTS out leaves it out too.
        leave_out.append("transcribe")
    unknown = [name for name in [*names, *leave_out] if name not in CHECKS]
    names = [name for name in names if name not in leave_out]
    if unknown or not names:
        problem = f"Unknown checks: {', '.join(unknown)}" if unknown else "No check selected"
        print(f"{problem}. Known: {', '.join(CHECKS)}")
        if args.on_start:
            # A typo in DEMO_SMOKE_EXCEPT must not pass for a healthy rollout.
            entry = {"check": "selection", "ok": False, "skipped": False, "attempts": 1}
            report_to_ops(
                [{**entry, "seconds": 0.0, "detail": problem}],
                message=f"Smoke test after start did not run: {problem[:200]}",
            )
        return 2

    report = _run(args, names)
    print(format_report(report), flush=True)
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
    if args.on_start and not report_to_ops(report):
        print("Smoke test after start: GAIK ops did not take the result", flush=True)
    return 0 if all(entry["ok"] for entry in report) else 1


if __name__ == "__main__":
    sys.exit(main())
