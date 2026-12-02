"""Collecting catalogues: ask every source, recognise each file, archive or reject it."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from stocksync.catalogues import CatalogueStore, StoredCatalogue
from stocksync.config import SupplierConfig
from stocksync.detect import detect
from stocksync.issues import Issue
from stocksync.sources.base import Source
from stocksync.sources.folder import FolderInbox
from stocksync.sources.ftp import FtpSource
from stocksync.sources.http import HttpSource, ValidatorCache
from stocksync.sources.imap import ImapMailbox, ImapSettings


@dataclass(frozen=True, slots=True)
class Rejected:
    original_name: str
    origin: str
    reason: Issue
    stored_at: Path


@dataclass(slots=True)
class IngestReport:
    accepted: list[StoredCatalogue] = field(default_factory=list)
    confirmed: list[str] = field(default_factory=list)
    """Suppliers whose current file was confirmed unchanged (HTTP 304 or identical copy)."""
    rejected: list[Rejected] = field(default_factory=list)
    source_errors: dict[str, str] = field(default_factory=dict)
    """Source name -> what went wrong (the other sources still ran)."""
    notes: list[str] = field(default_factory=list)


def build_sources(
    configs: Mapping[str, SupplierConfig],
    store: CatalogueStore,
    *,
    imap: ImapSettings | None = None,
    inbox_settle_seconds: float = 10.0,
) -> list[Source]:
    """Sources implied by the supplier configs, plus the shared inbox and mailbox."""
    cache = ValidatorCache(store.root / "state" / "http_validators.json")
    sources: list[Source] = []
    for config in configs.values():
        url = config.source.url
        if config.source.type == "http" and url:
            sources.append(HttpSource(config.id, url, config.format, cache))
        elif config.source.type == "ftp" and url:
            sources.append(FtpSource(config.id, url))
    if imap is not None:
        sources.append(ImapMailbox(imap))
    sources.append(FolderInbox(store.inbox, settle_seconds=inbox_settle_seconds))
    return sources


def collect(
    sources: Iterable[Source],
    configs: Mapping[str, SupplierConfig],
    store: CatalogueStore,
    *,
    now: Callable[[], dt.datetime] = lambda: dt.datetime.now().astimezone(),
) -> IngestReport:
    """Run every source once; a failing source is recorded and does not stop the rest."""
    report = IngestReport()
    for source in sources:
        try:
            outcome = source.fetch(store.staging)
        except Exception as exc:
            report.source_errors[source.name] = type(exc).__name__
            continue
        if outcome.error:
            report.source_errors[outcome.source] = outcome.error
        report.notes.extend(f"{outcome.source}: {note}" for note in outcome.notes)
        origin_prefix = outcome.source.split(":", 1)[0] + ":"
        if outcome.unchanged_supplier and store.confirm_unchanged(
            outcome.unchanged_supplier, origin_prefix, now()
        ):
            report.confirmed.append(outcome.unchanged_supplier)
        for delivery in outcome.deliveries:
            detection = detect(delivery, configs)
            if detection.supplier_id is None:
                reason = detection.reason or Issue("unrecognised")
                stored_at = store.reject(delivery, str(reason), now())
                report.rejected.append(
                    Rejected(delivery.original_name, delivery.origin, reason, stored_at)
                )
            else:
                stored, is_new = store.accept(delivery, detection.supplier_id, now())
                if is_new:
                    report.accepted.append(stored)
                else:
                    report.confirmed.append(stored.supplier_id)
    return report
