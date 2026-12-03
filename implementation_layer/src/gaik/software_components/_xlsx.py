"""The rows of an openpyxl read-only worksheet, with every cell at its own column.

openpyxl's read-only ``iter_rows`` sizes a sheet by the size the file states
(``<dimension ref>``), which a writer can leave stale ("A1" over six rows), so rows and
columns past it are not read. After ``reset_dimensions()`` it sizes each row by the cell
stored last in it instead, so a row whose cells are stored out of column order (B2
before A2) loses the cells after that one. :func:`sheet_rows` trusts neither: it reads
each row as stored and puts each cell at the column its reference names.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any


def sheet_rows(worksheet: Any, *, values_only: bool = False) -> Iterator[tuple[Any, ...]]:
    """Yield the rows of a read-only worksheet from row 1, each cell at its column.

    A row starts at column A and is as wide as the cell stored last in it, as openpyxl
    reads it, or as its rightmost cell with a value if that is further right, so an
    empty cell that only carries formatting widens it only where openpyxl's would. A
    row the file leaves out or stores without cells is an empty tuple, and nothing
    follows the last stored row. A row stored a second time or after a later one is
    skipped, as openpyxl skips it. One row is held at a time.

    Args:
        worksheet: A worksheet of a workbook opened with ``read_only=True``.
        values_only: Yield cell values instead of ``ReadOnlyCell`` objects.

    The rows come from openpyxl's own sheet parser, the one ``iter_rows`` uses.
    """
    from openpyxl.cell.read_only import EMPTY_CELL, ReadOnlyCell
    from openpyxl.worksheet._reader import WorkSheetParser

    workbook = worksheet.parent
    blank = None if values_only else EMPTY_CELL
    next_row = 1
    with worksheet._get_source() as source:
        parser = WorkSheetParser(
            source,
            worksheet._shared_strings,
            data_only=workbook.data_only,
            epoch=workbook.epoch,
            date_formats=workbook._date_formats,
            timedelta_formats=workbook._timedelta_formats,
        )
        for index, cells in parser.parse():
            if index < next_row:
                continue
            for _ in range(next_row, index):
                yield ()
            next_row = index + 1
            filled = [cell["column"] for cell in cells if cell["value"] is not None]
            width = max(filled + [cells[-1]["column"]]) if cells else 0
            row = [blank] * width
            for cell in cells:
                if cell["column"] <= width:
                    row[cell["column"] - 1] = (
                        cell["value"] if values_only else ReadOnlyCell(worksheet, **cell)
                    )
            yield tuple(row)
