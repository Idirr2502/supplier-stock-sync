"""Settings come from the environment and never expose the token."""

from __future__ import annotations

import pytest

from stocksync.baselinker.client import DEFAULT_URL
from stocksync.settings import BaseLinkerSettings, SettingsError

ENV = {
    "BASELINKER_API_TOKEN": "secret-value",
    "BASELINKER_INVENTORY_ID": "7",
    "BASELINKER_WAREHOUSE_ID": "bl_1",
}


def test_reads_environment_with_default_url() -> None:
    settings = BaseLinkerSettings.from_env(ENV)
    assert (settings.url, settings.inventory_id, settings.warehouse_id) == (DEFAULT_URL, 7, "bl_1")


def test_missing_variables_are_listed() -> None:
    with pytest.raises(SettingsError, match="BASELINKER_API_TOKEN, BASELINKER_WAREHOUSE_ID"):
        BaseLinkerSettings.from_env({"BASELINKER_INVENTORY_ID": "7"})


def test_inventory_id_must_be_numeric() -> None:
    with pytest.raises(SettingsError, match="integer"):
        BaseLinkerSettings.from_env({**ENV, "BASELINKER_INVENTORY_ID": "abc"})


def test_token_is_hidden_in_repr() -> None:
    assert "secret-value" not in repr(BaseLinkerSettings.from_env(ENV))
