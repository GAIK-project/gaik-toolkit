"""The parse endpoint must answer with the status it chose, not a blanket 500.

Found against production: a 400 raised inside the handler's try block (wrong
file type for the multimodal parser, too many pages for a vision parser) came
back as a 500, and a DOCX the remote HH Parser rejected fell back to PyMuPDF,
which reads PDFs only, so the user saw "Only PDF files are supported" as a 500.
"""

from __future__ import annotations

import fitz
import pytest
from api.routers import parser as route
from api.utils.errors import UNREADABLE_PDF, is_unreadable_pdf
from fastapi import FastAPI
from fastapi.testclient import TestClient
from gaik.software_components.parsers import docling_api_client

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(route.router, prefix="/parse")
    return TestClient(app)


def _pdf(pages: int) -> bytes:
    document = fitz.open()
    for number in range(pages):
        document.new_page().insert_text((72, 72), f"Page {number + 1}")
    return document.tobytes()


def _minimal_docx() -> bytes:
    """The two parts a DOCX's content check looks for; no parser opens it here."""
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
    return buffer.getvalue()


def _post(client: TestClient, name: str, content: bytes, mime: str, parser_type: str):
    return client.post(
        "/parse",
        files={"file": (name, content, mime)},
        data={"parser_type": parser_type},
    )


def test_a_400_raised_inside_the_handler_stays_a_400(client: TestClient) -> None:
    response = _post(client, "long.pdf", _pdf(11), "application/pdf", "vision")

    assert response.status_code == 400
    assert "Received 11 pages" in response.json()["detail"]


def test_docx_the_hh_parser_rejects_is_not_handed_to_pymupdf(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Failing:
        def __init__(self, **_kwargs) -> None:
            pass

        def parse_document(self, _path):
            raise RuntimeError("MarkItDown conversion failed")

    monkeypatch.setenv("DOCLING_API_BASE", "https://hh-parser.invalid")
    monkeypatch.setenv("DOCLING_API_PASSWORD", "unused")
    monkeypatch.setattr(docling_api_client, "DoclingApiClientParser", Failing)

    response = _post(client, "a.docx", _minimal_docx(), DOCX_MIME, "docling_api")

    assert response.status_code == 502
    detail = response.json()["detail"]
    assert "error id" in detail and "MarkItDown" not in detail


def test_docx_without_the_hh_parser_says_so(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DOCLING_API_BASE", raising=False)
    monkeypatch.delenv("DOCLING_API_PASSWORD", raising=False)

    response = _post(client, "a.docx", _minimal_docx(), DOCX_MIME, "docling_api")

    assert response.status_code == 503


def test_a_pdf_still_falls_back_to_pymupdf(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DOCLING_API_BASE", raising=False)
    monkeypatch.delenv("DOCLING_API_PASSWORD", raising=False)

    response = _post(client, "one.pdf", _pdf(1), "application/pdf", "docling_api")

    assert response.status_code == 200
    body = response.json()
    assert "Page 1" in body["text_content"]
    assert body["metadata"]["parser"] == "pymupdf"


def test_output_shows_the_uploaded_name_not_the_temporary_one(client, monkeypatch) -> None:
    from pathlib import Path

    class NamingParser:
        def parse_document(self, path):
            # The HH Parser puts the name of the file it was given in the output.
            return {
                "text_content": f"# {Path(path).name}\n\nBody",
                "metadata": {"source": Path(path).name, "pages": 1},
            }

    monkeypatch.setattr("gaik.software_components.parsers.PyMuPDFParser", NamingParser)

    response = _post(client, "my report.pdf", _pdf(1), "application/pdf", "pymupdf")

    body = response.json()
    assert body["text_content"].startswith("# my report.pdf")
    assert body["metadata"] == {"source": "my report.pdf", "pages": 1}


def test_multimodal_parser_returns_its_html_page(client, monkeypatch) -> None:
    from types import SimpleNamespace

    created: dict = {}

    class FakeMultimodal:
        def __init__(self, **kwargs):
            created.update(kwargs)

        def parse(self, path):
            return SimpleNamespace(
                clean_markdown="# Title",
                html="<html><body><h1>Title</h1></body></html>",
                usage=None,
            )

    monkeypatch.setattr("gaik.software_components.parsers.MultimodalParser", FakeMultimodal)
    monkeypatch.setattr(route, "get_api_config", lambda: {"model": "m", "provider": "azure"})
    monkeypatch.setattr(route, "get_request_api_config", lambda: None)

    response = _post(client, "doc.pdf", _pdf(1), "application/pdf", "multimodal")

    assert response.status_code == 200
    assert response.json()["html"] == "<html><body><h1>Title</h1></body></html>"
    assert created["create_html"] is True


def test_other_parsers_return_no_html(client) -> None:
    response = _post(client, "doc.pdf", _pdf(1), "application/pdf", "pymupdf")

    assert "html" not in response.json()


def test_a_damaged_pdf_is_the_users_to_replace(client: TestClient, monkeypatch) -> None:
    class FileDataError(RuntimeError):
        """Named as PyMuPDF's: it keeps the file open on Windows until it is collected."""

    async def run_parser(*args, **kwargs):
        raise ValueError("PyMuPDF extraction failed") from FileDataError("/tmp/secret.pdf")

    monkeypatch.setattr(route, "run_parser", run_parser)

    response = _post(client, "broken.pdf", _pdf(1), "application/pdf", "pymupdf")

    assert response.status_code == 422
    assert response.json()["detail"] == UNREADABLE_PDF


def test_only_a_file_that_cannot_be_opened_is_called_damaged() -> None:
    assert not is_unreadable_pdf(ValueError("PDF has no text layer"))
    try:
        try:
            fitz.open(stream=b"%PDF-1.4 garbage", filetype="pdf")
        except Exception as exc:
            raise ValueError("wrapped") from exc
    except ValueError as wrapped:
        assert is_unreadable_pdf(wrapped)
