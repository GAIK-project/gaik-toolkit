"""Formatted PDF report writer for the PoC output.

Renders the pipeline result as a readable PDF -- structured output (a dict or a
list of dicts from the extractor) as key/value tables, unstructured output (free
text) as titled sections. Each report carries a title and a small metadata block.

Every report says that an AI system produced it: a notice under the title, a line
in every page footer and the PDF's own subject and creator fields. A closing
"Not verified" section lists what the report cannot vouch for: the fields the
model left empty, anything the caller passes as `unverified`, and that no person
has checked the content against the sources.

Pure ReportLab (platypus); no GAIK or network dependencies. Input-agnostic:

    from pdf_report import write_pdf_report
    write_pdf_report(extracted_fields, output_dir / "result_report.pdf",
                     title="My Use Case", metadata={"Source file": "input.pdf"})

`data` may be a dict, a list[dict], a list of scalars, or a str.
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    ListFlowable,
    ListItem,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

_STYLES = getSampleStyleSheet()
_TITLE = ParagraphStyle("ReportTitle", parent=_STYLES["Title"], fontSize=20, spaceAfter=4)
_SUBTITLE = ParagraphStyle("ReportSubtitle", parent=_STYLES["Normal"], fontSize=11,
                           textColor=colors.HexColor("#555555"), spaceAfter=10)
_H2 = ParagraphStyle("ReportH2", parent=_STYLES["Heading2"], fontSize=13,
                     textColor=colors.HexColor("#1f3a5f"), spaceBefore=12, spaceAfter=6)
_H3 = ParagraphStyle("ReportH3", parent=_STYLES["Heading3"], fontSize=11,
                     textColor=colors.HexColor("#1f3a5f"), spaceBefore=8, spaceAfter=4)
_BODY = ParagraphStyle("ReportBody", parent=_STYLES["Normal"], fontSize=10, leading=14)
_BULLET = ParagraphStyle("ReportBullet", parent=_BODY, leftIndent=12)
_KEY = ParagraphStyle("ReportKey", parent=_BODY, fontName="Helvetica-Bold")
_META = ParagraphStyle("ReportMeta", parent=_BODY, fontSize=9,
                       textColor=colors.HexColor("#555555"))

_BLANK = "—"  # em dash for missing values

#: Shown under the title, in every footer and in the PDF's subject field.
AI_NOTICE = (
    "Produced by an AI system (a GAIK Solution Wizard proof of concept). "
    "It can be wrong or incomplete: check it against the sources before you use it."
)
_FOOTER_NOTICE = "AI-generated: check against the sources before use"
_CREATOR = "GAIK Solution Wizard proof of concept (AI-generated)"

_NOTICE = ParagraphStyle("ReportNotice", parent=_BODY, fontSize=9, leading=12,
                         textColor=colors.HexColor("#5a4300"),
                         backColor=colors.HexColor("#fff4d6"),
                         borderColor=colors.HexColor("#e0c060"), borderWidth=0.6,
                         borderPadding=5, spaceBefore=2, spaceAfter=10)

_TABLE_STYLE = TableStyle([
    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d0d0d0")),
    ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f4f6f9")),
    ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ("LEFTPADDING", (0, 0), (-1, -1), 6),
    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ("TOPPADDING", (0, 0), (-1, -1), 4),
    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _humanize(key: str) -> str:
    """snake_case / camelCase -> 'Title Case'."""
    s = str(key).replace("_", " ").strip()
    return s[:1].upper() + s[1:] if s else s


def _esc(text: Any) -> str:
    """Escape text for ReportLab paragraph markup."""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


#: The width of a top-level key/value table; a table inside a cell gets the
#: cell's width, so nothing runs past the page's edge.
_TABLE_WIDTH = 155 * mm
#: A cell's left and right padding together (_TABLE_STYLE).
_CELL_PADDING = 12


def _render_value(value: Any, width: float = 105 * mm - _CELL_PADDING) -> Any:
    """Recursively turn a value into a flowable (or nested table) `width` wide at most."""
    if _is_blank(value):
        return Paragraph(_BLANK, _BODY)

    if isinstance(value, dict):
        return _dict_table(value, width)

    if isinstance(value, (list, tuple)):
        if not value:
            return Paragraph(_BLANK, _BODY)
        # list of dicts -> stacked sub-tables; list of scalars -> bullet list
        if all(isinstance(v, dict) for v in value):
            rows = [_dict_table(v, width) for v in value]
            inner = Table([[r] for r in rows], colWidths=[width])
            inner.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]))
            return inner
        return ListFlowable(
            [ListItem(Paragraph(_esc(v), _BODY)) for v in value],
            bulletType="bullet", leftIndent=12,
        )

    return Paragraph(_esc(value), _BODY)


_MIN_NESTED_WIDTH = 40 * mm


def _dict_table(data: dict, width: float = _TABLE_WIDTH) -> Table:
    """A 2-column (key | value) table from a dict, values rendered recursively."""
    # Each level of nesting narrows the table; below this the cells overflow rather than
    # leave ReportLab a negative width, which would lose the whole PDF.
    width = max(width, _MIN_NESTED_WIDTH)
    key_width = min(50 * mm, width / 3)
    value_width = width - key_width
    rows = []
    for key, value in data.items():
        rows.append([
            Paragraph(_esc(_humanize(key)), _KEY),
            _render_value(value, value_width - _CELL_PADDING),
        ])
    if not rows:
        rows = [[Paragraph(_BLANK, _BODY), Paragraph(_BLANK, _BODY)]]
    table = Table(rows, colWidths=[key_width, value_width])
    table.setStyle(_TABLE_STYLE)
    return table


def _is_record_list(value: Any) -> bool:
    return isinstance(value, (list, tuple)) and bool(value) and all(
        isinstance(v, dict) for v in value
    )


#: A table row cannot break across pages: the page less its margins (write_pdf_report)
#: and the frame's padding.
_MAX_ROW_HEIGHT = A4[1] - 38 * mm - 12


def _fits_a_row(key: Any, value: Any) -> bool:
    """Whether a top-level field is short enough for one table row."""
    if not isinstance(value, (dict, list, tuple)) and len(f"{key}{value}") < 300:
        return True
    return _dict_table({key: value}).wrap(_TABLE_WIDTH, _MAX_ROW_HEIGHT)[1] <= _MAX_ROW_HEIGHT


def _record(data: dict, path: str = "", lists_apart: bool = True) -> list:
    """A record's key/value table, then under its own heading each value that is no table row.

    That is a list of sub-records (line items, an answer's citations), unless
    `lists_apart` is False, and any value too tall for a row: one stopped the report
    with a LayoutError. `path` names the object the record is, as the closing section
    does ("Buyer.", "Invoices 1: "), so a heading says whose value follows.
    """
    apart = {
        key
        for key, value in data.items()
        if (lists_apart and _is_record_list(value)) or not _fits_a_row(key, value)
    }
    fields = {k: v for k, v in data.items() if k not in apart}
    story: list = []
    if fields or not data:
        story.append(_dict_table(fields))
    for key, value in data.items():
        if key in apart:
            name = f"{path}{_humanize(key)}"
            story.append(Paragraph(_esc(name), _H3))
            story += _apart(value, name)
    return story


def _apart(value: Any, name: str) -> list:
    """Flowables for the value `name` outside the table, which break across pages."""
    if isinstance(value, dict):
        return _record(value, f"{name}.")
    if _is_record_list(value):
        items = [
            _record(item, f"{name} {i}: ", lists_apart=False) for i, item in enumerate(value, 1)
        ]
        # An item in several parts needs its number, and then so do the others.
        numbered = any(len(parts) > 1 for parts in items)
        story: list = []
        for i, parts in enumerate(items, 1):
            if numbered:
                story.append(Paragraph(_esc(f"{name} {i}"), _H3))
            story += [*parts, Spacer(1, 3)]
        return story
    if isinstance(value, (list, tuple)) and value:
        # No ListFlowable: it cannot break a long item at every line.
        return [Paragraph(_esc(v), _BULLET, bulletText="•") for v in value]
    return [_render_value(value, _TABLE_WIDTH)]


def _render_structured(data: Any) -> list:
    """Flowables for dict / list[dict] / list[scalar] output."""
    story: list = []
    if isinstance(data, dict):
        story += _record(data)
    elif isinstance(data, (list, tuple)):
        if all(isinstance(v, dict) for v in data) and data:
            for i, record in enumerate(data, 1):
                story.append(Paragraph(f"Record {i}", _H2))
                story += _record(record)
                story.append(Spacer(1, 6))
        else:
            story.append(_render_value(list(data), _TABLE_WIDTH))
    else:
        story.append(_render_value(data, _TABLE_WIDTH))
    return story


def _render_unstructured(text: str) -> list:
    """Flowables for free text. Lines starting with #/## become headings;
    blank-line-separated blocks become paragraphs."""
    story: list = []
    blocks = [b.strip() for b in str(text).split("\n\n")]
    for block in blocks:
        if not block:
            continue
        stripped = block.lstrip()
        if stripped.startswith("## "):
            story.append(Paragraph(_esc(stripped[3:].strip()), _H3))
        elif stripped.startswith("# "):
            story.append(Paragraph(_esc(stripped[2:].strip()), _H2))
        else:
            # preserve single newlines inside a block as <br/>
            story.append(Paragraph(_esc(block).replace("\n", "<br/>"), _BODY))
            story.append(Spacer(1, 4))
    if not story:
        story.append(Paragraph(_BLANK, _BODY))
    return story


def _header(title: str, subtitle: str | None, metadata: dict | None) -> list:
    story: list = [Paragraph(_esc(title), _TITLE)]
    if subtitle:
        story.append(Paragraph(_esc(subtitle), _SUBTITLE))

    meta = {"Generated": _dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
    if metadata:
        meta.update({k: v for k, v in metadata.items() if not _is_blank(v)})
    meta_rows = [
        [Paragraph(_esc(_humanize(k)), _META), Paragraph(_esc(v), _META)]
        for k, v in meta.items()
    ]
    meta_table = Table(meta_rows, colWidths=[40 * mm, 115 * mm])
    meta_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ("LEFTPADDING", (0, 0), (0, -1), 0),
    ]))
    story.append(meta_table)
    story.append(Spacer(1, 8))
    story.append(Paragraph(_esc(AI_NOTICE), _NOTICE))
    story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#1f3a5f")))
    story.append(Spacer(1, 10))
    return story


def _empty_fields(data: Any, prefix: str = "") -> list[str]:
    """The names of the fields the output left empty, nested ones as a.b."""
    names: list[str] = []
    if isinstance(data, dict):
        for key, value in data.items():
            name = f"{prefix}{_humanize(key)}"
            if _is_blank(value) or (isinstance(value, (list, tuple, dict)) and not value):
                names.append(name)
            elif isinstance(value, dict):
                names.extend(_empty_fields(value, f"{name}."))
    elif isinstance(data, (list, tuple)):
        for i, record in enumerate(data, 1):
            if isinstance(record, dict):
                names.extend(_empty_fields(record, f"{prefix}Record {i}: "))
    return names


def _unverified_section(data: Any, unverified: list[str] | None) -> list:
    """What the report cannot vouch for, always rendered last."""
    items = [str(item) for item in (unverified or []) if not _is_blank(item)]
    empty = _empty_fields(data)
    if empty:
        items.append("Not found in the source, left empty: " + ", ".join(empty))
    items.append(
        "Nobody has checked this report against the source material. "
        "Every value above is the model's reading of it."
    )
    return [
        Spacer(1, 8),
        Paragraph("Not verified", _H2),
        ListFlowable(
            [ListItem(Paragraph(_esc(item), _BODY)) for item in items],
            bulletType="bullet", leftIndent=12,
        ),
    ]


def _page_footer(canvas, doc) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#888888"))
    canvas.drawString(18 * mm, 12 * mm, _FOOTER_NOTICE)
    canvas.drawRightString(200 * mm, 12 * mm, f"Page {doc.page}")
    canvas.restoreState()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def write_pdf_report(
    data: Any,
    output_path: str | Path,
    *,
    title: str,
    subtitle: str | None = None,
    metadata: dict | None = None,
    unverified: list[str] | None = None,
) -> Path:
    """Render `data` as a formatted PDF at `output_path`.

    `data` may be a dict, a list[dict], a list of scalars, or a str. Structured
    data is rendered as key/value tables (nested objects become sub-tables, or
    sections of their own when they are too tall for a table row); string data is rendered as titled sections. `unverified` lists what a check
    of the pipeline flagged (an unmatched citation, an unresolved conflict); it
    goes into the closing "Not verified" section. Returns the written Path.
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    story = _header(title, subtitle, metadata)
    if isinstance(data, str):
        story += _render_unstructured(data)
    else:
        story += _render_structured(data)
    story += _unverified_section(data, unverified)

    doc = SimpleDocTemplate(
        str(output_path), pagesize=A4,
        topMargin=18 * mm, bottomMargin=20 * mm,
        leftMargin=18 * mm, rightMargin=18 * mm,
        title=title, subject=AI_NOTICE, creator=_CREATOR, author=_CREATOR,
    )
    doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return output_path
