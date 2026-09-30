"""One synchronisation run: collect -> snapshot -> plan -> guards -> (send) -> record."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from stocksync.baselinker import (
    BaseLinkerClient,
    BaseLinkerError,
    StockUpdateError,
    StockUpdateResult,
    TransportError,
    fetch_snapshot,
)
from stocksync.baselinker.methods import MAX_PRODUCTS_PER_STOCK_UPDATE
from stocksync.catalogues import CatalogueStore
from stocksync.config import SupplierConfig
from stocksync.ingest import IngestReport, collect
from stocksync.issues import Issue
from stocksync.logs import get_logger
from stocksync.planning import UpdatePlan, applied_after, build_plan
from stocksync.policy import Policy
from stocksync.settings import BaseLinkerSettings
from stocksync.sources.base import Source
from stocksync.state import LastAppliedStore

Clock = Callable[[], dt.datetime]


def local_now() -> dt.datetime:
    return dt.datetime.now().astimezone()


class RunStatus(StrEnum):
    COMPLETED = "completed"
    """Everything usable was synchronised; nothing needs attention."""
    PARTIAL = "partial"
    """Synchronised, but something needs attention (held supplier, warning, source error)."""
    ABORTED = "aborted"
    """Stopped: a run-level guard, or BaseLinker errors / unavailability."""


@dataclass(slots=True)
class RunResult:
    started_at: dt.datetime
    dry_run: bool
    finished_at: dt.datetime | None = None
    status: RunStatus = RunStatus.COMPLETED
    ingest: IngestReport | None = None
    plan: UpdatePlan | None = None
    update: StockUpdateResult | None = None
    abort_reasons: list[Issue] = field(default_factory=list)
    unsent_products: list[str] = field(default_factory=list)
    api_unavailable_since: dt.datetime | None = None

    @property
    def duration(self) -> dt.timedelta:
        return (self.finished_at or self.started_at) - self.started_at

    @property
    def attention(self) -> list[Issue]:
        """Why the status is not COMPLETED (empty when it is)."""
        reasons = list(self.abort_reasons)
        if self.plan:
            reasons += [issue for o in self.plan.suppliers.values() for issue in o.held]
        if self.update and self.update.warnings:
            reasons.append(Issue("rejected_products", {"count": len(self.update.warnings)}))
        if self.ingest:
            reasons += [
                Issue("source_error", {"source": src, "error": err})
                for src, err in self.ingest.source_errors.items()
            ]
            reasons += [
                Issue(
                    "file_rejected",
                    {"file": r.original_name, "origin": r.origin, "reason": r.reason},
                )
                for r in self.ingest.rejected
            ]
        return reasons


def execute_run(
    *,
    configs: Mapping[str, SupplierConfig],
    store: CatalogueStore,
    client: BaseLinkerClient,
    settings: BaseLinkerSettings,
    policy: Policy,
    sources: Iterable[Source] | None,
    apply: bool,
    now: Clock = local_now,
) -> RunResult:
    """Run once. `sources=None` skips collecting and uses the archive as it is."""
    log = get_logger(dry_run=not apply)
    result = RunResult(started_at=now(), dry_run=not apply)
    log.info("run.start")
    if sources is not None:
        result.ingest = collect(sources, configs, store, now=now)
        log.info(
            "run.collected",
            accepted=len(result.ingest.accepted),
            unchanged=len(result.ingest.confirmed),
            rejected=len(result.ingest.rejected),
            source_errors=result.ingest.source_errors,
        )
    applied_store = LastAppliedStore(store.root / "state" / "last_applied.json")
    try:
        _plan_and_apply(result, configs, store, client, settings, policy, applied_store, now)
    except (BaseLinkerError, TransportError) as exc:
        _abort(result, Issue("api_error", {"error": str(exc)}), exc)
    result.finished_at = now()
    if result.status is not RunStatus.ABORTED and result.attention:
        result.status = RunStatus.PARTIAL
    log.info(
        "run.finish",
        status=result.status.value,
        seconds=round(result.duration.total_seconds(), 1),
        attention=[str(issue) for issue in result.attention],
    )
    return result


def _plan_and_apply(
    result: RunResult,
    configs: Mapping[str, SupplierConfig],
    store: CatalogueStore,
    client: BaseLinkerClient,
    settings: BaseLinkerSettings,
    policy: Policy,
    applied_store: LastAppliedStore,
    now: Clock,
) -> None:
    log = get_logger()
    snapshot = fetch_snapshot(client, settings.inventory_id, settings.warehouse_id)
    applied = applied_store.load()
    catalogues = {sid: store.latest(sid) for sid in configs}
    plan = result.plan = build_plan(configs, catalogues, applied, snapshot, policy, now())
    for sid, outcome in plan.suppliers.items():
        if outcome.held:
            log.warning("supplier.held", supplier=sid, reasons=[str(i) for i in outcome.held])
    log.info("run.planned", changes=len(plan.changes), unchanged=plan.unchanged)

    if plan.violations:
        for violation in plan.violations:
            log.error("guard.violation", reason=str(violation))
        result.status = RunStatus.ABORTED
        result.abort_reasons = list(plan.violations)
        return
    if result.dry_run:
        return
    if plan.changes:
        try:
            result.update = client.update_stock(
                settings.inventory_id, plan.stock_update(settings.warehouse_id)
            )
        except StockUpdateError as exc:
            result.update = exc.completed
            result.unsent_products = exc.pending
            sent = len(exc.completed.batches)
            total = sent + -(-len(exc.pending) // MAX_PRODUCTS_PER_STOCK_UPDATE)
            issue = Issue("update_stopped", {"sent": sent, "total": total, "error": str(exc.cause)})
            _abort(result, issue, exc.cause)
            return
        log.info("run.sent", counter=result.update.counter, warnings=len(result.update.warnings))
    applied_store.save(applied_after(plan, applied, now()))


def _abort(result: RunResult, reason: Issue, cause: Exception) -> None:
    result.status = RunStatus.ABORTED
    result.abort_reasons.append(reason)
    if isinstance(cause, TransportError):
        result.api_unavailable_since = cause.unavailable_since
    get_logger().error("run.aborted", reason=str(reason))
