"""Reads a PDF that a search cites, with the same checks as WebScraper.

WebScraper reads HTML only. Official sites often answer with a PDF (a benefit
guide, a report), and a quote from it can only be checked against its text. This
fetch goes through the scraper's own URL policy, robots.txt check, polite delay and
size limit, then extracts the text with PyMuPDF (``gaik[source-tracing]``).
"""

from __future__ import annotations

from datetime import UTC, datetime

from gaik.software_components.web_scraper import ScrapeError, WebScraper
from gaik.software_components.web_scraper.web_scraper import _normalized

from .models import FetchedPage

PDF_TYPES = {"application/pdf", "application/x-pdf"}
MAX_PDF_BYTES = 20_000_000
MAX_PDF_PAGES = 200


def fetch_pdf(scraper: WebScraper, url: str) -> FetchedPage:
    """Fetch a PDF inside the scraper's policy and return its text."""
    try:
        import pymupdf
    except ImportError as exc:
        raise ScrapeError(
            url, "reading a PDF needs PyMuPDF: pip install 'gaik[source-tracing]'"
        ) from exc
    current = _normalized(url)
    for _ in range(scraper.max_redirects + 1):
        scraper._check(current)
        response = scraper._get(current)
        try:
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    raise ScrapeError(current, f"HTTP {response.status_code} without a Location")
                current = _normalized(location, base=current)
                continue
            if response.status_code >= 400:
                raise ScrapeError(current, f"HTTP {response.status_code}")
            media = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if media not in PDF_TYPES:
                raise ScrapeError(current, f"not a PDF ({media or 'no content type'})")
            body = scraper._read(response, current, max(scraper.max_page_bytes, MAX_PDF_BYTES))
        finally:
            response.close()
        try:
            with pymupdf.open(stream=body, filetype="pdf") as doc:
                title = (doc.metadata or {}).get("title") or None
                pages = [doc[i].get_text() for i in range(min(len(doc), MAX_PDF_PAGES))]
        except Exception as exc:  # noqa: BLE001 - a broken PDF is one unreadable source
            raise ScrapeError(current, f"the PDF could not be read ({type(exc).__name__})") from exc
        text = "\n\n".join(p.strip() for p in pages if p.strip())
        if not text:
            raise ScrapeError(current, "the PDF has no text layer")
        heading = title or current
        return FetchedPage(
            url=url,
            final_url=current,
            title=title,
            text=f"# {heading}\n\nSource: {current}\n\n{text}\n",
            fetched_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
    raise ScrapeError(url, f"more than {scraper.max_redirects} redirects")
