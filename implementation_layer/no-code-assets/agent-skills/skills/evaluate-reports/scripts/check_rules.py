#!/usr/bin/env python3
"""Check the approved checklist's evidence and the report's structure. No model is called.

  python check_rules.py --work WORK --checklist CHECKLIST [--template RULES]

Every source quote in the checklist must be in its source. Required sections are checked
always; the other template rules only with --template. Writes WORK/rules.json.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from common import (
    check_checklist_quotes,
    fail,
    load_checklist,
    load_work,
    plain,
    read_json,
    run_cli,
    write_json,
)
from prepare import MARK, mark_citations

SECTION_KEYS = {"title", "required", "min_words", "max_words", "format", "columns", "contains"}
RULE_KEYS = {"sections", "ordered", "allow_extra_sections", "max_words", "min_words", "contains"}


def words(text: str, names: list[str]) -> int:
    """Words without the citations, which would otherwise count against a length limit."""
    text = re.sub(MARK, " ", mark_citations(text, names)[0])
    return len(re.findall(r"\w+(?:[-'’.,]\w+)*", text))


def bare(title: str) -> str:
    """A heading without its number, for comparison."""
    return re.sub(r"^\d+(\.\d+)* ", "", plain(title) + " ").strip()


def section_text(sections: list[dict], index: int) -> str:
    """A section's text with its subsections."""
    text = sections[index]["text"]
    for later in sections[index + 1 :]:
        if later["level"] <= sections[index]["level"]:
            break
        text += f"{later['title']}\n{later['text']}"
    return text


def has_table(text: str, columns: list[str] | None) -> bool:
    lines = text.split("\n")
    for head, rule in zip(lines, lines[1:]):
        if "|" in head and re.match(r"^\s*\|?[\s:|-]*-{3,}[\s:|-]*$", rule):
            found = [plain(c) for c in head.strip().strip("|").split("|")]
            if not columns or found == [plain(c) for c in columns]:
                return True
    return False


def check_template(rules: dict, sections: list[dict], report: str, names: list[str]) -> list[dict]:
    if unknown := set(rules) - RULE_KEYS:
        fail(f"unknown template rules: {', '.join(sorted(unknown))}")
    results: list[dict] = []

    def add(rule: str, passed: bool, detail: str = "") -> None:
        results.append({"rule": rule, "passed": bool(passed), "detail": detail})

    def lengths(name: str, text: str, item: dict) -> None:
        count = words(text, names)
        if "min_words" in item:
            add(f"{name}: at least {item['min_words']} words", count >= item["min_words"],
                f"{count} words")  # fmt: skip
        if "max_words" in item:
            add(f"{name}: at most {item['max_words']} words", count <= item["max_words"],
                f"{count} words")  # fmt: skip

    titles = [bare(s["title"]) for s in sections]
    positions, expected = [], set()
    for item in rules.get("sections") or []:
        if unknown := set(item) - SECTION_KEYS:
            fail(f"unknown rules for section {item.get('title')!r}: {', '.join(sorted(unknown))}")
        name, key = item["title"], bare(item["title"])
        expected.add(key)
        present = key in titles
        if item.get("required", True):
            add(f"{name}: section is present", present)
        if not present:
            # Rules for a missing section cannot pass; an optional one is simply not checked.
            if item.get("required", True):
                for rule in ("min_words", "max_words", "format", "contains"):
                    if rule in item:
                        add(f"{name}: {rule}", False, "the section is missing")
            continue
        index = titles.index(key)
        positions.append(index)
        text = section_text(sections, index)
        lengths(name, text, item)
        if item.get("format") == "table":
            columns = item.get("columns")
            label = f" with columns {', '.join(columns)}" if columns else ""
            add(f"{name}: is a table{label}", has_table(text, columns))
        elif item.get("format") == "bullets":
            add(f"{name}: is a bulleted list", re.search(r"(?m)^\s*[-*+•]\s+\S", text))
        elif item.get("format") == "numbered":
            add(f"{name}: is a numbered list", re.search(r"(?m)^\s*\d+[.)]\s+\S", text))
        elif "format" in item:
            fail(f"{name}: format must be table, bullets or numbered")
        for phrase in item.get("contains") or []:
            add(f"{name}: contains “{phrase}”", plain(phrase) in plain(text))
    if rules.get("ordered", True) and expected:
        add("Sections are in the template's order", positions == sorted(positions))
    if not rules.get("allow_extra_sections", False) and expected:
        # The top-level title and subsections of expected sections are not extra sections.
        level = min((sections[p]["level"] for p in positions), default=1)
        extra = [
            s["title"]
            for s, t in zip(sections, titles)
            if t and s["level"] == level and t not in expected
        ]
        add("No sections outside the template", not extra, ", ".join(extra))
    lengths("Report", report, rules)
    for phrase in rules.get("contains") or []:
        add(f"Report contains “{phrase}”", plain(phrase) in plain(report))
    if not results:
        fail("the template file has no rules")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--work", required=True)
    parser.add_argument("--checklist", required=True)
    parser.add_argument("--template", help="approved template rules (JSON)")
    args = parser.parse_args()

    work = Path(args.work)
    data = load_work(work)
    checklist = load_checklist(Path(args.checklist))
    if problems := check_checklist_quotes(checklist, data["sources"]):
        fail("fix the checklist first:\n  " + "\n  ".join(problems))
    rules = read_json(Path(args.template)) if args.template else None
    names = [s["file"] for s in data["sources"]]
    template = None
    if rules is not None:
        template = check_template(rules, data["sections"], data["report_text"], names)
    titles = [bare(s["title"]) for s in data["sections"]]
    required = list(checklist.get("required_sections") or [])
    required += [s["title"] for s in (rules or {}).get("sections") or [] if s.get("required", True)]
    missing = [t for t in dict.fromkeys(required) if bare(t) not in titles]
    write_json(work / "rules.json", {
        "fingerprint": data["fingerprint"], "template": template, "missing_sections": missing,
    })  # fmt: skip
    print(f"checklist: {len(checklist['facts'])} facts, all quotes found in their sources")
    print(f"missing required sections: {', '.join(missing) or 'none'}")
    if template is None:
        print("template: none given, not scored")
    else:
        print(f"template: {sum(r['passed'] for r in template)} of {len(template)} rules passed")


if __name__ == "__main__":
    run_cli(main)
