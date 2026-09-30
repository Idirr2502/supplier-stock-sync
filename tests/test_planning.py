"""Planning rules, on the scenarios agreed for the business logic."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from stocksync.baselinker.snapshot import InventorySnapshot
from stocksync.catalogues import CatalogueStore, StoredCatalogue
from stocksync.config import SupplierConfig
from stocksync.planning import UpdatePlan, applied_after, build_plan
from stocksync.policy import Policy
from stocksync.product_index import ProductIndex
from stocksync.sources.base import Delivery
from stocksync.state import AppliedCatalogue

NOW = dt.datetime(2026, 9, 30, 1, 0, tzinfo=dt.UTC)
POLICY = Policy()

EAN = {"x": "2000000000011", "y": "2000000000028", "z": "2000000000035", "w": "2000000000042"}
PRODUCT = {"x": "P1", "y": "P2", "z": "P3", "w": "P4"}


def config(sid: str, **extra: object) -> SupplierConfig:
    return SupplierConfig.model_validate(
        {"id": sid, "format": "csv", "columns": {"ean": 0, "stock": 1}, **extra}
    )


class World:
    """Suppliers, their newest catalogues, last applied state and the shop."""

    def __init__(self, tmp_path: Path) -> None:
        self.store = CatalogueStore(tmp_path)
        self.configs = {"a": config("a"), "b": config("b")}
        self.catalogues: dict[str, StoredCatalogue | None] = {"a": None, "b": None}
        self.applied: dict[str, AppliedCatalogue] = {}
        self.shop = {pid: 0 for pid in PRODUCT.values()}

    def catalogue(self, sid: str, rows: dict[str, int | str], *, age_days: float = 0) -> None:
        text = "ean,stock\n" + "".join(f"{EAN[k]},{v}\n" for k, v in rows.items())
        path = self.store.staging / f"{sid}.csv"
        path.write_text(text, encoding="utf-8")
        received = NOW - dt.timedelta(days=age_days)
        stored, _ = self.store.accept(Delivery(path, f"{sid}.csv", "test"), sid, received)
        self.catalogues[sid] = stored

    def last_applied(self, sid: str, rows: dict[str, int]) -> None:
        stock = {EAN[k]: v for k, v in rows.items()}
        self.applied[sid] = AppliedCatalogue(sid, "old", NOW - dt.timedelta(days=1), stock)

    def plan(self, policy: Policy = POLICY) -> UpdatePlan:
        index = ProductIndex()
        for key, ean in EAN.items():
            index.add(ean, PRODUCT[key])
        snapshot = InventorySnapshot(index=index, stock=dict(self.shop))
        return build_plan(self.configs, self.catalogues, self.applied, snapshot, policy, NOW)


def targets(plan: UpdatePlan) -> dict[str, int]:
    """New stock per product for every product the plan would change."""
    return {c.product_id: c.new for c in plan.changes}


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def test_same_ean_from_two_suppliers_is_summed(world: World) -> None:
    world.catalogue("a", {"x": 10})
    world.catalogue("b", {"x": 25})
    plan = world.plan()
    assert targets(plan) == {"P1": 35}
    assert plan.aggregation.shared_eans == [EAN["x"]]


def test_gone_at_one_supplier_but_stocked_by_another(world: World) -> None:
    """A dropped the product, B still has 10: the shop gets 10, not 0."""
    world.shop.update({"P1": 15, "P2": 1, "P3": 1, "P4": 1})
    world.last_applied("a", {"x": 5, "y": 1, "z": 1, "w": 1})
    world.last_applied("b", {"x": 10})
    world.catalogue("a", {"y": 1, "z": 1, "w": 1})
    world.catalogue("b", {"x": 10})
    plan = world.plan()
    assert plan.suppliers["a"].held == []
    assert targets(plan) == {"P1": 10}
    assert (EAN["x"], "a") in plan.disappeared_covered
    assert not plan.changes[0].disappeared


def test_gone_everywhere_is_zeroed_and_flagged(world: World) -> None:
    world.shop["P1"] = 7
    world.last_applied("a", {"x": 7, "y": 3, "z": 1, "w": 1})
    world.catalogue("a", {"y": 3, "z": 1, "w": 1})
    world.catalogue("b", {"z": 1})
    policy = Policy.model_validate({"guards": {"max_zeroed_products": 0.5}})
    plan = world.plan(policy)
    (change,) = [c for c in plan.changes if c.product_id == "P1"]
    assert (change.new, change.kind, change.disappeared) == (0, "zeroed", True)


def test_on_missing_keep_leaves_the_last_quantity(world: World) -> None:
    world.configs["a"] = config("a", on_missing="keep")
    world.shop["P1"] = 7
    world.last_applied("a", {"x": 7, "y": 3})
    world.catalogue("a", {"y": 3})
    world.catalogue("b", {"z": 1})
    assert "P1" not in targets(world.plan())


def test_stale_supplier_keeps_its_products_and_its_share(world: World) -> None:
    """A is 4 days old: its own products stay; shared ones use A's last share (5 + 10)."""
    world.shop.update({"P1": 12, "P2": 9})
    world.last_applied("a", {"x": 5, "y": 9})
    world.catalogue("a", {"x": 0, "y": 0}, age_days=4)
    world.catalogue("b", {"x": 10})
    plan = world.plan()
    assert targets(plan) == {"P1": 15}
    assert plan.held_products == ["P2"]
    assert plan.suppliers["a"].held[0].code == "stale"
    assert "days old" in str(plan.suppliers["a"].held[0])


