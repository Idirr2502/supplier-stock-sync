"""Write a grid of cells as CSV, XLSX or XLS, byte-for-byte reproducibly."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Sequence
from pathlib import Path

import openpyxl
import xlwt  # type: ignore[import-untyped]

Cell = str | int | float | None
Grid = Sequence[Sequence[Cell]]

FIXED_TIME = (2026, 1, 1, 0, 0, 0)


def write_csv(path: Path, grid: Grid, *, delimiter: str = ",", encoding: str = "utf-8") -> None:
    """CSV with Windows line endings, as most supplier exports have."""
    with path.open("w", newline="", encoding=encoding) as handle:
        writer = csv.writer(handle, delimiter=delimiter, lineterminator="\r\n")
        for row in grid:
            writer.writerow(["" if c is None else c for c in row])


def write_xlsx(path: Path, grid: Grid) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None
    for row in grid:
        sheet.append(list(row))
    buffer = io.BytesIO()
    workbook.save(buffer)
    path.write_bytes(_reproducible_zip(buffer.getvalue()))


def write_xls(path: Path, grid: Grid) -> None:
    book = xlwt.Workbook()
    sheet = book.add_sheet("stock")
    for r, row in enumerate(grid):
        for c, value in enumerate(row):
            if value is not None:
                sheet.write(r, c, value)
    book.save(str(path))


def write_grid(
    path: Path, grid: Grid, fmt: str, *, delimiter: str = ",", encoding: str = "utf-8"
) -> None:
    """Dispatch on format: "csv", "xlsx" or "xls"."""
    match fmt:
        case "csv":
            write_csv(path, grid, delimiter=delimiter, encoding=encoding)
        case "xlsx":
            write_xlsx(path, grid)
        case "xls":
            write_xls(path, grid)
        case _:
            raise ValueError(f"unsupported format {fmt!r}")


def _reproducible_zip(data: bytes) -> bytes:
    """Strip the save timestamps openpyxl embeds, so reruns give identical bytes."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            content = src.read(item.filename)
            if item.filename == "docProps/core.xml":
                content = re.sub(
                    rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", b"2026-01-01T00:00:00Z", content
                )
            info = zipfile.ZipInfo(item.filename, date_time=FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            dst.writestr(info, content)
    return out.getvalue()
