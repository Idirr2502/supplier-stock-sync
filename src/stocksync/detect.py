"""Recognising which supplier a delivered file belongs to."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Literal

from stocksync.config import SupplierConfig
from stocksync.issues import Issue
from stocksync.readers import read_rows
from stocksync.sources.base import Delivery

Method = Literal["source", "email", "filename", "header"]
EXTENSION_FORMATS = {".csv": "csv", ".xlsx": "xlsx", ".xls": "xls"}


@dataclass(frozen=True, slots=True)
class Detection:
    supplier_id: str | None
    method: Method | None = None
    reason: Issue | None = None
    """Why nothing was decided, for the report."""


def _matches(value: str, patterns: Iterable[str]) -> bool:
    return any(fnmatchcase(value.casefold(), pattern.casefold()) for pattern in patterns)


def _header_has(path: Path, config: SupplierConfig, names: list[str]) -> bool:
    if not config.header_rows:
        return False
    try:
        rows = read_rows(path, config)
        header = next(r for r in rows if r.source_row >= config.header_rows).cells
    except Exception:
        return False
    present = {cell.strip().casefold() for cell in header}
    return all(name.strip().casefold() in present for name in names)


def detect(delivery: Delivery, configs: Mapping[str, SupplierConfig]) -> Detection:
    """Decide the supplier of one delivered file."""
    file_format = EXTENSION_FORMATS.get(Path(delivery.original_name).suffix.lower())
    if file_format is None:
        return Detection(None, reason=Issue("not_catalogue"))

    if delivery.supplier_id is not None:
        return _checked(delivery.supplier_id, "source", file_format, configs)

    def by_email(config: SupplierConfig) -> bool:
        match = config.match
        return _matches(delivery.email_from or "", match.email_from) and (
            not match.email_subject or _matches(delivery.email_subject or "", match.email_subject)
        )

    def by_filename(config: SupplierConfig) -> bool:
        return _matches(delivery.original_name, config.match.filename_patterns)

    def by_header(config: SupplierConfig) -> bool:
        names = config.match.header_signature
        return bool(names) and _header_has(delivery.path, config, names)

    steps: list[tuple[Method, Callable[[SupplierConfig], bool]]] = [
        ("filename", by_filename),
        ("header", by_header),
    ]
    if delivery.email_from:
        steps.insert(0, ("email", by_email))

    candidates = [c for c in configs.values() if c.format == file_format]
    for method, test in steps:
        found = [c.id for c in candidates if test(c)]
        if len(found) == 1:
            return Detection(found[0], method)
        if len(found) > 1:
            suppliers = ", ".join(found)
            return Detection(
                None, reason=Issue("ambiguous", {"method": method, "suppliers": suppliers})
            )
    return Detection(None, reason=Issue("unrecognised"))


def _checked(
    supplier_id: str, method: Method, file_format: str, configs: Mapping[str, SupplierConfig]
) -> Detection:
    config = configs.get(supplier_id)
    if config is None:
        return Detection(None, reason=Issue("unknown_supplier", {"supplier": supplier_id}))
    if config.format != file_format:
        params = {"supplier": supplier_id, "expected": config.format, "got": file_format}
        return Detection(None, reason=Issue("wrong_format", params))
    return Detection(supplier_id, method)
