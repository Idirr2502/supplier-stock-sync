"""Core pipeline: extract -> aggregate -> resolve."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

from stocksync.config import ColumnRef, SupplierConfig
from stocksync.models import (
    AggregatedStock,
    Aggregation,
    ExtractResult,
    MergedProduct,
    RawRow,
    RepeatedEan,
    Resolution,
    RowNote,
    SkippedRow,
    SkipReason,
    StockRecord,
)
from stocksync.normalize import normalize_ean, parse_stock, split_eans
from stocksync.readers import read_rows


def resolve_column(ref: ColumnRef, header: tuple[str, ...] | None) -> int:
    """Turn a column reference (index or header name) into a 0-based index."""
    if isinstance(ref, int):
        return ref
    if header is None:
        raise ValueError(f"column {ref!r} is given by name but the file has no header")
    wanted = ref.strip().casefold()
    for index, name in enumerate(header):
        if name.strip().casefold() == wanted:
            return index
    raise ValueError(f"column {ref!r} not found in header {list(header)}")


def extract(config: SupplierConfig, path: Path) -> ExtractResult:
    """Read one catalogue file and normalise it into stock records."""
    result = ExtractResult(supplier_id=config.id, source_file=path)
    rows = list(read_rows(path, config))
    header = rows[config.header_rows - 1].cells if config.header_rows else None
    ean_col = resolve_column(config.columns.ean, header)
    stock_col = resolve_column(config.columns.stock, header)

    for row in rows[config.header_rows :]:
        _extract_row(config, row, ean_col, stock_col, result)
    return result


def _extract_row(
    config: SupplierConfig, row: RawRow, ean_col: int, stock_col: int, result: ExtractResult
) -> None:
    def skip(reason: SkipReason, detail: str) -> None:
        result.skipped.append(SkippedRow(config.id, row.source_row, reason, detail, row.cells))

    if max(ean_col, stock_col) >= len(row.cells):
        skip(SkipReason.MISSING_COLUMNS, f"row has {len(row.cells)} columns")
        return
    raw_ean, raw_stock = row.cells[ean_col].strip(), row.cells[stock_col].strip()
    if not raw_ean:
        skip(SkipReason.EMPTY_EAN, "")
        return
    if not raw_stock:
        skip(SkipReason.EMPTY_STOCK, "")
        return

    parsed = parse_stock(raw_stock, config.rules.stock_parse)
    if parsed.quantity is None:
        skip(SkipReason.UNPARSEABLE_STOCK, raw_stock)
        return

    rules = config.rules
    candidates = (
        split_eans(raw_ean, rules.multi_ean_separator) if rules.split_multi_ean else [raw_ean]
    )
    for candidate in candidates:
        ean = normalize_ean(candidate)
        if ean is None:
            skip(SkipReason.INVALID_EAN, candidate)
            continue
        result.records.append(StockRecord(ean, parsed.quantity, config.id, row.source_row))
    if parsed.note is not None:
        result.notes.append(RowNote(config.id, row.source_row, parsed.note, raw_stock))


def aggregate(results: Iterable[ExtractResult]) -> Aggregation:
    """Merge supplier extracts (one per supplier: its newest catalogue) by EAN."""
    aggregation = Aggregation()
    for result in results:
        rows_by_ean: dict[str, list[StockRecord]] = {}
        for record in result.records:
            rows_by_ean.setdefault(record.ean, []).append(record)
        for ean, records in rows_by_ean.items():
            quantity = min(r.quantity for r in records)
            if len(records) > 1:
                rows = tuple((r.source_row, r.quantity) for r in records)
                aggregation.repeated_in_supplier.append(RepeatedEan(result.supplier_id, ean, rows))
            entry = aggregation.stock.setdefault(ean, AggregatedStock(ean))
            entry.contributions[result.supplier_id] = quantity
    aggregation.shared_eans = [
        ean for ean, entry in aggregation.stock.items() if len(entry.contributions) > 1
    ]
    return aggregation


def resolve(aggregation: Aggregation, product_index: Mapping[str, str]) -> Resolution:
    """Map aggregated EAN stock onto product IDs from the BaseLinker product index."""
    resolution = Resolution()
    eans_of_product: dict[str, list[str]] = {}
    for ean, entry in aggregation.stock.items():
        product_id = product_index.get(ean)
        if product_id is None:
            resolution.unmatched.append(entry)
            continue
        resolution.product_for_ean[ean] = product_id
        eans_of_product.setdefault(product_id, []).append(ean)
        resolution.targets[product_id] = max(resolution.targets.get(product_id, 0), entry.total)
    resolution.merged_products = [
        MergedProduct(product_id, tuple((e, aggregation.stock[e].total) for e in eans))
        for product_id, eans in eans_of_product.items()
        if len(eans) > 1
    ]
    return resolution
