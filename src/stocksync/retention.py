"""Deleting old run artefacts, so the data directory does not grow forever."""

from __future__ import annotations

import datetime as dt
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from stocksync.catalogues import CatalogueStore
from stocksync.policy import RetentionPolicy


@dataclass(frozen=True, slots=True)
class Cleaned:
    reports: int
    rejected: int
    archived: int


def _older_than(path: Path, limit: dt.datetime) -> bool:
    modified = dt.datetime.fromtimestamp(path.stat().st_mtime, tz=limit.tzinfo)
    return modified < limit


def clean(
    store: CatalogueStore,
    supplier_ids: Iterable[str],
    policy: RetentionPolicy,
    now: dt.datetime,
) -> Cleaned:
    reports_dir = store.root / "reports"
    reports = 0
    if reports_dir.exists():
        limit = now - dt.timedelta(days=policy.reports_days)
        for folder in reports_dir.iterdir():
            if folder.is_dir() and _older_than(folder, limit):
                shutil.rmtree(folder)
                reports += 1

    rejected = 0
    limit = now - dt.timedelta(days=policy.rejected_days)
    for path in list(store.rejected.iterdir()):
        if path.is_file() and _older_than(path, limit):
            path.unlink()
            if path.suffix != ".json":
                rejected += 1

    limit = now - dt.timedelta(days=policy.archive_days)
    archived = sum(len(store.prune(sid, older_than=limit)) for sid in supplier_ids)
    return Cleaned(reports, rejected, archived)
