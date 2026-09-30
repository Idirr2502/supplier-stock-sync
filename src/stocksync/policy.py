"""Run policy from `config/policy.yaml`: thresholds and timing, validated with Pydantic."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from stocksync.baselinker.client import RetryPolicy

DEFAULT_POLICY_PATH = Path("config/policy.yaml")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ApiPolicy(_Model):
    outage_max_wait_minutes: float = Field(default=120, gt=0)
    """Wait this long for the API to come back before aborting the run."""

    def retry_policy(self) -> RetryPolicy:
        return RetryPolicy(max_wait_seconds=self.outage_max_wait_minutes * 60)


class IngestPolicy(_Model):
    inbox_settle_seconds: float = Field(default=10, ge=0)
    """A dropped file is read only after it has not changed for this long."""


class FreshnessPolicy(_Model):
    max_age_days: float = Field(default=3, gt=0)
    """Older catalogue (since last confirmed by its source): its products stay unchanged."""


class GuardPolicy(_Model):
    """Safety limits. Supplier-level ones hold that supplier; run-level ones abort the run."""

    max_catalogue_shrink: float = Field(default=0.30, ge=0, le=1)
    """Supplier held if its catalogue lists this much fewer EANs than last applied (0.30 = 30%)."""
    max_skipped_rows: float = Field(default=0.20, ge=0, le=1)
    """Supplier held if this share of its rows had to be rejected."""
    max_zeroed_products: float = Field(default=0.10, ge=0, le=1)
    """Run aborted if it would set this share of the synced products from >0 to 0."""
    max_unmatched_eans: float = Field(default=0.25, ge=0, le=1)
    """Run aborted if this share of catalogue EANs has no product in BaseLinker."""


class ServicePolicy(_Model):
    run_at: list[str] = Field(default_factory=lambda: ["01:00"])
    """Daily times (HH:MM, local time) of the full run: fetch every source, then sync."""
    poll_minutes: float = Field(default=5, gt=0)
    """How often the mailbox and the inbox are checked; a new catalogue triggers a run."""

    @field_validator("run_at")
    @classmethod
    def _times(cls, values: list[str]) -> list[str]:
        for value in values:
            dt.time.fromisoformat(value)
        return values


class RetentionPolicy(_Model):
    """How long run artefacts are kept. Cleaning happens at the end of every run."""

    reports_days: float = Field(default=7, gt=0)
    """Run folders in reports/ (changes.csv, summary.json)."""
    rejected_days: float = Field(default=7, gt=0)
    """Unrecognised files in rejected/."""
    archive_days: float = Field(default=7, gt=0)
    """Past catalogues; the newest one of each supplier is always kept."""
    logs_days: int = Field(default=7, ge=1)
    """Daily log files in logs/."""


class ReportSections(_Model):
    """Matters the report lists for a person to check; switch off what a client does not want."""

    held_suppliers: bool = True
    disappeared: bool = True
    repeated_in_file: bool = True
    shared_eans: bool = True
    merged_products: bool = True
    unmatched: bool = False
    """Catalogue EANs the shop does not sell: usually expected, so off by default."""
    skipped_rows: bool = False
    """Rejected catalogue rows (mostly empty cells): off by default."""


class ReportPolicy(_Model):
    email_on: Literal["always", "attention"] = "always"
    """`attention`: only when there is something to resolve."""
    email_dry_runs: bool = False
    """Also e-mail reports of dry runs (useful while setting up a client)."""
    sections: ReportSections = Field(default_factory=ReportSections)


class Policy(_Model):
    api: ApiPolicy = Field(default_factory=ApiPolicy)
    ingest: IngestPolicy = Field(default_factory=IngestPolicy)
    freshness: FreshnessPolicy = Field(default_factory=FreshnessPolicy)
    guards: GuardPolicy = Field(default_factory=GuardPolicy)
    service: ServicePolicy = Field(default_factory=ServicePolicy)
    retention: RetentionPolicy = Field(default_factory=RetentionPolicy)
    report: ReportPolicy = Field(default_factory=ReportPolicy)


def load_policy(path: Path = DEFAULT_POLICY_PATH) -> Policy:
    """Load the policy file; a missing file means all defaults."""
    if not path.exists():
        return Policy()
    return Policy.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
