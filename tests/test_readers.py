"""CSV decoding, delimiter detection and spreadsheet cell rendering."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from stocksync.readers.csv_reader import decode_catalogue, detect_delimiter, read_csv_rows
from stocksync.readers.excel_reader import cell_to_text


def test_semicolon_inside_quoted_text_does_not_flip_a_comma_file() -> None:
    text = 'ean,stock,name\n2001234567890,5,"Hinge; steel"\n2009876543210,3,Hook\n'
    assert detect_delimiter(text) == ","


@pytest.mark.parametrize("delimiter", [";", ",", "\t", "|"])
def test_detect_delimiter(delimiter: str) -> None:
    lines = [delimiter.join(["ean", "stock", "name"]), delimiter.join(["1", "2", "x"])]
    assert detect_delimiter("\n".join(lines)) == delimiter


def test_single_column_file_falls_back_to_comma() -> None:
    assert detect_delimiter("just one column\nanother\n") == ","


def test_decoding_never_fails_and_drops_nul_and_bom() -> None:
    data = "\ufeffean;stock\n".encode() + b"2001234567890;5;caf\xe9\x00\n"
    text = decode_catalogue(data, "utf-8")
    assert text.startswith("ean;stock")
    assert "\0" not in text
    assert "caf\ufffd" in text


def test_cp1250_catalogue(tmp_path: Path) -> None:
    path = tmp_path / "stock.csv"
    path.write_bytes("ean;stock;name\n2001234567890;5;Zawias stalowy łączny\n".encode("cp1250"))
    rows = list(read_csv_rows(path, encoding="cp1250", delimiter="auto"))
    assert rows[1].cells == ("2001234567890", "5", "Zawias stalowy łączny")


def test_blank_lines_are_ignored_but_row_numbers_are_kept(tmp_path: Path) -> None:
    path = tmp_path / "stock.csv"
    path.write_text("ean,stock\n\n2001234567890,5\n", encoding="utf-8")
    rows = list(read_csv_rows(path, encoding="utf-8", delimiter=","))
    assert [r.source_row for r in rows] == [1, 3]


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (None, ""),
        (2001234567890.0, "2001234567890"),
        (2001234567890, "2001234567890"),
        (2.5, "2.5"),
        (True, "TRUE"),
        (" 5 ", "5"),
        (dt.date(2026, 9, 29), "2026-09-29"),
    ],
)
def test_cell_to_text(value: object, text: str) -> None:
    assert cell_to_text(value) == text