def test_supplier_override_of_the_age_limit(world: World) -> None:
    world.configs["a"] = config("a", max_age_days=7)
    world.catalogue("a", {"x": 3}, age_days=4)
    world.catalogue("b", {"y": 1})
    assert targets(world.plan()) == {"P1": 3, "P2": 1}


def test_shrunken_catalogue_is_not_used(world: World) -> None:
    world.shop.update({"P1": 4, "P2": 4, "P3": 4, "P4": 4})
    world.last_applied("a", {"x": 4, "y": 4, "z": 4, "w": 4})
    world.catalogue("a", {"x": 4})
    world.catalogue("b", {"x": 1})
    plan = world.plan()
    assert "shrank from 4 to 1 EANs" in str(plan.suppliers["a"].held[0])
    assert targets(plan) == {"P1": 5}
    assert sorted(plan.held_products) == ["P2", "P3", "P4"]


def test_broken_rows_hold_the_supplier(world: World) -> None:
    world.catalogue("a", {"x": "n/a", "y": "?", "z": 3})
    world.catalogue("b", {"w": 2})
    plan = world.plan()
    assert plan.suppliers["a"].held[0].code == "skipped_rows"
    assert targets(plan) == {"P4": 2}


def test_missing_catalogue_holds_only_that_supplier(world: World) -> None:
    world.catalogue("b", {"w": 2})
    plan = world.plan()
    assert [str(i) for i in plan.suppliers["a"].held] == ["a: no catalogue received yet"]
    assert targets(plan) == {"P4": 2}
    assert plan.violations == []


def test_too_many_zeros_abort_the_run(world: World) -> None:
    world.shop.update({"P1": 5, "P2": 5, "P3": 5, "P4": 5})
    world.catalogue("a", {"x": 0, "y": 0, "z": 5, "w": 5})
    plan = world.plan()
    assert any("would set 2 of 4 products to zero" in str(v) for v in plan.violations)


def test_mostly_unknown_eans_abort_the_run(world: World, tmp_path: Path) -> None:
    unknown = tmp_path / "u.csv"
    unknown.write_text(
        "ean,stock\n" + "".join(f"20999999999{n:02d},1\n" for n in range(9)) + f"{EAN['x']},1\n",
        encoding="utf-8",
    )
    stored, _ = world.store.accept(Delivery(unknown, "u.csv", "t"), "a", NOW)
    world.catalogues["a"] = stored
    assert [v.code for v in world.plan().violations] == ["too_many_unmatched"]


def test_nothing_changes_when_the_shop_already_matches(world: World) -> None:
    world.shop["P1"] = 3
    world.catalogue("a", {"x": 3})
    plan = world.plan()
    assert (plan.changes, plan.unchanged) == ([], 1)


def test_applied_state_records_usable_suppliers_only(world: World) -> None:
    world.last_applied("a", {"x": 1})
    world.catalogue("a", {"x": 2}, age_days=5)
    world.catalogue("b", {"y": 4})
    plan = world.plan()
    after = applied_after(plan, world.applied, NOW)
    assert after["a"] == world.applied["a"]
    assert after["b"].stock == {EAN["y"]: 4}
