"""The catalogue archive: every accepted file, per supplier, with where and when it came from."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path

from stocksync.sources.base import Delivery

TIME_FORMAT = "%Y%m%dT%H%M%S"


@dataclass(frozen=True, slots=True)
class StoredCatalogue:
    supplier_id: str
    path: Path
    original_name: str
    origin: str
    sha256: str
    received_at: dt.datetime
    confirmed_at: dt.datetime

    def age(self, now: dt.datetime) -> dt.timedelta:
        return now - self.confirmed_at


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _unique(path: Path) -> Path:
    candidate, n = path, 1
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}_{n}{path.suffix}")
        n += 1
    return candidate


def _source_kind(origin: str) -> str:
    """`http:host` -> `http`."""
    return origin.split(":", 1)[0]


class CatalogueStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.inbox = root / "inbox"
        self.archive = root / "archive"
        self.rejected = root / "rejected"
        self.staging = root / "staging"
        for folder in (self.inbox, self.archive, self.rejected, self.staging):
            folder.mkdir(parents=True, exist_ok=True)

    def accept(
        self, delivery: Delivery, supplier_id: str, now: dt.datetime
    ) -> tuple[StoredCatalogue, bool]:
        """Archive a recognised file; returns the stored catalogue and whether it is new."""
        digest = _sha256(delivery.path)
        kind = _source_kind(delivery.origin)
        same_kind = [s for s in self.history(supplier_id) if _source_kind(s.origin) == kind]
        if same_kind and same_kind[-1].sha256 == digest:
            delivery.path.unlink()
            return self._write_meta(same_kind[-1], confirmed_at=now), False
        folder = self.archive / supplier_id
        folder.mkdir(parents=True, exist_ok=True)
        target = _unique(folder / f"{now.strftime(TIME_FORMAT)}_{delivery.original_name}")
        shutil.move(delivery.path, target)
        stored = StoredCatalogue(
            supplier_id, target, delivery.original_name, delivery.origin, digest, now, now
        )
        return self._write_meta(stored), True

    def confirm_unchanged(
        self, supplier_id: str, origin_prefix: str, now: dt.datetime
    ) -> StoredCatalogue | None:
        """A source says its file is still current (e.g. HTTP 304)."""
        from_source = [s for s in self.history(supplier_id) if s.origin.startswith(origin_prefix)]
        if not from_source:
            return None
        return self._write_meta(from_source[-1], confirmed_at=now)

    def reject(self, delivery: Delivery, reason: str, now: dt.datetime) -> Path:
        target = _unique(self.rejected / f"{now.strftime(TIME_FORMAT)}_{delivery.original_name}")
        shutil.move(delivery.path, target)
        meta = {
            "original_name": delivery.original_name,
            "origin": delivery.origin,
            "email_subject": delivery.email_subject,
            "reason": reason,
            "rejected_at": now.isoformat(),
        }
        target.with_name(target.name + ".json").write_text(json.dumps(meta, indent=2), "utf-8")
        return target

    def history(self, supplier_id: str) -> list[StoredCatalogue]:
        """Every archived catalogue of a supplier, oldest first."""
        folder = self.archive / supplier_id
        if not folder.exists():
            return []
        stored = [self._read_meta(meta) for meta in folder.glob("*.json")]
        return sorted(stored, key=lambda s: (s.received_at, s.path.name))

    def latest(self, supplier_id: str) -> StoredCatalogue | None:
        history = self.history(supplier_id)
        return history[-1] if history else None

    def prune(self, supplier_id: str, older_than: dt.datetime) -> list[Path]:
        """Delete catalogues received before `older_than`, except the newest one."""
        removed = []
        for old in self.history(supplier_id)[:-1]:
            if old.received_at < older_than:
                old.path.unlink(missing_ok=True)
                old.path.with_name(old.path.name + ".json").unlink(missing_ok=True)
                removed.append(old.path)
        return removed

    def _write_meta(
        self, stored: StoredCatalogue, *, confirmed_at: dt.datetime | None = None
    ) -> StoredCatalogue:
        if confirmed_at is not None:
            stored = StoredCatalogue(**{**asdict(stored), "confirmed_at": confirmed_at})
        meta = {**asdict(stored), "path": stored.path.name}
        meta["received_at"] = stored.received_at.isoformat()
        meta["confirmed_at"] = stored.confirmed_at.isoformat()
        stored.path.with_name(stored.path.name + ".json").write_text(
            json.dumps(meta, indent=2), encoding="utf-8"
        )
        return stored

    def _read_meta(self, meta_path: Path) -> StoredCatalogue:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        return StoredCatalogue(
            supplier_id=meta["supplier_id"],
            path=meta_path.with_name(meta["path"]),
            original_name=meta["original_name"],
            origin=meta["origin"],
            sha256=meta["sha256"],
            received_at=dt.datetime.fromisoformat(meta["received_at"]),
            confirmed_at=dt.datetime.fromisoformat(meta["confirmed_at"]),
        )
