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
from packaging.version import Version  # noqa: E402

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


def _book(tmp_path, rows, last_row=None):
    """A one-column workbook; ``rows`` maps row numbers to values."""
    source = tmp_path / "source.xlsx"
    workbook = openpyxl.Workbook()
    for number, value in rows.items():
        workbook.active.cell(row=number, column=1, value=value)
    workbook.save(source)
    path = tmp_path / "far.xlsx"
    rewrite_sheet1(source, path, last_row=last_row)
    return path


def _read(path, limits, taken=None):
    """The rows ``sheet_rows`` yields, appended to ``taken`` as they come."""
    taken = [] if taken is None else taken
    book = openpyxl.load_workbook(path, read_only=True)
    try:
        for row in sheet_rows(book.active, limits, "far.xlsx / Sheet", values_only=True):
            taken.append(row)
    finally:
        book.close()
    return taken


@pytest.mark.parametrize("limits", [LIMITS, InputLimits(max_table_rows=None)])
def test_a_row_past_the_last_excel_row_is_refused_before_the_rows_above_it(tmp_path, limits):
    path = _book(tmp_path, {1: "far"}, last_row=10**9)
    taken = []
    started = time.monotonic()

    with pytest.raises(ValueError, match=f"past row {EXCEL_MAX_ROWS}"):
        _read(path, limits, taken)

    assert taken == []  # No empty row was handed out before the check.
    assert time.monotonic() - started < 20


def test_the_row_limit_is_checked_before_the_empty_rows_above_a_row(tmp_path):
    path = _book(tmp_path, {1: "Item", 2: "Bolt", 3: "Nut"}, last_row=1_000_000)
    taken = []

    with pytest.raises(InputLimitError, match="more than the 1 rows"):
        _read(path, InputLimits(max_table_rows=1), taken)

    assert taken == [("Item",), ("Bolt",)]  # Not the empty rows above "Nut".


def test_blank_rows_do_not_count_against_the_row_limit(tmp_path):
    path = _book(tmp_path, {1: "Item", 3: "Bolt"})  # Row 2 is not stored.

    assert _read(path, InputLimits(max_table_rows=1)) == [("Item",), (), ("Bolt",)]


def _spreadsheet_parser():
    from gaik.software_components.parsers.spreadsheet_parser import SpreadsheetParser

    return lambda path, limits: SpreadsheetParser(limits=limits).parse_spreadsheet(path)


def _tabular_loader():
    pytest.importorskip("duckdb")
    from gaik.software_components.tabular_agent.loader import read_sheet_grid

    return lambda path, limits: read_sheet_grid(path, limits=limits)


def _report_generator():
    from gaik.software_modules.multi_source_report_generator import pipeline

    return pipeline._xlsx_to_markdown


READERS = pytest.mark.parametrize(
    "reader", [_spreadsheet_parser, _tabular_loader, _report_generator]
)


@READERS
def test_each_reader_refuses_a_row_past_the_last_excel_row(tmp_path, reader):
    read = reader()
    path = _book(tmp_path, {1: "far"}, last_row=10**9)
    started = time.monotonic()

    with pytest.raises(ValueError, match="far.xlsx / Sheet"):
        read(path, LIMITS)

    assert time.monotonic() - started < 20


@READERS
def test_each_reader_counts_data_rows_not_row_numbers(tmp_path, reader):
    path = _book(tmp_path, {1: "Item", 3: "Bolt"})  # A header, a blank row, one data row.

    assert "Bolt" in str(reader()(path, InputLimits(max_table_rows=1)))


@pytest.mark.skipif(
    Version(openpyxl.__version__) < Version("3.1.3"),
    reason="before 3.1.3, openpyxl keeps a sheet's file open until garbage collection "
    "when its row reader is closed early",
)
@READERS
@pytest.mark.parametrize(
    "rows, last_row, limits",
    [
        ({1: "far"}, 10**9, LIMITS),
        ({1: "Item", 2: "Bolt", 3: "Nut"}, None, InputLimits(max_table_rows=1)),
    ],
    ids=["past-excel", "past-row-limit"],
)
def test_each_reader_lets_go_of_a_file_it_refuses(
    tmp_path, monkeypatch, reader, rows, last_row, limits
):
    read = reader()
    path = _book(tmp_path, rows, last_row=last_row)
    files = []
    load_workbook = openpyxl.load_workbook

    def recording_load(*args, **kwargs):
        workbook = load_workbook(*args, **kwargs)
        files.append(workbook._archive.fp)  # The file a read-only workbook keeps open.
        return workbook

    monkeypatch.setattr(openpyxl, "load_workbook", recording_load)

    try:
        read(path, limits)
    except ValueError:
        # While the error is handled, its traceback still holds the reader's frames.
        assert files and all(file.closed for file in files)
        path.unlink()  # A caller removes the upload; an open file blocks it on Windows.
    else:
        pytest.fail("the reader did not refuse the file")

    assert not path.exists()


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
