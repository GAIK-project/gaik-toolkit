"""Copies of an .xlsx file laid out as some writers leave them, which openpyxl never does."""

from __future__ import annotations

import re
from zipfile import ZIP_DEFLATED, ZipFile


def rewrite_sheet1(source_path, target_path, *, ref=None, reverse_row=None):
    """Copy a workbook, changing sheet1's XML.

    ``ref`` replaces the size the sheet states (``<dimension ref>``); ``reverse_row``
    stores that row's cells last to first, so that, for example, B2 comes before A2.
    """
    with ZipFile(source_path) as source, ZipFile(target_path, "w", ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                text = contents.decode("utf-8")
                if ref is not None:
                    text, count = re.subn(r'(<dimension ref=")[^"]*"', rf'\g<1>{ref}"', text)
                    assert count == 1
                if reverse_row is not None:
                    text = _reverse_cells(text, reverse_row)
                contents = text.encode("utf-8")
            target.writestr(item, contents)


def _reverse_cells(text, row):
    match = re.search(rf'(<row r="{row}"[^>]*>)(.*?)(</row>)', text)
    assert match is not None
    cells = re.findall(r"<c\b[^>]*?(?:/>|>.*?</c>)", match.group(2))
    assert len(cells) > 1 and "".join(cells) == match.group(2)
    reordered = match.group(1) + "".join(reversed(cells)) + match.group(3)
    return text[: match.start()] + reordered + text[match.end() :]
