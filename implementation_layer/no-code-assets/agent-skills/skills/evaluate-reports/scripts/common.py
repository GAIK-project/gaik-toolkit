"""Helpers shared by the scripts of the evaluate-reports skill."""

from __future__ import annotations

import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

CRITERIA = ("faithfulness", "coverage", "template", "instructions", "citations", "clarity")
CITATION = re.compile(r"\[(?!\s*[xX ]?\])[^\[\]]+\](?!\()")


class EvalError(Exception):
    """A problem the user can fix; printed without a traceback."""


def fail(message: str) -> None:
    raise EvalError(message)


def run_cli(main: Any) -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        main()
    except EvalError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(2) from None


def read_json(path: Path) -> Any:
    if not path.is_file():
        fail(f"{path} not found")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as error:
        fail(f"{path} is not valid JSON: {error}")


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, indent=2, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def plain(text: str) -> str:
    """Lower-case words and numbers only, so layout and punctuation never decide a match."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"\b\d{1,3}(?:[\s,]\d{3})+\b", lambda m: re.sub(r"\D", "", m.group()), text)
    text = re.sub(r"(?<=\d)\.(?=\d)", "\u0001", text)
    text = re.sub(r"[^\w\u0001%$€£+]|_", " ", text)
    return " ".join(text.replace("\u0001", ".").split())


def contains(haystack: str, quote: str) -> bool:
    """Whether every part of the quote (parts are separated by ...) is in the text, in order."""
    parts = [p for p in (plain(p) for p in re.split(r"\.{3}|…", quote)) if p]
    if not parts or sum(len(p) for p in parts) < 2:
        return False
    text, start = f" {plain(haystack)} ", 0
    for part in parts:
        found = text.find(f" {part} ", start)
        if found < 0:
            return False
        start = found + len(part) + 1
    return True


def load_work(work: Path) -> dict[str, Any]:
    data = read_json(work / "prepared.json")
    for source in data["sources"]:
        path = work / "sources" / source["text"]
        if not path.is_file():
            fail(f"{path} is missing; run prepare.py again")
        source["content"] = path.read_text(encoding="utf-8")
    return data


def load_checklist(path: Path) -> dict[str, Any]:
    data = read_json(path)
    facts = data.get("facts") or []
    if not facts:
        fail(f"{path} has no facts")
    ids = [item.get("id") for item in facts + (data.get("instructions") or [])]
    if None in ids or len(ids) != len(set(ids)):
        fail("every fact and instruction in the checklist needs its own id")
    for fact in facts:
        if not fact.get("fact") or not fact.get("source"):
            fail(f"fact {fact['id']} needs 'fact' and 'source'")
    for item in data.get("instructions") or []:
        if not item.get("check"):
            fail(f"instruction {item['id']} needs 'check'")
    return data


def source_by_name(sources: list[dict], name: str) -> dict | None:
    """A source by its file name, with or without the extension; ignores case and paths."""
    wanted = plain(Path(name.strip()).name)
    for source in sources:
        if wanted in (plain(source["file"]), plain(Path(source["file"]).stem)):
            return source
    return None


def check_checklist_quotes(checklist: dict, sources: list[dict]) -> list[str]:
    """Problems with the checklist's own evidence. Facts marked absent need no quote."""
    problems = []
    for fact in checklist["facts"]:
        if fact.get("absent"):
            continue
        source = source_by_name(sources, fact["source"])
        if source is None:
            problems.append(f"{fact['id']}: no source is called {fact['source']!r}")
        elif not contains(source["content"], fact.get("quote") or ""):
            problems.append(f"{fact['id']}: the quote is not in {source['file']}")
    return problems
