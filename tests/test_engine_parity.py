"""Parity of the new engine with the legacy pipeline."""

from __future__ import annotations

from collections import Counter

import pytest

from tests.known_deltas import KNOWN_DELTAS, KnownDelta
from tests.parity_support import (
    apply_deltas,
    end_to_end,
    expected,
    legacy_extract,
    new_extract,
    spec_targets,
    supplier_configs,
    unexplained_product_diffs,
)

SUPPLIERS = sorted(supplier_configs())


def test_every_fixture_supplier_has_a_config() -> None:
    fixture_suppliers = sorted(k for k in expected() if not k.startswith("_"))
    assert fixture_suppliers == SUPPLIERS


@pytest.mark.parametrize("supplier", SUPPLIERS)
def test_new_engine_matches_fixture_specification(supplier: str) -> None:
    result = new_extract(supplier)
    spec = expected()[supplier]
    assert [[r.ean, r.quantity] for r in result.records] == spec["records"]
    assert [[s.source_row, s.reason.value] for s in result.skipped] == spec["skipped"]


@pytest.mark.parametrize("supplier", SUPPLIERS)
def test_legacy_plus_known_deltas_equals_new_engine(supplier: str) -> None:
    outcome = apply_deltas(supplier, legacy_extract(supplier))
    new_rows = Counter((r.ean, r.quantity) for r in new_extract(supplier).records)
    assert outcome.rows == new_rows


@pytest.mark.parametrize("delta", KNOWN_DELTAS, ids=lambda d: f"{d.supplier}-{d.bug}")
def test_every_known_delta_is_still_needed(delta: KnownDelta) -> None:
    outcome = apply_deltas(delta.supplier, legacy_extract(delta.supplier))
    changed = {id(d): n for d, n in outcome.applied}
    assert changed[id(delta)] > 0, "delta no longer changes anything: remove it"
    assert [k for d, k in outcome.unused_stock_keys if d is delta] == []


def test_new_engine_final_stock_matches_specification() -> None:
    assert end_to_end().new.targets == spec_targets()


def test_end_to_end_differences_are_all_explained() -> None:
    assert unexplained_product_diffs(end_to_end()) == {}


def test_shared_ean_is_summed_where_legacy_kept_the_last_supplier() -> None:
    e2e = end_to_end()
    shared = str(expected()["_shared_ean"])
    assert e2e.aggregation.shared_eans == [shared]
    assert e2e.aggregation.stock[shared].contributions == {"supplier_e": 4, "supplier_g": 6}
    product_id = e2e.new.product_for_ean[shared]
    assert e2e.new.targets[product_id] == 10
    assert e2e.legacy[product_id] == "6"


def test_repeated_ean_within_one_file_uses_the_lower_value() -> None:
    e2e = end_to_end()
    (repeated,) = e2e.aggregation.repeated_in_supplier
    assert (repeated.supplier_id, repeated.rows, repeated.used) == (
        "supplier_g",
        ((10, 2), (11, 3)),
        2,
    )
    assert e2e.aggregation.stock[repeated.ean].contributions == {"supplier_g": 2}
    product_id = e2e.new.product_for_ean[repeated.ean]
    assert e2e.legacy[product_id] == "3"


def test_legacy_run_crashed_before_sending_anything() -> None:
    outcome = end_to_end().legacy_outcome
    assert "exit_code: 1" in outcome
    assert "invalid literal for int()" in outcome
