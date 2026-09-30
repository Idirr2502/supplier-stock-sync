"""Shared test setup."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import structlog


@pytest.fixture(autouse=True)
def _reset_logging() -> Iterator[None]:
    """Logging is configured globally (by the CLI or a test); never leak it between tests."""
    yield
    structlog.reset_defaults()
