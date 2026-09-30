"""Plain data records passed between pipeline stages."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path


class SkipReason(StrEnum):
    """Why a catalogue row did not produce a stock record."""

    MISSING_COLUMNS = "missing_columns"
    EMPTY_EAN = "empty_ean"
    EMPTY_STOCK = "empty_stock"
    INVALID_EAN = "invalid_ean"
    UNPARSEABLE_STOCK = "unparseable_stock"


class NoteCode(StrEnum):
    """Non-fatal adjustments made while normalising a row."""

    LOWER_BOUND = "lower_bound"
    TEXT_VALUE = "text_value"
    FRACTION_FLOORED = "fraction_floored"
    NEGATIVE_CLAMPED = "negative_clamped"


@dataclass(frozen=True, slots=True)
class RawRow:
    """One row as read from a catalogue file, every cell rendered as text."""

    source_row: int
    cells: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StockRecord:
    """A normalised (EAN, quantity) pair coming from one supplier row."""

    ean: str
    quantity: int
    supplier_id: str
    source_row: int


@dataclass(frozen=True, slots=True)
class SkippedRow:
    """A row that was rejected, with the reason and the original cells."""

    supplier_id: str
    source_row: int
    reason: SkipReason
    detail: str
    cells: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RowNote:
    """A row that was accepted after an adjustment worth reporting."""

    supplier_id: str
    source_row: int
    code: NoteCode
    detail: str


@dataclass(slots=True)
class ExtractResult:
    """Everything extracted from a single supplier catalogue file."""

    supplier_id: str
    source_file: Path
    records: list[StockRecord] = field(default_factory=list)
    skipped: list[SkippedRow] = field(default_factory=list)
    notes: list[RowNote] = field(default_factory=list)


@dataclass(slots=True)
class AggregatedStock:
    """Stock of one EAN, broken down by the suppliers that report it."""

    ean: str
    contributions: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        """Stock across all suppliers: an EAN stocked by several suppliers is summed."""
        return sum(self.contributions.values())


@dataclass(frozen=True, slots=True)
class RepeatedEan:
    """The same EAN listed on several rows of one supplier file."""

    supplier_id: str
    ean: str
    rows: tuple[tuple[int, int], ...]
    """(source_row, quantity) of every occurrence, in file order."""

    @property
    def used(self) -> int:
        return min(quantity for _, quantity in self.rows)


@dataclass(frozen=True, slots=True)
class MergedProduct:
    """Several EANs resolved to one product (alternative barcodes of one item)."""

    product_id: str
    eans: tuple[tuple[str, int], ...]
    """(ean, aggregated quantity) of every EAN pointing at the product."""

    @property
    def used(self) -> int:
        return max(quantity for _, quantity in self.eans)


@dataclass(slots=True)
class Aggregation:
    """Result of merging all supplier extracts by EAN."""

    stock: dict[str, AggregatedStock] = field(default_factory=dict)
    shared_eans: list[str] = field(default_factory=list)
    """EANs reported by more than one supplier (summed; worth a human check)."""
    repeated_in_supplier: list[RepeatedEan] = field(default_factory=list)
    """EANs listed more than once in one supplier file (lowest quantity used)."""


@dataclass(slots=True)
class Resolution:
    """Aggregated stock mapped onto BaseLinker product IDs."""

    targets: dict[str, int] = field(default_factory=dict)
    """product_id -> target quantity."""
    product_for_ean: dict[str, str] = field(default_factory=dict)
    unmatched: list[AggregatedStock] = field(default_factory=list)
    """EANs present in supplier catalogues but not in the product index."""
    merged_products: list[MergedProduct] = field(default_factory=list)
    """Products reached through more than one EAN (highest quantity used)."""
