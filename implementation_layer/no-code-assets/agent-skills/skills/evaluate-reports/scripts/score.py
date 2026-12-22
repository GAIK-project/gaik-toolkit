#!/usr/bin/env python3
"""Compute the scores from the verdicts and write the result files. No model is called.

  python score.py --work WORK [--out FOLDER] [--title TITLE]

Each criterion is 10 x passed / checked. The overall score is the plain average of the
criteria that apply. Writes evaluation.json and evaluation.md to FOLDER (default: WORK).
"""

from __future__ import annotations

import argparse
from pathlib import Path

from common import CRITERIA, fail, read_json, run_cli, write_json

NAMES = {
    "faithfulness": "Faithfulness",
    "coverage": "Coverage",
    "template": "Template adherence",
    "instructions": "Instructions",
    "citations": "Citations",
    "clarity": "Clarity",
}
UNITS = {
    "faithfulness": "statements supported by the sources",
    "coverage": "checklist facts included",
    "template": "template rules met",
    "instructions": "instructions followed",
    "citations": "statements with a citation that supports them",
    "clarity": "clarity questions passed",
}


def score(rules: dict, judged: dict) -> dict:
    passed = {
        "faithfulness": [
            i["verdict"] == "supported"
            for i in judged["faithfulness"]
            if i["verdict"] != "no_claim"
        ],
        "coverage": [i["verdict"] == "included" for i in judged["coverage"]],
        "template": [i["passed"] for i in rules["template"] or []],
        "instructions": [i["verdict"] for i in judged["instructions"] or []],
        "citations": [i["verdict"] for i in judged["citations"] or []],
        "clarity": [i["verdict"] for i in judged["clarity"]],
    }
    criteria = {}
    for name in CRITERIA:
        checks = passed[name]
        value = 10 * sum(checks) / len(checks) if checks else None
        criteria[name] = {"score": value, "passed": sum(checks), "checked": len(checks)}
    used = [c["score"] for c in criteria.values() if c["score"] is not None]
    blocking = [
        f"Critical fact contradicted: {i['fact']}"
        for i in judged["coverage"]
        if i["critical"] and i["verdict"] == "contradicted"
    ]
    blocking += [f"Required section missing: {title}" for title in rules["missing_sections"]]
    judged_items = [
        i["votes"]
        for name in ("faithfulness", "coverage", "instructions", "citations", "clarity")
        for i in judged[name] or []
        if i["votes"]
    ]
    return {
        "overall": round(sum(used) / len(used), 1),
        "result": "needs correction" if blocking else "pass",
        "blocking": blocking,
        "criteria": {
            k: {**v, "score": None if v["score"] is None else round(v["score"], 1)}
            for k, v in criteria.items()
        },
        "unanimous": round(sum(len(set(v)) == 1 for v in judged_items) / len(judged_items), 3),
    }


def cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def markdown(title: str, scores: dict, rules: dict, judged: dict) -> str:
    judge = judged["judge"]
    lines = [f"# Evaluation: {title}", ""]
    lines += [f"**Overall: {scores['overall']} / 10 — {scores['result']}**", ""]
    lines += [f"- {reason}" for reason in scores["blocking"]] + ([""] if scores["blocking"] else [])
    if not judged["checklist"]["approved"]:
        lines += ["The checklist behind this evaluation has not been approved by a person.", ""]
    lines += ["| Criterion | Score | Basis |", "|---|---:|---|"]
    for name, item in scores["criteria"].items():
        value = "N/A" if item["score"] is None else f"{item['score']:.1f}"
        basis = f"{item['passed']} of {item['checked']} {UNITS[name]}"
        lines.append(f"| {NAMES[name]} | {value} | {basis if item['checked'] else 'not used'} |")
    lines += ["", "## What to look at", ""]
    before = len(lines)

    def table(name: str, head: list[str], rows: list[list[str]]) -> None:
        if rows:
            lines.extend([f"### {name}", "", "| " + " | ".join(head) + " |"])
            lines.append("|" + "---|" * len(head))
            lines.extend("| " + " | ".join(cell(c) for c in row) + " |" for row in rows)
            lines.append("")

    label = {"contradicted": "contradicted", "not_found": "not in the sources"}
    table("Faithfulness", ["Section", "Statement", "Verdict", "Why"], [
        [i["section"], i["text"], label[i["verdict"]],
         i.get("reason", "") + (f" Source: “{i['quote']}” ({i['source']})"
                                if i["verdict"] == "contradicted" and i.get("quote") else "")]
        for i in judged["faithfulness"] if i["verdict"] in label
    ])  # fmt: skip
    table("Coverage", ["Fact", "Critical", "Verdict", "Why"], [
        [i["fact"], "yes" if i["critical"] else "", i["verdict"], i.get("reason", "")]
        for i in judged["coverage"] if i["verdict"] != "included"
    ])  # fmt: skip
    table("Template adherence", ["Rule", "Found"], [
        [i["rule"], i["detail"]] for i in rules["template"] or [] if not i["passed"]
    ])  # fmt: skip
    table("Instructions", ["Section", "Instruction", "Why"], [
        [i["section"], i["check"], i.get("reason", "")]
        for i in judged["instructions"] or [] if not i["verdict"]
    ])  # fmt: skip
    table("Citations", ["Section", "Statement", "Cited", "Why"], [
        [i["section"], i["text"], "; ".join(i["cited"]), i.get("reason", "")]
        for i in judged["citations"] or [] if not i["verdict"]
    ])  # fmt: skip
    table("Clarity", ["Question", "Example", "Why"], [
        [i["question"], i.get("quote", ""), i.get("reason", "")]
        for i in judged["clarity"] if not i["verdict"]
    ])  # fmt: skip
    if len(lines) == before:
        lines += ["Every check passed.", ""]
    lines += [
        f"Judge: {judge['model']} ({judge['provider']}), {judge['votes']} votes per question; "
        f"all votes agreed on {scores['unanimous']:.0%} of the questions.",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--work", required=True)
    parser.add_argument("--out")
    parser.add_argument("--title")
    args = parser.parse_args()
    work = Path(args.work)
    data = read_json(work / "prepared.json")
    rules, judged = read_json(work / "rules.json"), read_json(work / "judged.json")
    if not data["fingerprint"] == rules["fingerprint"] == judged["fingerprint"]:
        fail("the files are from different versions of the report; run the scripts again in order")
    scores = score(rules, judged)
    out = Path(args.out) if args.out else work
    title = args.title or data["report"]
    details = {k: judged[k] for k in ("faithfulness", "coverage", "instructions", "citations",
                                      "clarity")}  # fmt: skip
    write_json(out / "evaluation.json", {
        "title": title, **scores, "judge": judged["judge"], "checklist": judged["checklist"],
        "details": {**details, "template": rules["template"]},
    })  # fmt: skip
    text = markdown(title, scores, rules, judged)
    (out / "evaluation.md").write_text(text, encoding="utf-8", newline="\n")
    print(text.split("## What to look at")[0])


if __name__ == "__main__":
    run_cli(main)
