"""Make the 100 test documents and their correct answers from the texts in texts/.

    python make_documents.py            # writes documents/ and answers.json
    python make_documents.py --check    # checks documents/ against answers.json, writes nothing

Every text was written for this test: companies, people and numbers are invented. Each text starts
with a line that holds the correct type, the language, the file format, the kind of difficulty and
the page layout. In a "late clue" document, the line that starts with ~~ is where its type becomes
clear. The file names say nothing about the type.

Needs pymupdf, python-docx, pillow and numpy.
"""

# ruff: noqa: E501
from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import random
import re
import zipfile
from itertools import combinations
from pathlib import Path

import numpy as np
import pymupdf
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt
from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
OUT = HERE / "documents"
ANSWERS = HERE / "answers.json"
READ = 1000  # DocumentClassifier reads this many characters of a PDF or Word file

# font, size, table borders, title position
LAYOUTS = {
    "1": ("sans-serif", 11, "border-bottom:0.5px solid #999", "left"),
    "2": ("serif", 12, "border:0.5px solid #444", "center"),
    "3": ("sans-serif", 10, "border:none", "right"),
    "4": ("serif", 11, "border-bottom:0.5px solid #444", "left"),
    "5": ("sans-serif", 12, "border:0.5px solid #999", "center"),
    "6": ("monospace", 11, "border:none", "center"),
}


def read_texts() -> list[dict]:
    documents = []
    for path in sorted((HERE / "texts").glob("*.md")):
        for part in re.split(r"^=== ", path.read_text(encoding="utf-8"), flags=re.M)[1:]:
            head, body = part.split("\n", 1)
            kind, language, form, difficulty, layout = (x.strip() for x in head.split("|"))
            documents.append({"type": kind, "language": language, "format": form,
                              "difficulty": difficulty, "layout": layout, "body": body.strip()})  # fmt: skip
    # A fixed shuffle, so that neither the order nor the number gives the type away.
    random.Random(20).shuffle(documents)
    for number, doc in enumerate(documents, 1):
        suffix = {"pdf": "pdf", "docx": "docx", "image": "jpg"}[doc["format"]]
        doc["file"] = f"document-{number:03d}.{suffix}"
    return documents


def blocks(body: str):
    """Yield ("title" | "text" | "table", content) in order."""
    rows: list[list[str]] = []
    for line in [*body.replace("~~", "").split("\n"), ""]:
        if line.startswith("|"):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
            continue
        if rows:
            yield "table", rows
            rows = []
        yield ("title", line[2:]) if line.startswith("# ") else ("text", line)


def make_pdf(doc: dict) -> pymupdf.Document:
    font, size, border, align = LAYOUTS[doc["layout"]]
    parts = []
    for kind, content in blocks(doc["body"]):
        if kind == "title":
            parts.append(f"<h1>{html.escape(content)}</h1>")
        elif kind == "text":
            parts.append(f"<p>{html.escape(content) or '&nbsp;'}</p>")
        else:
            rows = "".join(
                "<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in row) + "</tr>"
                for row in content
            )
            parts.append(f"<table>{rows}</table>")
    css = (f"* {{font-family:{font}; font-size:{size}px;}} p {{margin:0 0 3px 0; line-height:1.35;}}"
           f"h1 {{font-size:{size + 8}px; text-align:{align}; margin:0 0 12px 0;}}"
           f"table {{width:100%; margin:4px 0;}} td {{padding:3px 6px; {border};}}")  # fmt: skip
    pdf = pymupdf.open()
    narrow = doc["layout"] == "6"
    page = pdf.new_page(width=330 if narrow else 595, height=440 if narrow else 842)
    margin = 24 if narrow else 60
    spare, _ = page.insert_htmlbox(
        page.rect + (margin, margin, -margin, -margin), "".join(parts), css=css
    )
    if spare < 0:
        raise SystemExit(f"{doc['file']}: the text does not fit on the page")
    return pdf


def save_scan(pdf: pymupdf.Document, path: Path, rng: np.random.Generator) -> None:
    """Save the page as a grey picture that is tilted, unevenly lit, noisy and slightly blurred."""
    picture = pdf[0].get_pixmap(dpi=130, colorspace=pymupdf.csGRAY)
    image = Image.open(io.BytesIO(picture.tobytes("png")))
    image = image.rotate(rng.uniform(0.8, 2.5) * rng.choice([-1, 1]), Image.BICUBIC, fillcolor=245)
    image = image.filter(ImageFilter.GaussianBlur(rng.uniform(0.6, 1.0)))
    pixels = np.asarray(image, dtype=float)
    pixels = pixels * np.linspace(1.0, rng.uniform(0.8, 0.92), pixels.shape[1])
    pixels = pixels * 0.9 + 12 + rng.normal(0, rng.uniform(7, 13), pixels.shape)
    Image.fromarray(pixels.clip(0, 255).astype("uint8")).save(path, quality=60)


