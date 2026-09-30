"""What each supplier contributed at the last successful update ("last applied")."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True, slots=True)
class AppliedCatalogue:
    supplier_id: str
    sha256: str
    applied_at: dt.datetime
    stock: dict[str, int] = field(default_factory=dict)
    """EAN -> quantity this supplier contributed."""


class LastAppliedStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, AppliedCatalogue]:
        if not self.path.exists():
            return {}
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        return {
            supplier_id: AppliedCatalogue(
                supplier_id,
                entry["sha256"],
                dt.datetime.fromisoformat(entry["applied_at"]),
                {ean: int(qty) for ean, qty in entry["stock"].items()},
            )
            for supplier_id, entry in raw.items()
        }

    def save(self, applied: dict[str, AppliedCatalogue]) -> None:
        raw = {
            s.supplier_id: {
                "sha256": s.sha256,
                "applied_at": s.applied_at.isoformat(),
                "stock": s.stock,
            }
            for s in applied.values()
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.path.with_suffix(".tmp")
        partial.write_text(json.dumps(raw, indent=1, sort_keys=True), encoding="utf-8")
        partial.replace(self.path)
