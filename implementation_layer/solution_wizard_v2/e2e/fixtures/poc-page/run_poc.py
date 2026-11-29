"""Stand-in entrypoint for the PoC page's browser tests (e2e/poc-page.spec.ts).

Writes, for the view named in view.txt beside it, the files a real PoC of that
kind writes. The review keeps its state in POC_STATE_DIR, as the page gives it.
Synthetic data only.
"""

import json
import os
from pathlib import Path

here = Path(__file__).parent
sample = here / "sample_input"
out = here / "output"
out.mkdir(exist_ok=True)
view = (here / "view.txt").read_text(encoding="utf-8").strip()
state = Path(os.environ.get("POC_STATE_DIR") or here / "state")
state.mkdir(parents=True, exist_ok=True)


def write(name: str, data) -> None:
    (out / name).write_text(json.dumps(data), encoding="utf-8")


if view == "extraction":
    record = {
        "supplier_name": "Lakeside Cleaning",
        "invoice_number": "LCS-7781",
        "due_date": None,
        "reference": "77810",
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
    done = state / "done"
    decisions = sample / "decisions.json"
    if decisions.exists():
        answer = json.loads(decisions.read_text(encoding="utf-8"))
        # Applied only while that decision is open, and only once.
        if answer.get("decision_id") == "dec_case1_v1" and not done.exists():
            done.write_text("1", encoding="utf-8")
            with open(state / "completions.txt", "a", encoding="utf-8") as fh:
                fh.write("x")
    if done.exists():
        record["due_date"] = "2026-12-05"
    else:
        write(
            "LCS-7781_pending_decision.json",
            {
                "decision_id": "dec_case1_v1",
                "item": "invoice.pdf",
                "case_id": "CASE-1",
                "status": "on_hold_missing_information",
                "missing_fields": ["due_date"],
                "questions": [
                    {
                        "id": "clarify",
                        "question": "Ask the supplier for the due date?",
                        "answer_key": "confirm_clarification_request",
                        "kind": "confirm",
                    }
                ],
            },
        )
    write("invoice_result.json", record)
    write("invoice_source_trace.json", {"sources": sources})
    completions = state / "completions.txt"
    write(
        "completions.json", {"count": len(completions.read_text()) if completions.exists() else 0}
    )
elif view == "synthesis":
    (out / "report.md").write_text(
        "# Summary\n\nThe two policies agree."
        '<img src=x onerror="window.__poc_xss=1">\n\n## Details\n\nMore text.\n',
        encoding="utf-8",
    )
    write("sources.json", [{"title": "Leave policy", "document": "policy-leave.pdf", "page": 2}])
    (out / "report.docx").write_bytes(b"PK\x03\x04 synthetic")
elif view == "access-plain":
    # As an agent-wired pipeline may write it: no "query", sources instead of citations.
    write(
        "result.json",
        {"answer": "Plain answer.", "sources": [{"document": "doc.pdf", "page": 3}]},
    )
elif view == "access":
    question_file = sample / "question.txt"
    question = question_file.read_text(encoding="utf-8").strip() if question_file.exists() else ""
    write(
        "query_result.json",
        {
            "query": question,
            "answer": "Answer to: " + question,
            "citations": [{"document": "doc.pdf", "page": 2, "quote": "quoted text"}],
        },
    )
print("Wrote the result")
