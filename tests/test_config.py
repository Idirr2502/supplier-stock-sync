"""Supplier configuration validation and the "new supplier = new YAML" promise."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from stocksync.config import SupplierConfig, load_supplier_config, load_supplier_configs
from stocksync.pipeline import aggregate, extract

ROOT = Path(__file__).resolve().parents[1]


def test_all_bundled_supplier_configs_are_valid() -> None:
    configs = load_supplier_configs(ROOT / "suppliers")
    assert list(configs) == [f"supplier_{c}" for c in "abcdefghij"]


def test_unknown_keys_are_rejected() -> None:
    with pytest.raises(ValidationError, match="split_multi_eans"):
        SupplierConfig.model_validate(
            {
                "id": "x",
                "format": "csv",
                "columns": {"ean": 0, "stock": 1},
                "rules": {"split_multi_eans": True},
            }
        )


def test_named_columns_require_a_header() -> None:
    with pytest.raises(ValidationError, match="header_rows"):
        SupplierConfig.model_validate(
            {"id": "x", "format": "csv", "header_rows": 0, "columns": {"ean": "EAN", "stock": 1}}
        )


def test_id_must_match_file_name(tmp_path: Path) -> None:
    path = tmp_path / "supplier_x.yaml"
    path.write_text("id: supplier_y\nformat: csv\ncolumns: {ean: 0, stock: 1}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must match the file name"):
        load_supplier_config(path)


def test_new_supplier_needs_only_a_yaml_file(tmp_path: Path) -> None:
    """Adding a supplier: drop a YAML next to its catalogue, no code changes."""
    (tmp_path / "supplier_k.yaml").write_text(
        """
id: supplier_k
format: csv
delimiter: "|"
encoding: cp1250
columns: {ean: Kod EAN, stock: Ilość}
rules:
  stock_parse:
    text_values: {"na zapytanie": 0}
""",
        encoding="utf-8",
    )
    catalogue = tmp_path / "k.csv"
    catalogue.write_bytes(
        "Nazwa|Ilość|Kod EAN\nZawias|4|2001234567890\nHak|na zapytanie|2009876543210\n".encode(
            "cp1250"
        )
    )
    config = load_supplier_configs(tmp_path)["supplier_k"]
    result = extract(config, catalogue)
    assert [(r.ean, r.quantity) for r in result.records] == [
        ("2001234567890", 4),
        ("2009876543210", 0),
    ]
    assert aggregate([result]).stock["2001234567890"].total == 4
