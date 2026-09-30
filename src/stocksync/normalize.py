"""Turning raw cell text into clean EANs and non-negative integer quantities."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from stocksync.config import StockParse
from stocksync.models import NoteCode

EAN_LENGTHS = range(8, 15)
_FLOAT_ARTEFACT = re.compile(r"^(\d+)\.0+$")
_LOWER_BOUND = re.compile(r"^(?:>=?\s*(\d+)|(\d+)\s*\+)$")
NBSP = "\u00a0"
_NUMBER = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def normalize_ean(raw: str) -> str | None:
    """Return the EAN as a digit string, or None when it is not a plausible EAN."""
    ean = raw.replace(NBSP, "").replace(" ", "").strip()
    if artefact := _FLOAT_ARTEFACT.match(ean):
        ean = artefact.group(1)
    if ean.isascii() and ean.isdigit() and len(ean) in EAN_LENGTHS:
        return ean
    return None


def split_eans(raw: str, separator: str) -> list[str]:
    """Split a cell listing several EANs; empty fragments are dropped."""
    return [part.strip() for part in raw.split(separator) if part.strip()]


@dataclass(frozen=True, slots=True)
class ParsedStock:
    quantity: int | None
    """None when the value must be skipped."""
    note: NoteCode | None = None


def parse_stock(raw: str, rules: StockParse) -> ParsedStock:
    """Parse a stock cell according to the supplier's `stock_parse` rules."""
    text = raw.replace(NBSP, " ").strip()
    for word, mapped in rules.text_values.items():
        if text.casefold() == word.casefold():
            return ParsedStock(mapped, NoteCode.TEXT_VALUE)

    compact = text.replace(" ", "")
    if rules.lower_bounds and (bound := _LOWER_BOUND.match(compact)):
        return ParsedStock(int(bound.group(1) or bound.group(2)), NoteCode.LOWER_BOUND)

    if rules.decimal_comma:
        compact = compact.replace(",", ".")
    if not _NUMBER.match(compact):
        return ParsedStock(None)

    value = float(compact)
    note: NoteCode | None = None
    if not value.is_integer():
        if rules.fractions == "skip":
            return ParsedStock(None)
        note = NoteCode.FRACTION_FLOORED
    quantity = math.floor(value)
    if quantity < 0:
        if rules.negative == "skip":
            return ParsedStock(None)
        quantity, note = 0, NoteCode.NEGATIVE_CLAMPED
    return ParsedStock(quantity, note)
