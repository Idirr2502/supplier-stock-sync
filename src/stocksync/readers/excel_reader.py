"""Excel catalogue readers (XLSX via openpyxl, legacy XLS via xlrd)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Iterator
from pathlib import Path

import openpyxl
import xlrd

from stocksync.models import RawRow


def cell_to_text(value: object) -> str:
    """Render a spreadsheet value as text without float artefacts."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).upper()
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, dt.datetime | dt.date):
        return value.isoformat()
    return str(value).strip()


def _rows(values: Iterable[Iterable[object]]) -> Iterator[RawRow]:
    for number, row in enumerate(values, start=1):
        cells = tuple(cell_to_text(v) for v in row)
        if any(cells):
            yield RawRow(source_row=number, cells=cells)


def read_xlsx_rows(path: Path, *, sheet: int | str) -> Iterator[RawRow]:
    """Yield every non-blank row of one XLSX worksheet."""
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        worksheet = workbook[sheet] if isinstance(sheet, str) else workbook.worksheets[sheet]
        yield from _rows(worksheet.iter_rows(values_only=True))
    finally:
        workbook.close()


def read_xls_rows(path: Path, *, sheet: int | str) -> Iterator[RawRow]:
    """Yield every non-blank row of one legacy XLS worksheet."""
    book = xlrd.open_workbook(str(path))
    worksheet = book.sheet_by_name(sheet) if isinstance(sheet, str) else book.sheet_by_index(sheet)
    yield from _rows(worksheet.row_values(index) for index in range(worksheet.nrows))
