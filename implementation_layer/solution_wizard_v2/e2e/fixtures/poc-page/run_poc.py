"""Stand-in entrypoint for the PoC page's browser tests (e2e/poc-page.spec.ts).

Writes, for the view named in view.txt beside it, the files a real PoC of that
kind writes.
Synthetic data only.
"""

import json
from pathlib import Path

here = Path(__file__).parent
sample = here / "sample_input"
out = here / "output"
out.mkdir(exist_ok=True)
view = (here / "view.txt").read_text(encoding="utf-8").strip()


def write(name: str, data) -> None:
    (out / name).write_text(json.dumps(data), encoding="utf-8")


if view == "extraction":
    record = {
        "supplier_name": "Lakeside Cleaning",
        "invoice_number": "LCS-7781",
        "due_date": None,
        "reference": "77810",
        "line_items": [
            {"description": "Window cleaning, ground floor and stairwell", "amount": 120},
            {"description": "Carpet wash, meeting rooms", "amount": 80},
        ],
    }
    sources = [
        {
            "record": 0,
            "field": "invoice_number",
            "quote": "Invoice number: LCS-7781",
            "document": "invoice.pdf",
            "page": 1,
            "verdict": "verified",
        }
    ]
    # A run that waits for a person writes what is pending; the page lists the file.
    write(
        "LCS-7781_pending_decision.json",
        {
            "item": "invoice.pdf",
            "status": "on_hold_missing_information",
            "missing_fields": ["due_date"],
        },
    )
    write("invoice_result.json", record)
    write("invoice_source_trace.json", {"sources": sources})
elif view == "synthesis":
    (out / "report.md").write_text(
        "# Summary\n\nThe two policies agree."
        '<img src=x onerror="window.__poc_xss=1">\n\n'
        "Unresolved: the leave policy says 25 days, the handbook 20 days.\n\n"
        "Approval goes through the manager. (missing: approval route)\n\n"
        "## Details\n\nMore text.\n",
        encoding="utf-8",
    )
    write("sources.json", [{"title": "Leave policy", "document": "policy-leave.pdf", "page": 2}])
    (out / "report.docx").write_bytes(b"PK\x03\x04 synthetic")
elif view == "synthesis-sample":
    # A run that keeps a sample report beside its own: the page shows report.md.
    (out / "a_sample_report.md").write_text(
        "# Sample\n\nThis is the sample report the solution was shown.\n", encoding="utf-8"
    )
    (out / "report.md").write_text(
        "# Findings\n\n"
        "The leave days differ. Unresolved: the policy says 25 days, the handbook 20.\n\n"
        "- Approval: the manager approves.\n"
        "- Unresolved: the policy names HR, the handbook the team lead.\n",
        encoding="utf-8",
    )
elif view == "access-plain":
    # As an agent-wired pipeline may write it: no "query", sources instead of citations.
    write(
        "result.json",
        {"answer": "Plain answer.", "sources": [{"document": "doc.pdf", "page": 3}]},
    )
elif view == "access":
    question_file = sample / "question.txt"
    question = question_file.read_text(encoding="utf-8").strip() if question_file.exists() else ""
    if "unreadable" in question:
        # A result the page cannot read as an answer.
        write("query_result.json", {"status": "done"})
        print("Wrote the result")
        raise SystemExit(0)
    write(
        "query_result.json",
        {
            "query": question,
            "answer": "Answer to: " + question,
            "citations": [{"document": "doc.pdf", "page": 2, "quote": "quoted text"}],
        },
    )
print("Wrote the result")
