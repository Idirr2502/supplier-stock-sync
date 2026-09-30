"""EAN and stock normalisation rules."""

from __future__ import annotations

import pytest

from stocksync.config import StockParse
from stocksync.models import NoteCode
from stocksync.normalize import normalize_ean, parse_stock, split_eans


@pytest.mark.parametrize(
    ("raw", "ean"),
    [
        ("2001234567890", "2001234567890"),
        ("  2001234567890 ", "2001234567890"),
        ("200 1234 567890", "2001234567890"),
        ("2001234567890.0", "2001234567890"),
        ("20012345", "20012345"),
        ("N/A", None),
        ("2.00123E+12", None),
        ("1234567", None),
        ("\uff12\uff10\uff10\uff11\uff12\uff13\uff14\uff15", None),
    ],
)
def test_normalize_ean(raw: str, ean: str | None) -> None:
    assert normalize_ean(raw) == ean


def test_split_eans_drops_empty_fragments() -> None:
    assert split_eans("111, 222 ,,333", ",") == ["111", "222", "333"]


DEFAULT = StockParse()


@pytest.mark.parametrize(
    ("raw", "quantity", "note"),
    [
        ("12", 12, None),
        (" 12 ", 12, None),
        ("12,0", 12, None),
        ("12.0", 12, None),
        ("1 200", 1200, None),
        ("3,5", 3, NoteCode.FRACTION_FLOORED),
        (">10", 10, NoteCode.LOWER_BOUND),
        (">= 10", 10, NoteCode.LOWER_BOUND),
        ("50+", 50, NoteCode.LOWER_BOUND),
        ("-2", 0, NoteCode.NEGATIVE_CLAMPED),
        ("brak", None, None),
        ("", None, None),
        ("12 pcs", None, None),
    ],
)
def test_parse_stock_defaults(raw: str, quantity: int | None, note: NoteCode | None) -> None:
    parsed = parse_stock(raw, DEFAULT)
    assert (parsed.quantity, parsed.note) == (quantity, note)


def test_parse_stock_text_values_are_case_insensitive() -> None:
    rules = StockParse(text_values={"Brak": 0, "on request": 0})
    assert parse_stock("BRAK", rules).quantity == 0
    assert parse_stock("On Request", rules).note is NoteCode.TEXT_VALUE


def test_parse_stock_strict_options() -> None:
    rules = StockParse(decimal_comma=False, lower_bounds=False, fractions="skip", negative="skip")
    assert parse_stock("12,0", rules).quantity is None
    assert parse_stock(">10", rules).quantity is None
    assert parse_stock("2.5", rules).quantity is None
    assert parse_stock("-1", rules).quantity is None
    assert parse_stock("7", rules).quantity == 7
