"""sheet_rows: a read-only sheet's rows with every cell at its own column."""

from __future__ import annotations

from datetime import datetime

import pytest

openpyxl = pytest.importorskip("openpyxl")

from gaik.software_components._xlsx import sheet_rows  # noqa: E402

from ._xlsx_files import rewrite_sheet1  # noqa: E402


def _cell(cell):
    return type(cell).__name__, getattr(cell, "coordinate", None), cell.value, cell.number_format


@pytest.mark.parametrize("data_only", [True, False])
def test_sheet_rows_match_openpyxl_for_a_sheet_stored_in_order(tmp_path, data_only):
    path = tmp_path / "book.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["Item", "Cost", "Bought"])
    sheet.append(["Bolt", 1.5, datetime(2026, 1, 2)])
    sheet["B2"].number_format = "0.00"
    sheet["C4"] = "=B2*2"  # Row 3 is left out; row 4 starts with two empty cells.
    sheet["A6"] = "After a gap"
    sheet["F6"] = True
    workbook.save(path)

    book = openpyxl.load_workbook(path, read_only=True, data_only=data_only)
    try:
        sheet = book.active
        sheet.reset_dimensions()
        expected_values = [tuple(row) for row in sheet.iter_rows(values_only=True)]
        expected_cells = [[_cell(cell) for cell in row] for row in sheet.iter_rows()]

        assert list(sheet_rows(sheet, values_only=True)) == expected_values
        assert [[_cell(cell) for cell in row] for row in sheet_rows(sheet)] == expected_cells
    finally:
        book.close()

    assert len(expected_values) == 6 and expected_values[2] == ()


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
        assert list(sheet_rows(book.active, values_only=True)) == [("Item", "Cost"), ("Item 1", 1)]
        assert [len(row) for row in sheet_rows(book.active)] == [2, 2]
    finally:
        book.close()
