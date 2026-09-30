"""Shared logic for comparing the new engine with the legacy golden files."""

from __future__ import annotations

import csv
import json
from collections import Counter
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from stocksync.config import SupplierConfig, load_supplier_configs
from stocksync.models import Aggregation, ExtractResult, Resolution
from stocksync.pipeline import aggregate, extract, resolve
from stocksync.product_index import load_product_index_csv
from tests.known_deltas import KNOWN_DELTAS, KnownDelta

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "parity"
GOLDEN = ROOT / "tests" / "golden"
SUPPLIERS_DIR = ROOT / "suppliers"

LegacyRow = tuple[str, str]


@cache
def supplier_configs() -> dict[str, SupplierConfig]:
    return load_supplier_configs(SUPPLIERS_DIR)


@cache
def expected() -> dict[str, dict[str, list[list[object]]]]:
    data: dict[str, dict[str, list[list[object]]]] = json.loads(
        (FIXTURES / "expected.json").read_text(encoding="utf-8")
    )
    return data


def read_legacy_csv(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.reader(handle))


def legacy_extract(supplier: str) -> list[LegacyRow]:
    rows = read_legacy_csv(GOLDEN / supplier / "eanStock.csv")
    return [(ean, stock) for ean, stock in rows]


def catalogue_path(supplier: str) -> Path:
    return next((FIXTURES / supplier).glob("catalogue.*"))


def new_extract(supplier: str) -> ExtractResult:
    return extract(supplier_configs()[supplier], catalogue_path(supplier))


@dataclass
class DeltaOutcome:
    """What applying the known deltas to one supplier's legacy output produced."""

    rows: Counter[tuple[str, int]]
    touched_eans: set[str] = field(default_factory=set)
    applied: list[tuple[KnownDelta, int]] = field(default_factory=list)
    """Each delta with the number of rows it changed."""
    unused_stock_keys: list[tuple[KnownDelta, str]] = field(default_factory=list)


def apply_deltas(supplier: str, legacy: list[LegacyRow]) -> DeltaOutcome:
    """Transform legacy rows by the supplier's known deltas into expected new rows."""
    rows = list(legacy)
    outcome = DeltaOutcome(rows=Counter())
    for delta in (d for d in KNOWN_DELTAS if d.supplier == supplier):
        before = list(rows)
        if delta.stock_map:
            present = {s for _, s in rows}
            outcome.unused_stock_keys += [(delta, k) for k in delta.stock_map if k not in present]
            rows = [(e, delta.stock_map.get(s, s)) for e, s in rows]
        if delta.ean_fn:
            rows = [(delta.ean_fn(e), s) for e, s in rows]
        if delta.stock_fn:
            rows = [(e, delta.stock_fn(s)) for e, s in rows]
        for removed in delta.remove:
            rows.remove(removed)
        if delta.add_expected is not None:
            added = expected()[supplier]["records"][delta.add_expected]
            rows.extend((str(e), str(q)) for e, q in added)
        changed = Counter(before) - Counter(rows)
        new = Counter(rows) - Counter(before)
        outcome.touched_eans |= {e for e, _ in changed} | {e for e, _ in new}
        outcome.applied.append((delta, max(changed.total(), new.total())))
    outcome.rows = Counter((ean, int(stock)) for ean, stock in rows)
    return outcome


@dataclass
class EndToEnd:
    """Legacy vs new final stock per product ID."""

    legacy: dict[str, str]
    """product_id -> stock text the legacy would have sent (last row wins)."""
    new: Resolution
    aggregation: Aggregation
    explained_eans: set[str]
    legacy_outcome: str


@cache
def end_to_end() -> EndToEnd:
    legacy: dict[str, str] = {}
    for product_id, stock in read_legacy_csv(GOLDEN / "e2e" / "idStock.csv"):
        legacy[product_id] = stock

    results = [new_extract(s) for s in supplier_configs()]
    aggregation = aggregate(results)
    index = load_product_index_csv(FIXTURES / "product_index.csv")
    resolution = resolve(aggregation, index.by_ean)

    explained: set[str] = set(aggregation.shared_eans)
    explained |= {repeated.ean for repeated in aggregation.repeated_in_supplier}
    for supplier in supplier_configs():
        explained |= apply_deltas(supplier, legacy_extract(supplier)).touched_eans
    outcome = (GOLDEN / "e2e" / "updateStock_outcome.txt").read_text(encoding="utf-8")
    return EndToEnd(legacy, resolution, aggregation, explained, outcome)


def spec_targets() -> dict[str, int]:
    """Final stock per product derived only from the fixture specification."""
    per_ean: Counter[str] = Counter()
    for supplier, spec in expected().items():
        if supplier.startswith("_"):
            continue
        lowest: dict[str, int] = {}
        for ean, qty in spec["records"]:
            key, quantity = str(ean), int(str(qty))
            lowest[key] = min(quantity, lowest.get(key, quantity))
        per_ean.update(lowest)
    index = {ean: pid for pid, ean, _ in read_legacy_csv(FIXTURES / "product_index.csv")[1:]}
    return {index[ean]: qty for ean, qty in per_ean.items() if ean in index}


def as_int(text: str) -> int | None:
    """How the legacy `int(stock)` would have treated a value (None = crash)."""
    try:
        return int(text)
    except ValueError:
        return None


def unexplained_product_diffs(e2e: EndToEnd) -> dict[str, tuple[int | None, int | None]]:
    """Products whose final stock differs and no known delta or policy explains it."""
    eans_of: dict[str, set[str]] = {}
    for ean, product_id in e2e.new.product_for_ean.items():
        eans_of.setdefault(product_id, set()).add(ean)
    diffs: dict[str, tuple[int | None, int | None]] = {}
    for product_id in e2e.legacy.keys() | e2e.new.targets.keys():
        old = as_int(e2e.legacy[product_id]) if product_id in e2e.legacy else None
        new = e2e.new.targets.get(product_id)
        if old != new and not eans_of.get(product_id, set()) & e2e.explained_eans:
            diffs[product_id] = (old, new)
    return diffs
