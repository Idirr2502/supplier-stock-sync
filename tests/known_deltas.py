"""Deliberate differences between the legacy pipeline and the new engine."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field


def _undo_float(value: str) -> str:
    """'5901234567890.0' -> '5901234567890' (pandas turned the column into floats)."""
    return re.sub(r"^(\d+)\.0$", r"\1", value)


@dataclass(frozen=True)
class KnownDelta:
    """One documented reason why the new output differs from the legacy output."""

    supplier: str
    bug: str
    summary: str
    stock_map: Mapping[str, str] = field(default_factory=dict)
    """Legacy stock text -> the integer text the new engine produces."""
    ean_fn: Callable[[str], str] | None = None
    stock_fn: Callable[[str], str] | None = None
    remove: tuple[tuple[str, str], ...] = ()
    """(ean, stock) rows the legacy emitted but the new engine rejects."""
    add_expected: slice | None = None
    """Rows (from fixtures/parity/expected.json) the legacy lost."""


KNOWN_DELTAS: tuple[KnownDelta, ...] = (
    KnownDelta(
        "supplier_b", "L3", "decimal-comma stock crashed `int()`; now 12,0 -> 12, 3,5 -> 3",
        stock_map={"12,0": "12", "3,5": "3"},
    ),
    KnownDelta(
        "supplier_c", "L1", "XLSX header skipped twice: first data row was lost",
        add_expected=slice(0, 1),
    ),
    KnownDelta(
        "supplier_c", "L9", "numeric XLSX columns read as floats: EAN '…0.0' never matched",
        ean_fn=_undo_float,
    ),
    KnownDelta(
        "supplier_c", "L9", "numeric XLSX stock read as floats: '45.0' crashed `int()`",
        stock_fn=_undo_float,
    ),
    KnownDelta(
        "supplier_d", "L3", "lower-bound stock crashed `int()`; now >10 -> 10, 50+ -> 50",
        stock_map={">10": "10", "50+": "50"},
    ),
    KnownDelta(
        "supplier_h", "L3", "negative stock was sent as-is; now clamped to 0",
        stock_map={"-2": "0"},
    ),
    KnownDelta(
        "supplier_h", "L12", "non-EAN value 'N/A' was passed on; now rejected as invalid_ean",
        remove=(("N/A", "5"),),
    ),
    KnownDelta(
        "supplier_i", "L3", "word stock 'brak' crashed `int()`; now mapped to 0 via text_values",
        stock_map={"brak": "0"},
    ),
    KnownDelta(
        "supplier_j", "L2", "catalogue was downloaded but never processed",
        add_expected=slice(None),
    ),
)  # fmt: skip
