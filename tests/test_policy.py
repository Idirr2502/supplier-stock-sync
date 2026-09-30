"""Run policy file."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from stocksync.policy import load_policy

ROOT = Path(__file__).resolve().parents[1]


def test_bundled_policy_waits_two_hours_for_the_api() -> None:
    retry = load_policy(ROOT / "config" / "policy.yaml").api.retry_policy()
    assert retry.max_wait_seconds == 2 * 3600


def test_missing_file_means_defaults(tmp_path: Path) -> None:
    assert load_policy(tmp_path / "none.yaml").api.outage_max_wait_minutes == 120


def test_typos_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "policy.yaml"
    path.write_text("api:\n  outage_max_wait_minuts: 30\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_policy(path)
