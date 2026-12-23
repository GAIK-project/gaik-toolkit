#!/usr/bin/env python3
"""Turn the report and its sources into fixed text the other scripts use.

  python prepare.py --report REPORT --source FILE [--source FILE ...] --work WORK
                    [--provider P] [--language LANG]

Text and Markdown are read as they are. PDF, Word, spreadsheets, images and recordings are
converted with gaik's SourceNormalizer; images and recordings call a model. A folder given as
--source adds every file in it, or the sources of a ReportWriter run if it is that run's
workspace/normalized folder. The report is split into numbered statements by code, so the
same report always gives the same statements. Writes WORK/prepared.json and WORK/sources/.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

from common import CITATION, EvalError, digest, fail, plain, read_json, run_cli, write_json

TEXT = {".md", ".txt"}
MODEL_TYPES = {
    ".png", ".jpg", ".jpeg", ".webp", ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".webm", ".mp4",
    ".mpeg", ".mpga",
}  # fmt: skip
ABBREVIATIONS = {
    "e.g", "i.e", "etc", "approx", "ca", "no", "nr", "p", "pp", "vs", "mr", "mrs", "ms", "dr",
    "st", "fig", "ltd", "inc", "esim", "ks", "mm", "n", "klo", "s", "ns", "jne",
}  # fmt: skip
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+(.*)$")
RULE_LINE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
MARK = re.compile("\ue000(\\d+)\ue001")
TABLE_LINE = re.compile(r"^\s*\|?[\s:|-]*-{3,}[\s:|-]*$")


def mark_citations(text: str, names: list[str]) -> tuple[str, list[str]]:
    """Replace each citation with a mark, so its dots never end a sentence.

    A citation is text in square brackets, or text in parentheses that names a source file.
    """
    found: list[str] = []
    known = [plain(name) for name in names]

    def mark(match: re.Match) -> str:
        words = f" {plain(match.group())} "
        if match.group().startswith("(") and not any(f" {n} " in words for n in known):
            return match.group()
        found.append(match.group())
        return f"\ue000{len(found) - 1}\ue001"

    marked = re.sub(rf"{CITATION.pattern}|(?<!\])\((?:[^()]|\([^()]*\))+\)", mark, text)
    return marked, found


def split_sentences(text: str) -> list[str]:
    """Sentences of a paragraph; citations after the full stop stay with their sentence."""
    text = " ".join(text.split())
    sentences, start = [], 0
    for match in re.finditer(r"[.!?]+[\"'”’)*_]*(?:\s*\ue000\d+\ue001)*(?=\s+\S)", text):
        after = text[match.end() :].lstrip()
        if not re.match(r"[\"'“‘(*_]*[A-ZÅÄÖÉ0-9]", after):
            continue
        before = re.split(r"[\s(]", text[start : match.start()])[-1].lower()
        if match.group().startswith(".") and (
            before in ABBREVIATIONS or re.fullmatch(r"[a-zåäö]", before)
        ):
            continue
        sentences.append(text[start : match.end()].strip())
        start = match.end()
    sentences.append(text[start:].strip())
    return [s for s in sentences if s]


def table_cells(line: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def split_report(text: str, names: list[str]) -> tuple[list[dict], list[dict]]:
    """(sections, statements). A statement is a sentence or a table row."""
    sections: list[dict] = [{"title": "", "level": 0, "text": ""}]
    statements: list[dict] = []
    paragraph: list[str] = []
    found: list[str] = []
    block = 0

    def add(parts: list[str], kind: str) -> None:
        nonlocal block
        block += 1
        for part in parts:
            cited = [found[int(n)] for n in re.findall(MARK, part)]
            if not re.search(r"\w", re.sub(MARK, "", part)):
                # A citation on its own belongs to the statement before it.
                if cited and statements and statements[-1]["block"] == block:
                    statements[-1]["text"] += " " + " ".join(cited)
                    statements[-1]["citations"] += [c[1:-1].strip() for c in cited]
                continue
            statements.append(
                {
                    "id": f"S{len(statements) + 1:03d}",
                    "section": sections[-1]["title"],
                    "block": block,
                    "kind": kind,
                    "text": re.sub(MARK, lambda m: found[int(m.group(1))], part),
                    "citations": [c[1:-1].strip() for c in cited],
                }
            )

    def add_text(text: str, kind: str) -> None:
        nonlocal found
        marked, found = mark_citations(text, names)
        add([marked] if kind == "row" else split_sentences(marked), kind)

    def flush() -> None:
        if paragraph:
            add_text(" ".join(paragraph), "sentence")
            paragraph.clear()

    lines = text.replace("\r\n", "\n").split("\n")
    header: list[str] | None = None
    for number, line in enumerate(lines):
        following = lines[number + 1] if number + 1 < len(lines) else ""
        heading = HEADING.match(line)
        if heading:
            flush()
            header = None
            title = heading.group(2).strip(" *_")
            sections.append({"title": title, "level": len(heading.group(1)), "text": ""})
            continue
        sections[-1]["text"] += line + "\n"
        if "|" in line and (header is not None or TABLE_LINE.match(following)):
            flush()
            if header is None:
                header = [h.strip(" *") for h in table_cells(line)]
            elif not TABLE_LINE.match(line):
                cells = table_cells(line)
                heads = header + [""] * (len(cells) - len(header))
                row = "; ".join(f"{h}: {c}" if h else c for h, c in zip(heads, cells))
                add_text(row, "row")
            continue
        header = None
        if not line.strip() or RULE_LINE.match(line):
            flush()
            continue
        bullet = BULLET.match(line)
        if bullet:
            flush()
            paragraph.append(bullet.group(1))
        else:
            paragraph.append(line.strip())
    flush()
    return [s for s in sections if s["title"] or s["text"].strip()], statements


def expand(paths: list[str]) -> dict[Path, str]:
    """The source files and the name each one is cited by."""
    files: dict[Path, str] = {}
    for item in paths:
        path = Path(item)
        if path.is_dir() and (path / "sources.json").is_file():
            # The normalized/ folder of gaik's ReportWriter: text files of the original sources.
            for entry in read_json(path / "sources.json"):
                files[path / f"{entry['id']}.md"] = entry["file"]
        elif path.is_dir():
            files |= {p: p.name for p in sorted(path.iterdir()) if p.is_file()}
        elif path.is_file():
            files[path] = path.name
        else:
            fail(f"{path} not found")
    if missing := [str(f) for f in files if not f.is_file()]:
        fail(f"not found: {', '.join(missing)}")
    if not files:
        fail("no source files")
    names = [name.lower() for name in files.values()]
    if len(names) != len(set(names)):
        fail("two sources have the same file name; rename one so citations are unambiguous")
    return files


def convert(files: list[Path], provider: str | None, language: str | None) -> dict[Path, str]:
    texts: dict[Path, str] = {}
    normalizer: Any = None
    for path in files:
        if path.suffix.lower() in TEXT:
            texts[path] = path.read_text(encoding="utf-8-sig")
            continue
        if normalizer is None:
            try:
                from gaik.software_components.llm import get_llm_config
                from gaik.software_components.source_normalizer import SourceNormalizer
            except ImportError as error:
                raise EvalError(
                    f'{path.name} needs gaik: pip install "gaik[report-writer]" ({error})'
                ) from error
            needs_model = any(f.suffix.lower() in MODEL_TYPES for f in files)
            config = get_llm_config(provider) if needs_model else None
            normalizer = SourceNormalizer(config, language=language)
        texts[path] = normalizer.to_markdown(path)
    return texts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--report", required=True)
    parser.add_argument("--source", action="append", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--provider", help="gaik provider for images and recordings")
    parser.add_argument("--language", help="language of the recordings")
    args = parser.parse_args()

    report, files, work = Path(args.report), expand(args.source), Path(args.work)
    if not report.is_file():
        fail(f"{report} not found")
    if report.resolve() in {f.resolve() for f in files}:
        fail("the report cannot be one of its own sources")
    texts = convert([report, *files], args.provider, args.language)
    sections, statements = split_report(texts[report], list(files.values()))
    if not statements:
        fail("the report has no text")

    folder = work / "sources"
    folder.mkdir(parents=True, exist_ok=True)
    sources = []
    for number, path in enumerate(files, 1):
        if not texts[path].strip():
            fail(f"{path.name} has no text")
        name = f"{number:02d}_{path.stem}.md"
        (folder / name).write_text(texts[path], encoding="utf-8", newline="\n")
        sources.append({"id": f"D{number}", "file": files[path], "text": name})
    (work / "report.md").write_text(texts[report], encoding="utf-8", newline="\n")
    write_json(
        work / "prepared.json",
        {
            "report": report.name,
            "fingerprint": digest([texts[report], [texts[f] for f in files]]),
            "report_text": texts[report],
            "sections": sections,
            "statements": statements,
            "sources": sources,
        },
    )
    print(f"{len(statements)} statements in {len(sections)} sections, {len(sources)} sources")
    for source in sources:
        print(f"  {source['id']} {source['file']}")


if __name__ == "__main__":
    run_cli(main)
