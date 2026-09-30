"""Supplier configuration: one YAML file per supplier, validated with Pydantic."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

ColumnRef = Annotated[int, Field(ge=0)] | Annotated[str, Field(min_length=1)]
"""A column given either by 0-based index or by header name (case-insensitive)."""


class _Model(BaseModel):
    """Base model: unknown keys are errors, so YAML typos fail loudly."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Columns(_Model):
    """Where the EAN and the stock quantity live in the supplier file."""

    ean: ColumnRef
    stock: ColumnRef


class StockParse(_Model):
    """How to turn a stock cell into a non-negative integer."""

    decimal_comma: bool = True
    """Accept "12,0" as 12 (common in `;`-separated exports)."""
    lower_bounds: bool = True
    """Read ">10", ">=10" and "10+" as 10."""
    text_values: dict[str, int] = Field(default_factory=dict)
    """Case-insensitive words with a fixed meaning, e.g. `{none: 0, "on request": 0}`."""
    fractions: Literal["floor", "skip"] = "floor"
    negative: Literal["zero", "skip"] = "zero"


class Rules(_Model):
    """Supplier-specific quirks."""

    split_multi_ean: bool = False
    """One cell lists several EANs; every EAN gets the row's stock."""
    multi_ean_separator: str = Field(default=",", min_length=1)
    stock_parse: StockParse = Field(default_factory=StockParse)


class SourceConfig(_Model):
    """Where the catalogue comes from. Fetching is implemented in the sources package."""

    type: Literal["folder", "http", "ftp", "imap"] = "folder"
    url: str | None = None
    """For http/ftp; `${ENV_VAR}` placeholders are expanded at fetch time."""


class MatchConfig(_Model):
    """How a file from the inbox or the shared mailbox is recognised as this supplier's."""

    email_from: list[str] = Field(default_factory=list)
    """Sender addresses, e.g. `["stock@supplier-a.example", "*@supplier-a.example"]`."""
    email_subject: list[str] = Field(default_factory=list)
    """Optional: if given, the subject must also match one of these."""
    filename_patterns: list[str] = Field(default_factory=list)
    """E.g. `["stock_a_*.csv"]`."""
    header_signature: list[str] = Field(default_factory=list)
    """Header names that must all be present (fallback when name and sender say nothing)."""


class SupplierConfig(_Model):
    """Everything the engine needs to read one supplier's catalogue."""

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    name: str | None = None
    format: Literal["csv", "xlsx", "xls"]
    header_rows: int = Field(default=1, ge=0)
    columns: Columns
    delimiter: Literal["auto", ";", ",", "\t", "|"] = "auto"
    encoding: str = "utf-8"
    sheet: int | str = 0
    rules: Rules = Field(default_factory=Rules)
    max_age_days: int | None = Field(default=None, ge=1)
    """Override of the global catalogue age limit; stale catalogues leave stock unchanged."""
    on_missing: Literal["zero", "keep"] = "zero"
    """What to do with an EAN that disappears from this supplier's next accepted catalogue."""
    source: SourceConfig = Field(default_factory=SourceConfig)
    match: MatchConfig = Field(default_factory=MatchConfig)

    @model_validator(mode="after")
    def _named_columns_need_header(self) -> Self:
        named = [c for c in (self.columns.ean, self.columns.stock) if isinstance(c, str)]
        if named and self.header_rows == 0:
            raise ValueError(f"columns given by name ({named}) require header_rows >= 1")
        return self


def load_supplier_config(path: Path) -> SupplierConfig:
    """Load and validate a single supplier YAML file."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    config = SupplierConfig.model_validate(data)
    if config.id != path.stem:
        raise ValueError(f"{path.name}: id {config.id!r} must match the file name")
    return config


def load_supplier_configs(directory: Path) -> dict[str, SupplierConfig]:
    """Load every `*.yaml` in `directory`, keyed by supplier id, in file-name order."""
    configs: dict[str, SupplierConfig] = {}
    for path in sorted(directory.glob("*.yaml")):
        config = load_supplier_config(path)
        configs[config.id] = config
    return configs
