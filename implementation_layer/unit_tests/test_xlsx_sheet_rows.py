"""sheet_rows: a read-only sheet's rows with every cell at its own column."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta

import pytest

openpyxl = pytest.importorskip("openpyxl")

from gaik.software_components import _xlsx  # noqa: E402
from gaik.software_components._xlsx import EXCEL_MAX_ROWS, sheet_rows  # noqa: E402
from gaik.software_components.input_limits import InputLimitError, InputLimits  # noqa: E402
from openpyxl.utils.datetime import CALENDAR_MAC_1904  # noqa: E402
from openpyxl.worksheet._read_only import ReadOnlyWorksheet  # noqa: E402

from ._xlsx_files import rewrite_sheet1  # noqa: E402

LIMITS = InputLimits()
WHEN = datetime(2026, 1, 2, 13, 45)


def _openpyxl_book(path, date_1904):
    workbook = openpyxl.Workbook()
    if date_1904:
        workbook.epoch = CALENDAR_MAC_1904
    sheet = workbook.active
    sheet.append(["Item", "Cost", "Bought", "Took"])
    sheet.append(["Bolt", 1.5, WHEN, timedelta(hours=30, minutes=5)])
    sheet["B2"].number_format = "0.00"
    sheet["D2"].number_format = "[h]:mm:ss"
    sheet["C4"] = "=B2*2"  # Row 3 is left out; row 4 starts with two empty cells.
    sheet["A6"] = "After a gap"
    sheet["F6"] = True
    workbook.save(path)


def _xlsxwriter_book(path, date_1904):
    xlsxwriter = pytest.importorskip("xlsxwriter")
    workbook = xlsxwriter.Workbook(str(path), {"date_1904": date_1904})
    sheet = workbook.add_worksheet("Data")
    bold = workbook.add_format({"bold": True})
    sheet.write_row(0, 0, ["Item", "Qty", "Total", "When", "Took"], bold)  # Shared strings.
    sheet.write_row(1, 0, ["Bolt", 3])
    sheet.write_formula(1, 2, "=B2*2", None, 6)  # A stored result.
    sheet.write_datetime(1, 3, WHEN, workbook.add_format({"num_format": "yyyy-mm-dd hh:mm"}))
    sheet.write_number(1, 4, 1.25, workbook.add_format({"num_format": "[h]:mm:ss"}))
    sheet.write_formula(2, 2, "=1/0", None, "#DIV/0!")  # An error result.
    sheet.write_rich_string(3, 0, "plain ", bold, "bold")
    sheet.write_blank(4, 7, None, bold)  # Formatting only, stored last.
    workbook.close()


def _cell(cell):
    return (
        type(cell).__name__,
        getattr(cell, "coordinate", None),
        repr(cell.value),
        cell.data_type,
        cell.number_format,
    )


def _openpyxl_rows(path, data_only):
    book = openpyxl.load_workbook(path, read_only=True, data_only=data_only)
    try:
        sheet = book.active
        sheet.reset_dimensions()
        values = [tuple(row) for row in sheet.iter_rows(values_only=True)]
        cells = [[_cell(cell) for cell in row] for row in sheet.iter_rows()]
    finally:
        book.close()
    return values, cells


def _sheet_rows(path, data_only):
    book = openpyxl.load_workbook(path, read_only=True, data_only=data_only)
    try:
        values = list(sheet_rows(book.active, LIMITS, "sheet", values_only=True))
        cells = [[_cell(cell) for cell in row] for row in sheet_rows(book.active, LIMITS, "sheet")]
    finally:
        book.close()
    return values, cells


@pytest.mark.parametrize("data_only", [True, False])
@pytest.mark.parametrize("date_1904", [False, True], ids=["1900-dates", "1904-dates"])
@pytest.mark.parametrize(
    "build", [_openpyxl_book, _xlsxwriter_book], ids=["openpyxl", "xlsxwriter"]
)
def test_sheet_rows_match_openpyxl_for_a_sheet_stored_in_order(
    tmp_path, build, date_1904, data_only
):
    path = tmp_path / "book.xlsx"
    build(path, date_1904)

    values, cells = _sheet_rows(path, data_only)

    assert (values, cells) == _openpyxl_rows(path, data_only)
    assert WHEN in values[1]  # The date as written, whatever the workbook's epoch.


def test_an_empty_cell_stored_out_of_order_does_not_widen_its_row(tmp_path):
    source = tmp_path / "source.xlsx"
    workbook = openpyxl.Workbook()
    workbook.active.append(["Item", "Cost"])
    workbook.active.append(["Item 1", 1])
    workbook.active["Z2"].number_format = "0.00"  # A cell with formatting and no value.
    workbook.save(source)
    path = tmp_path / "out_of_order.xlsx"
    rewrite_sheet1(source, path, reverse_row=2)  # Stored as Z2, B2, A2.

    book = openpyxl.load_workbook(path, read_only=True)
    try:
        rows = list(sheet_rows(book.active, LIMITS, "sheet", values_only=True))
        assert rows == [("Item", "Cost"), ("Item 1", 1)]
        assert [len(row) for row in sheet_rows(book.active, LIMITS, "sheet")] == [2, 2]
    finally:
        book.close()


def _far_row_book(tmp_path, number=10**9):
    source = tmp_path / "source.xlsx"
    workbook = openpyxl.Workbook()
    workbook.active.append(["far"])
    workbook.save(source)
    path = tmp_path / "far.xlsx"
    rewrite_sheet1(source, path, last_row=number)
    return path


@pytest.mark.parametrize(
    "limits, error, message",
    [
        (InputLimits(max_table_rows=None), ValueError, f"past row {EXCEL_MAX_ROWS}"),
        (InputLimits(max_table_rows=1000), InputLimitError, "more than the 1000 rows"),
    ],
    ids=["past-excel", "past-row-limit"],
)
def test_a_row_past_the_limit_is_refused_before_the_rows_above_it(tmp_path, limits, error, message):
    path = _far_row_book(tmp_path)
    book = openpyxl.load_workbook(path, read_only=True)
    taken = []
    started = time.monotonic()
    try:
        with pytest.raises(error, match=message):
            for row in sheet_rows(book.active, limits, "far.xlsx / Sheet", values_only=True):
                taken.append(row)
    finally:
        book.close()

    assert taken == []  # No empty row was handed out before the check.
    assert time.monotonic() - started < 20


def test_a_row_within_the_limits_comes_after_its_empty_rows(tmp_path):
    path = _far_row_book(tmp_path, number=5)
    book = openpyxl.load_workbook(path, read_only=True)
    try:
        rows = list(sheet_rows(book.active, InputLimits(max_table_rows=4), "s", values_only=True))
    finally:
        book.close()

    assert rows == [(), (), (), (), ("far",)]


def _spreadsheet_parser():
    from gaik.software_components.parsers.spreadsheet_parser import SpreadsheetParser

    return SpreadsheetParser().parse_spreadsheet


def _tabular_loader():
    pytest.importorskip("duckdb")
    from gaik.software_components.tabular_agent.loader import read_sheet_grid

    return read_sheet_grid


def _report_generator():
    from gaik.software_modules.multi_source_report_generator import pipeline

    return pipeline._xlsx_to_markdown


@pytest.mark.parametrize("reader", [_spreadsheet_parser, _tabular_loader, _report_generator])
def test_each_reader_refuses_a_row_past_its_row_limit(tmp_path, reader):
    read = reader()
    path = _far_row_book(tmp_path)
    started = time.monotonic()

    with pytest.raises(ValueError, match="far.xlsx / Sheet"):
        read(path)

    assert time.monotonic() - started < 20


def test_without_get_row_the_rows_are_openpyxls_and_a_warning_says_so(
    tmp_path, monkeypatch, caplog
):
    path = tmp_path / "book.xlsx"
    workbook = openpyxl.Workbook()
    workbook.active.append(["Item"])
    workbook.save(path)
    monkeypatch.delattr(ReadOnlyWorksheet, "_get_row")
    monkeypatch.setattr(ReadOnlyWorksheet, "_cells_by_row", lambda *args: iter([("Item",)]))
    monkeypatch.setattr(_xlsx, "_warned", False)

    book = openpyxl.load_workbook(path, read_only=True)
    try:
        with caplog.at_level(logging.WARNING, logger=_xlsx.__name__):
            rows = list(sheet_rows(book.active, LIMITS, "sheet", values_only=True))
    finally:
        book.close()

    assert rows == [("Item",)]
    assert "_get_row" not in vars(book.active)
    assert "stored out of column order can lose cells" in caplog.text
