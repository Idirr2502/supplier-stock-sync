"""Planning a stock update: which catalogues can be used, and what each product should hold."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from stocksync.baselinker.snapshot import InventorySnapshot
from stocksync.catalogues import StoredCatalogue
from stocksync.config import SupplierConfig
from stocksync.guards import content_problems, plan_violations, stale_problem
from stocksync.issues import Issue
from stocksync.models import Aggregation, ExtractResult, Resolution, StockRecord
from stocksync.pipeline import aggregate, extract, resolve
from stocksync.policy import Policy
from stocksync.state import AppliedCatalogue


@dataclass(slots=True)
class SupplierOutcome:
    supplier_id: str
    catalogue: StoredCatalogue | None
    extract: ExtractResult | None = None
    held: list[Issue] = field(default_factory=list)
    """Why this supplier's catalogue is not used (empty: it is used)."""
    disappeared: list[str] = field(default_factory=list)
    """EANs applied last time that are missing from this catalogue."""
    kept_missing: bool = False
    """`on_missing: keep`: disappeared EANs keep their last applied quantity."""

    @property
    def is_held(self) -> bool:
        return bool(self.held)


@dataclass(frozen=True, slots=True)
class Change:
    product_id: str
    sku: str
    name: str
    old: int
    new: int
    eans: tuple[str, ...]
    suppliers: tuple[str, ...]
    disappeared: bool = False
    """Zeroed because it vanished from every catalogue that listed it: verify."""

    @property
    def kind(self) -> str:
        if self.new == 0:
            return "zeroed"
        if self.old == 0:
            return "restocked"
        return "increased" if self.new > self.old else "decreased"


@dataclass(slots=True)
class UpdatePlan:
    suppliers: dict[str, SupplierOutcome]
    aggregation: Aggregation
    resolution: Resolution
    changes: list[Change] = field(default_factory=list)
    unchanged: int = 0
    held_products: list[str] = field(default_factory=list)
    """Products fed only by held suppliers: left as they are."""
    disappeared_covered: list[tuple[str, str]] = field(default_factory=list)
    """(ean, supplier) gone from that supplier but still stocked by another one."""
    violations: list[Issue] = field(default_factory=list)
    labels: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    """product_id -> (sku, name) from the shop, for readable report sections."""

    @property
    def managed_products(self) -> int:
        return len(self.changes) + self.unchanged + len(self.held_products)

    @property
    def usable_suppliers(self) -> list[str]:
        return [s for s, o in self.suppliers.items() if not o.is_held]

    def stock_update(self, warehouse_id: str) -> dict[str, dict[str, int]]:
        """The changes in the shape updateInventoryProductsStock expects."""
        return {c.product_id: {warehouse_id: c.new} for c in self.changes}


def evaluate_supplier(
    config: SupplierConfig,
    catalogue: StoredCatalogue | None,
    applied: AppliedCatalogue | None,
    policy: Policy,
    now: dt.datetime,
) -> SupplierOutcome:
    """Read the supplier's newest catalogue and decide whether it can be used."""
    outcome = SupplierOutcome(config.id, catalogue)
    if catalogue is None:
        outcome.held.append(Issue("no_catalogue", {"supplier": config.id}))
        return outcome
    if problem := stale_problem(config, catalogue, policy, now):
        outcome.held.append(problem)
        return outcome
    try:
        outcome.extract = extract(config, catalogue.path)
    except Exception as exc:
        outcome.held.append(Issue("unreadable", {"supplier": config.id, "error": str(exc)}))
        return outcome
    outcome.held.extend(content_problems(outcome.extract, applied, policy))
    if not outcome.held and applied:
        present = {r.ean for r in outcome.extract.records}
        outcome.disappeared = sorted(set(applied.stock) - present)
        outcome.kept_missing = config.on_missing == "keep"
    return outcome


def _stand_in(supplier_id: str, stock: Mapping[str, int]) -> ExtractResult:
    """Last applied quantities presented as an extract (for held suppliers / kept EANs)."""
    records = [StockRecord(ean, qty, supplier_id, 0) for ean, qty in stock.items()]
    return ExtractResult(supplier_id, Path("<last applied>"), records=records)


