"""Catalogue readers: every format is turned into the same stream of `RawRow`s."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from stocksync.config import SupplierConfig
from stocksync.models import RawRow
from stocksync.readers.csv_reader import read_csv_rows
from stocksync.readers.excel_reader import read_xls_rows, read_xlsx_rows

__all__ = ["read_rows"]


def read_rows(path: Path, config: SupplierConfig) -> Iterator[RawRow]:
    """Read a catalogue file in the format declared by the supplier config."""
    match config.format:
        case "csv":
            return read_csv_rows(path, encoding=config.encoding, delimiter=config.delimiter)
        case "xlsx":
            return read_xlsx_rows(path, sheet=config.sheet)
        case "xls":
            return read_xls_rows(path, sheet=config.sheet)
