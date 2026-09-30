"""CSV catalogue reader: tolerant decoding and delimiter detection."""

from __future__ import annotations

import csv
import io
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from stocksync.models import RawRow

DELIMITER_CANDIDATES = (";", ",", "\t", "|")
SNIFF_LINES = 20


def decode_catalogue(data: bytes, encoding: str) -> str:
    """Decode file bytes without ever failing on a stray byte."""
    codec = "utf-8-sig" if encoding.lower().replace("_", "-") in ("utf-8", "utf8") else encoding
    return data.decode(codec, errors="replace").replace("\0", "")


def detect_delimiter(text: str) -> str:
    """Pick the delimiter that splits the first lines into the most consistent columns."""
    sample = [line for line in text.splitlines() if line.strip()][:SNIFF_LINES]
    best, best_score = ",", (0, 0)
    for candidate in DELIMITER_CANDIDATES:
        widths = Counter(len(row) for row in csv.reader(sample, delimiter=candidate))
        width, lines = widths.most_common(1)[0] if widths else (0, 0)
        if width < 2:
            continue
        score = (lines, width)
        if score > best_score:
            best, best_score = candidate, score
    return best


def read_csv_rows(path: Path, *, encoding: str, delimiter: str) -> Iterator[RawRow]:
    """Yield every non-blank record of a CSV file; `delimiter="auto"` sniffs it."""
    text = decode_catalogue(path.read_bytes(), encoding)
    if delimiter == "auto":
        delimiter = detect_delimiter(text)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    for number, cells in enumerate(reader, start=1):
        if any(cell.strip() for cell in cells):
            yield RawRow(source_row=number, cells=tuple(cells))