def build_plan(
    configs: Mapping[str, SupplierConfig],
    catalogues: Mapping[str, StoredCatalogue | None],
    applied: Mapping[str, AppliedCatalogue],
    snapshot: InventorySnapshot,
    policy: Policy,
    now: dt.datetime,
) -> UpdatePlan:
    outcomes = {
        sid: evaluate_supplier(config, catalogues.get(sid), applied.get(sid), policy, now)
        for sid, config in configs.items()
    }
    held = {sid for sid, o in outcomes.items() if o.is_held}

    extracts: list[ExtractResult] = []
    for sid, outcome in outcomes.items():
        previous = applied.get(sid)
        if outcome.is_held:
            if previous:
                extracts.append(_stand_in(sid, previous.stock))
            continue
        assert outcome.extract is not None
        current = outcome.extract
        if outcome.kept_missing and previous and outcome.disappeared:
            kept = _stand_in(sid, {e: previous.stock[e] for e in outcome.disappeared})
            current = ExtractResult(
                sid, current.source_file, current.records + kept.records, current.skipped
            )
        extracts.append(current)

    aggregation = aggregate(extracts)
    resolution = resolve(aggregation, snapshot.index.by_ean)

    suppliers_of: dict[str, set[str]] = {}
    eans_of: dict[str, set[str]] = {}
    for ean, product_id in resolution.product_for_ean.items():
        suppliers_of.setdefault(product_id, set()).update(aggregation.stock[ean].contributions)
        eans_of.setdefault(product_id, set()).add(ean)
    held_products = sorted(p for p, s in suppliers_of.items() if s <= held)
    targets = {p: q for p, q in resolution.targets.items() if p not in held_products}

    plan = UpdatePlan(
        outcomes, aggregation, resolution, held_products=held_products, labels=snapshot.labels
    )
    vanished: set[str] = set()
    for sid, outcome in outcomes.items():
        if outcome.kept_missing:
            continue
        for ean in outcome.disappeared:
            if ean in aggregation.stock:
                plan.disappeared_covered.append((ean, sid))
                continue
            gone = snapshot.index.by_ean.get(ean)
            if gone and gone not in targets and gone not in held_products:
                targets[gone] = 0
                vanished.add(gone)
                eans_of.setdefault(gone, set()).add(ean)
                suppliers_of.setdefault(gone, set()).add(sid)

    for product_id, new in sorted(targets.items()):
        old = snapshot.stock.get(product_id, 0)
        if new == old:
            plan.unchanged += 1
            continue
        sku, name = snapshot.labels.get(product_id, ("", ""))
        plan.changes.append(
            Change(
                product_id,
                sku,
                name,
                old,
                new,
                tuple(sorted(eans_of.get(product_id, ()))),
                tuple(sorted(suppliers_of.get(product_id, ()))),
                disappeared=product_id in vanished,
            )
        )

    plan.violations = plan_violations(
        zeroed=sum(1 for c in plan.changes if c.new == 0 and c.old > 0),
        managed=plan.managed_products,
        unmatched=len(resolution.unmatched),
        catalogue_eans=len(aggregation.stock),
        usable_suppliers=plan.usable_suppliers,
        policy=policy,
    )
    return plan


def applied_after(
    plan: UpdatePlan, previous: Mapping[str, AppliedCatalogue], now: dt.datetime
) -> dict[str, AppliedCatalogue]:
    """The "last applied" state once this plan has been sent successfully."""
    result = dict(previous)
    for sid, outcome in plan.suppliers.items():
        if outcome.is_held or outcome.catalogue is None:
            continue
        stock = {
            ean: entry.contributions[sid]
            for ean, entry in plan.aggregation.stock.items()
            if sid in entry.contributions
        }
        result[sid] = AppliedCatalogue(sid, outcome.catalogue.sha256, now, stock)
    return result
