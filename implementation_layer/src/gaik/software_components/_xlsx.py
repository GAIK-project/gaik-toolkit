"""The rows of an openpyxl read-only worksheet, with every cell at its own column.

openpyxl's read-only ``iter_rows`` sizes a sheet by the size the file states
(``<dimension ref>``), which a writer can leave stale ("A1" over six rows), so rows and
columns past it are not read. After ``reset_dimensions()`` it sizes each row by the cell
stored last in it instead, so a row whose cells are stored out of column order (B2
before A2) loses the cells after that one. :func:`sheet_rows` resets the stated size
and has openpyxl size each row by its cells instead (see :func:`_size_rows_by_cells`).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator
from typing import Any

from .input_limits import InputLimits

logger = logging.getLogger(__name__)

# The last row an Excel sheet can have.
EXCEL_MAX_ROWS = 1_048_576

_warned = False


def sheet_rows(
    worksheet: Any, limits: InputLimits, name: str, *, values_only: bool = False
) -> Iterator[Any]:
    """The rows of a read-only worksheet from row 1, each cell at its column.

    A row starts at column A and is as wide as the cell stored last in it, as openpyxl
    reads it, or as its rightmost cell with a value if that is further right, so an
    empty cell that only carries formatting widens it only where openpyxl's would.
    The rows, their values and their gaps are otherwise openpyxl's ``iter_rows()``.
    The row limit is checked before missing rows are filled in.

    Args:
        worksheet: A worksheet of a workbook opened with ``read_only=True``; it keeps
            the change :func:`_size_rows_by_cells` makes.
        limits: The row limit, ``max_table_rows``.
        name: The sheet's name in an error message.
        values_only: Yield cell values instead of cells.

    Raises (while the rows are read):
        InputLimitError: If the sheet is over ``max_table_rows``.
        ValueError: If a row is numbered past ``EXCEL_MAX_ROWS``, the last row an
            Excel sheet can have.
    """
    worksheet.reset_dimensions()
    _size_rows_by_cells(worksheet)
    return _checked(worksheet.iter_rows(values_only=values_only), limits, name)


def _size_rows_by_cells(worksheet: Any) -> None:
    """Have openpyxl size each row of ``worksheet`` by its own cells.

    openpyxl's ``ReadOnlyWorksheet._get_row`` builds a row from its stored cells, each
    at its column, as wide as ``max_col``; ``iter_rows()`` after ``reset_dimensions()``
    passes none, and it then takes the column of the cell stored last. This passes the
    rightmost of that cell and the cells with a value. Without ``_get_row`` (another
    openpyxl) the rows are openpyxl's own, and a warning says so.
    """
    global _warned
    get_row = getattr(type(worksheet), "_get_row", None)
    if get_row is None:
        if not _warned:
            _warned = True
            logger.warning(
                "This openpyxl has no ReadOnlyWorksheet._get_row: a spreadsheet row whose "
                "cells are stored out of column order can lose cells."
            )
        return
    if "_get_row" in vars(worksheet):
        return

    def _get_row(row, min_col=1, max_col=None, values_only=False):
        if row and max_col is None:
            filled = [cell["column"] for cell in row if cell["value"] is not None]
            max_col = max(filled + [row[-1]["column"]])
        return get_row(worksheet, row, min_col, max_col, values_only)

    worksheet._get_row = _get_row


def _checked(rows: Iterable[Any], limits: InputLimits, name: str) -> Iterator[Any]:
    """Yield ``rows``, checking each row number before the empty rows above it."""
    last = EXCEL_MAX_ROWS
    if limits.max_table_rows is not None:
        last = min(last, limits.max_table_rows + 1)
    empty = 0
    for number, row in enumerate(rows, start=1):
        if number > last:
            if number > EXCEL_MAX_ROWS:
                raise ValueError(
                    f"{name} has a row past row {EXCEL_MAX_ROWS}, the last row "
                    "an Excel sheet can have."
                )
            limits.check_table_rows(number - 1, name)
        if not row:
            empty += 1
            continue
        for _ in range(empty):
            yield ()
        empty = 0
        yield row
    for _ in range(empty):
        yield ()
