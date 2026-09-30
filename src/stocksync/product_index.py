"""EAN -> product ID index of the BaseLinker inventory."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path

from stocksync.normalize import normalize_ean
from stocksync.readers.csv_reader import decode_catalogue


@dataclass(slots=True)
class ProductIndex:
    """EAN -> product ID, plus EANs that appeared on more than one product."""

    by_ean: dict[str, str] = field(default_factory=dict)
    duplicate_eans: dict[str, list[str]] = field(default_factory=dict)
    """EAN -> every product ID it was found on (the last one is used)."""

    def add(self, ean: str, product_id: str) -> None:
        """Register a product; a repeated EAN keeps the last product and is recorded."""
        previous = self.by_ean.get(ean)
        if previous is not None and previous != product_id:
            self.duplicate_eans.setdefault(ean, [previous]).append(product_id)
        self.by_ean[ean] = product_id


def load_product_index_csv(
    path: Path, *, id_column: int = 0, ean_column: int = 1, header: bool = True
) -> ProductIndex:
    """Build the index from a CSV export (product ID and EAN columns, comma separated)."""
    text = decode_catalogue(path.read_bytes(), "utf-8")
    rows = list(csv.reader(io.StringIO(text, newline="")))
    index = ProductIndex()
    for row in rows[1:] if header else rows:
        if len(row) <= max(id_column, ean_column):
            continue
        ean = normalize_ean(row[ean_column])
        product_id = row[id_column].strip()
        if ean and product_id:
            index.add(ean, product_id)
    return index