def save_docx(doc: dict, path: Path) -> None:
    font, size, _, align = LAYOUTS[doc["layout"]]
    word = Document()
    word.core_properties.author = ""
    word.core_properties.comments = ""
    style = word.styles["Normal"]
    style.font.name = {"sans-serif": "Arial", "serif": "Georgia", "monospace": "Courier New"}[font]
    style.font.size = Pt(size)
    style.paragraph_format.space_after = Pt(3)
    for kind, content in blocks(doc["body"]):
        if kind == "title":
            word.add_heading(content, 1).alignment = getattr(WD_ALIGN_PARAGRAPH, align.upper())
        elif kind == "text":
            word.add_paragraph(content)
        else:
            table = word.add_table(len(content), max(map(len, content)))
            table.style = "Table Grid" if size > 10 else "Normal Table"
            for r, row in enumerate(content):
                for c, cell in enumerate(row):
                    table.cell(r, c).text = cell
    buffer = io.BytesIO()
    word.save(buffer)
    # The same date on every part, so that the same texts always give the same file.
    with zipfile.ZipFile(buffer) as made, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as fixed:
        for part in made.infolist():
            fixed.writestr(
                zipfile.ZipInfo(part.filename, (2026, 1, 1, 0, 0, 0)),
                made.read(part),
                zipfile.ZIP_DEFLATED,
            )


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make(documents: list[dict]) -> None:
    OUT.mkdir(exist_ok=True)
    for old in OUT.glob("document-*"):
        old.unlink()
    for number, doc in enumerate(documents):
        path = OUT / doc["file"]
        if doc["format"] == "docx":
            save_docx(doc, path)
        else:
            pdf = make_pdf(doc)
            if doc["format"] == "pdf":
                pdf.subset_fonts()
                pdf.save(path, garbage=4, deflate=True, no_new_id=True)
            else:
                save_scan(pdf, path, np.random.default_rng(number))
    keys = ("file", "type", "language", "format", "difficulty")
    answers = [{**{k: doc[k] for k in keys}, "sha256": sha(OUT / doc["file"])} for doc in documents]
    ANSWERS.write_text(
        json.dumps(answers, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )


def words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def check(documents: list[dict]) -> int:
    from gaik.software_components.parsers.docx_parser import DocxParser
    from gaik.software_components.parsers.pymypdf import PyMuPDFParser

    problems = []
    answers = {a["file"]: a for a in json.loads(ANSWERS.read_text(encoding="utf-8"))}
    if set(answers) != {p.name for p in OUT.iterdir()} or len(answers) != 100:
        problems.append("documents/ and answers.json do not list the same 100 files")
    for doc in documents:
        path = OUT / doc["file"]
        if (
            sha(path) != answers[doc["file"]]["sha256"]
            or doc["type"] != answers[doc["file"]]["type"]
        ):
            problems.append(f"{doc['file']}: changed after answers.json was written")
        if doc["format"] == "image":
            Image.open(path).verify()
            continue
        parser = PyMuPDFParser() if doc["format"] == "pdf" else DocxParser()
        text = parser.parse_document(str(path))["text_content"]
        missing = words(doc["body"]) - words(text)
        if missing:
            problems.append(f"{doc['file']}: words missing from the file: {sorted(missing)[:5]}")
        if doc["difficulty"] == "late":
            clue = " ".join(doc["body"].split("~~")[1].split("\n")[0].split()[:3])
            at = " ".join(text.split()).find(clue)
            if at < READ:
                problems.append(f"{doc['file']}: the clue is at character {at}")
    alike = []
    for a, b in combinations(documents, 2):
        first, second = words(a["body"]), words(b["body"])
        alike.append((len(first & second) / len(first | second), a, b))
    alike.sort(key=lambda x: -x[0])
    print("Most shared words between two texts:")
    for shared, a, b in alike[:5]:
        print(f"  {shared:.0%}  {a['file']} ({a['type']})  {b['file']} ({b['type']})")
    print("\n".join(problems) or "All 100 documents pass.")
    return 1 if problems else 0


if __name__ == "__main__":
    args = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    args.add_argument("--check", action="store_true")
    texts = read_texts()
    if args.parse_args().check:
        raise SystemExit(check(texts))
    make(texts)
    print(f"{len(texts)} documents written to {OUT.name}/")
