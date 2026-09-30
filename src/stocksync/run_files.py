"""What a run leaves behind: `reports/<time>/changes.csv`, `summary.json`, and a text summary."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from stocksync.run import RunResult, RunStatus

STATUS_LABEL = {
    RunStatus.COMPLETED: "COMPLETED",
    RunStatus.PARTIAL: "COMPLETED WITH WARNINGS",
    RunStatus.ABORTED: "ABORTED",
}


def summary_data(result: RunResult) -> dict[str, Any]:
    """Everything worth reporting about a run, as plain JSON-able data."""
    data: dict[str, Any] = {
        "status": result.status.value,
        "dry_run": result.dry_run,
        "started_at": result.started_at.isoformat(),
        "finished_at": result.finished_at.isoformat() if result.finished_at else None,
        "duration_seconds": round(result.duration.total_seconds(), 1),
        "attention": [issue.as_dict() for issue in result.attention],
        "abort_reasons": [issue.as_dict() for issue in result.abort_reasons],
        "api_unavailable_since": (
            result.api_unavailable_since.isoformat() if result.api_unavailable_since else None
        ),
    }
    if result.ingest:
        data["intake"] = {
            "accepted": [
                {"supplier": s.supplier_id, "file": s.original_name, "origin": s.origin}
                for s in result.ingest.accepted
            ],
            "unchanged": result.ingest.confirmed,
            "rejected": [
                {"file": r.original_name, "origin": r.origin, "reason": r.reason.as_dict()}
                for r in result.ingest.rejected
            ],
            "source_errors": result.ingest.source_errors,
            "notes": result.ingest.notes,
        }
    if plan := result.plan:
        kinds: dict[str, int] = {}
        for change in plan.changes:
            kinds[change.kind] = kinds.get(change.kind, 0) + 1
        data["suppliers"] = {
            sid: {
                "used": not o.is_held,
                "held_because": [issue.as_dict() for issue in o.held],
                "catalogue": o.catalogue.original_name if o.catalogue else None,
                "catalogue_confirmed_at": (
                    o.catalogue.confirmed_at.isoformat() if o.catalogue else None
                ),
                "records": len(o.extract.records) if o.extract else 0,
                "skipped_rows": [
                    {"row": s.source_row, "reason": s.reason.value, "detail": s.detail}
                    for s in (o.extract.skipped if o.extract else [])
                ],
                "notes": [
                    {"row": n.source_row, "note": n.code.value, "value": n.detail}
                    for n in (o.extract.notes if o.extract else [])
                ],
                "disappeared": o.disappeared,
            }
            for sid, o in plan.suppliers.items()
        }
        agg, res = plan.aggregation, plan.resolution
        data["plan"] = {
            "changes": len(plan.changes),
            "by_kind": kinds,
            "unchanged": plan.unchanged,
            "held_products": len(plan.held_products),
            "violations": [issue.as_dict() for issue in plan.violations],
        }
        data["sections"] = {
            "shared_eans": [
                {"ean": e, "suppliers": agg.stock[e].contributions} for e in agg.shared_eans
            ],
            "repeated_in_file": [
                {"supplier": r.supplier_id, "ean": r.ean, "rows": r.rows, "used": r.used}
                for r in agg.repeated_in_supplier
            ],
            "merged_products": [
                {"product_id": m.product_id, "eans": m.eans, "used": m.used}
                for m in res.merged_products
            ],
            "unmatched": [{"ean": u.ean, "suppliers": u.contributions} for u in res.unmatched],
            "disappeared_zeroed": [
                {"product_id": c.product_id, "sku": c.sku, "eans": c.eans, "was": c.old}
                for c in plan.changes
                if c.disappeared
            ],
            "disappeared_covered": [{"ean": e, "supplier": s} for e, s in plan.disappeared_covered],
        }
    if result.update:
        data["sent"] = {
            "batches": len(result.update.batches),
            "counter": result.update.counter,
            "warnings": result.update.warnings,
            "unsent_products": len(result.unsent_products),
        }
    return data


def write_run_files(result: RunResult, reports_dir: Path) -> Path:
    """Write the run's files; returns the run folder."""
    stamp = result.started_at.strftime("%Y%m%dT%H%M%S")
    base = f"{stamp}{'_dry-run' if result.dry_run else ''}"
    folder, n = reports_dir / base, 1
    while folder.exists():
        folder, n = reports_dir / f"{base}_{n}", n + 1
    folder.mkdir(parents=True)
    (folder / "summary.json").write_text(
        json.dumps(summary_data(result), indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    with (folder / "changes.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["product_id", "sku", "name", "old", "new", "kind", "suppliers", "eans", "verify"]
        )
        for c in result.plan.changes if result.plan else []:
            writer.writerow([
                c.product_id, c.sku, c.name, c.old, c.new, c.kind,
                " ".join(c.suppliers), " ".join(c.eans),
                "disappeared from every catalogue" if c.disappeared else "",
            ])  # fmt: skip
    return folder


def text_summary(result: RunResult, *, max_rows: int = 8) -> str:
    mode = "DRY RUN (nothing sent)" if result.dry_run else "APPLIED"
    lines = [
        f"{STATUS_LABEL[result.status]}  [{mode}]  "
        f"{result.started_at:%Y-%m-%d %H:%M:%S} -> "
        f"{(result.finished_at or result.started_at):%H:%M:%S} "
        f"({result.duration.total_seconds():.0f} s)"
    ]
    lines += [f"  ! {reason}" for reason in result.attention]
    if plan := result.plan:
        used = len(plan.usable_suppliers)
        lines.append(f"suppliers used: {used}/{len(plan.suppliers)}")
        kinds: dict[str, int] = {}
        for change in plan.changes:
            kinds[change.kind] = kinds.get(change.kind, 0) + 1
        detail = ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())) or "none"
        lines.append(
            f"products: {len(plan.changes)} to change ({detail}), {plan.unchanged} unchanged, "
            f"{len(plan.held_products)} left as they are (held suppliers)"
        )
        agg, res = plan.aggregation, plan.resolution
        lines.append(
            f"to check: {len(agg.shared_eans)} shared EAN(s), "
            f"{len(agg.repeated_in_supplier)} repeated in a file, "
            f"{len(res.merged_products)} multi-EAN product(s), "
            f"{sum(c.disappeared for c in plan.changes)} zeroed after disappearing"
        )
        lines.append(f"skipped: {len(res.unmatched)} catalogue EAN(s) unknown to BaseLinker")
        if plan.changes:
            lines.append(f"{'SKU':<14} {'old':>6} -> {'new':<6} {'kind':<10} name")
            for c in plan.changes[:max_rows]:
                flag = "  <- verify: gone from every catalogue" if c.disappeared else ""
                lines.append(f"{c.sku:<14} {c.old:>6} -> {c.new:<6} {c.kind:<10} {c.name}{flag}")
            if len(plan.changes) > max_rows:
                lines.append(f"... and {len(plan.changes) - max_rows} more (see changes.csv)")
    if result.update:
        lines.append(
            f"sent: {result.update.counter} products in {len(result.update.batches)} batch(es)"
            + (f", {len(result.unsent_products)} NOT sent" if result.unsent_products else "")
        )
    return "\n".join(lines)
