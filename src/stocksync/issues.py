"""Things a run reports: a code plus parameters, rendered per audience."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

ENGLISH: dict[str, str] = {
    "no_catalogue": "{supplier}: no catalogue received yet",
    "stale": "{supplier}: catalogue is {age_days:.1f} days old (limit {limit_days:g}): "
    "no current stock data",
    "unreadable": "{supplier}: cannot read catalogue: {error}",
    "no_rows": "{supplier}: catalogue has no usable rows",
    "skipped_rows": "{supplier}: {share:.0%} of rows rejected (limit {limit:.0%})",
    "shrunk": "{supplier}: catalogue shrank from {before} to {now} EANs "
    "(-{share:.0%}, limit {limit:.0%})",
    "no_usable_supplier": "guard: no supplier catalogue can be used",
    "too_many_zeros": "guard: would set {count} of {total} products to zero "
    "({share:.0%}, limit {limit:.0%})",
    "too_many_unmatched": "guard: {count} of {total} catalogue EANs are unknown to BaseLinker "
    "({share:.0%}, limit {limit:.0%}): wrong inventory configured?",
    "api_error": "BaseLinker: {error}",
    "update_stopped": "stock update stopped after {sent} of {total} batch(es): {error}",
    "rejected_products": "{count} product(s) rejected by BaseLinker",
    "source_error": "{source}: {error}",
    "file_rejected": "file {file} ({origin}) not recognised: {reason}",
    "not_catalogue": "not a catalogue file",
    "ambiguous": "matches several suppliers by {method}: {suppliers}",
    "unrecognised": "no supplier matches sender, file name or header",
    "unknown_supplier": "unknown supplier {supplier}",
    "wrong_format": "{supplier} expects {expected}, got a {got} file",
}


@dataclass(frozen=True, slots=True)
class Issue:
    code: str
    params: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return ENGLISH[self.code].format(**self.params)

    def as_dict(self) -> dict[str, Any]:
        params = {k: v.as_dict() if isinstance(v, Issue) else v for k, v in self.params.items()}
        return {"code": self.code, "message": str(self), "params": params}
