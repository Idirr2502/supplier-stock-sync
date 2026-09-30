"""Safety rules, in two levels."""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection

from stocksync.catalogues import StoredCatalogue
from stocksync.config import SupplierConfig
from stocksync.issues import Issue
from stocksync.models import ExtractResult
from stocksync.policy import Policy
from stocksync.state import AppliedCatalogue


def stale_problem(
    config: SupplierConfig, catalogue: StoredCatalogue, policy: Policy, now: dt.datetime
) -> Issue | None:
    limit = config.max_age_days or policy.freshness.max_age_days
    age_days = catalogue.age(now) / dt.timedelta(days=1)
    if age_days > limit:
        return Issue("stale", {"supplier": config.id, "age_days": age_days, "limit_days": limit})
    return None


def content_problems(
    extract: ExtractResult, applied: AppliedCatalogue | None, policy: Policy
) -> list[Issue]:
    """Checks on a readable catalogue, against what was applied last time."""
    supplier = extract.supplier_id
    rows_used = len({r.source_row for r in extract.records})
    rows_total = rows_used + len({s.source_row for s in extract.skipped})
    if rows_used == 0:
        return [Issue("no_rows", {"supplier": supplier})]
    problems = []
    skipped_share = 1 - rows_used / rows_total
    if skipped_share > policy.guards.max_skipped_rows:
        problems.append(
            Issue(
                "skipped_rows",
                {
                    "supplier": supplier,
                    "share": skipped_share,
                    "limit": policy.guards.max_skipped_rows,
                },
            )
        )
    if applied and applied.stock:
        before, now = len(applied.stock), len({r.ean for r in extract.records})
        shrink = 1 - now / before
        if shrink > policy.guards.max_catalogue_shrink:
            problems.append(
                Issue(
                    "shrunk",
                    {
                        "supplier": supplier,
                        "before": before,
                        "now": now,
                        "share": shrink,
                        "limit": policy.guards.max_catalogue_shrink,
                    },
                )
            )
    return problems


def plan_violations(
    *,
    zeroed: int,
    managed: int,
    unmatched: int,
    catalogue_eans: int,
    usable_suppliers: Collection[str],
    policy: Policy,
) -> list[Issue]:
    """Run-level limits; any violation means nothing is sent."""
    violations = []
    if not usable_suppliers:
        violations.append(Issue("no_usable_supplier"))
    if managed and zeroed / managed > policy.guards.max_zeroed_products:
        violations.append(
            Issue(
                "too_many_zeros",
                {
                    "count": zeroed,
                    "total": managed,
                    "share": zeroed / managed,
                    "limit": policy.guards.max_zeroed_products,
                },
            )
        )
    if catalogue_eans and unmatched / catalogue_eans > policy.guards.max_unmatched_eans:
        violations.append(
            Issue(
                "too_many_unmatched",
                {
                    "count": unmatched,
                    "total": catalogue_eans,
                    "share": unmatched / catalogue_eans,
                    "limit": policy.guards.max_unmatched_eans,
                },
            )
        )
    return violations
