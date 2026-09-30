"""Aggregation and product resolution rules."""

from __future__ import annotations

from pathlib import Path

import pytest

from stocksync.models import ExtractResult, StockRecord
from stocksync.pipeline import aggregate, resolve, resolve_column
from stocksync.product_index import load_product_index_csv


def extract_of(supplier: str, *rows: tuple[str, int]) -> ExtractResult:
    records = [StockRecord(ean, qty, supplier, n) for n, (ean, qty) in enumerate(rows, 2)]
    return ExtractResult(supplier, Path(f"{supplier}.csv"), records=records)


def test_shared_ean_is_summed_and_flagged() -> None:
    result = aggregate([extract_of("a", ("111", 10)), extract_of("b", ("111", 25), ("222", 1))])
    assert result.stock["111"].total == 35
    assert result.stock["111"].contributions == {"a": 10, "b": 25}
    assert result.shared_eans == ["111"]
    assert result.repeated_in_supplier == []


def test_repeated_ean_in_one_file_uses_the_lowest_value_and_lists_rows() -> None:
    result = aggregate([extract_of("a", ("111", 5), ("222", 1), ("111", 2), ("111", 9))])
    assert result.stock["111"].total == 2
    (repeated,) = result.repeated_in_supplier
    assert (repeated.supplier_id, repeated.ean) == ("a", "111")
    assert repeated.rows == ((2, 5), (4, 2), (5, 9))
    assert result.shared_eans == []


def test_repeated_in_one_file_then_summed_with_another_supplier() -> None:
    result = aggregate([extract_of("a", ("111", 5), ("111", 2)), extract_of("b", ("111", 10))])
    assert result.stock["111"].contributions == {"a": 2, "b": 10}
    assert result.stock["111"].total == 12


def test_resolve_maps_and_reports_unmatched() -> None:
    aggregation = aggregate([extract_of("a", ("111", 4), ("999", 2))])
    resolution = resolve(aggregation, {"111": "P1"})
    assert resolution.targets == {"P1": 4}
    assert [u.ean for u in resolution.unmatched] == ["999"]


def test_alternative_eans_of_one_product_are_not_double_counted() -> None:
    aggregation = aggregate([extract_of("a", ("111", 4), ("112", 4)), extract_of("b", ("112", 1))])
    resolution = resolve(aggregation, {"111": "P1", "112": "P1"})
    assert resolution.targets == {"P1": 5}
    (merged,) = resolution.merged_products
    assert (merged.product_id, merged.eans, merged.used) == ("P1", (("111", 4), ("112", 5)), 5)


def test_product_index_last_duplicate_wins_and_is_recorded(tmp_path: Path) -> None:
    path = tmp_path / "index.csv"
    path.write_text(
        "product_id,ean,name\n1,2001234567890,a\n2,2001234567890,b\n3,,c\n4,N/A,d\n",
        encoding="utf-8",
    )
    index = load_product_index_csv(path)
    assert index.by_ean == {"2001234567890": "2"}
    assert index.duplicate_eans == {"2001234567890": ["1", "2"]}


def test_resolve_column_by_name_is_case_insensitive() -> None:
    assert resolve_column(" Stock ", ("EAN", "STOCK")) == 1
    assert resolve_column(3, None) == 3
    with pytest.raises(ValueError, match="not found"):
        resolve_column("qty", ("EAN", "STOCK"))
