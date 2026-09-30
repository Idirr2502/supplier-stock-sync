"""Recognising the supplier of a delivered file."""

from __future__ import annotations

from pathlib import Path

import pytest

from stocksync.config import SupplierConfig
from stocksync.detect import detect
from stocksync.sources.base import Delivery


def config(sid: str, fmt: str = "csv", **match: object) -> SupplierConfig:
    return SupplierConfig.model_validate(
        {"id": sid, "format": fmt, "columns": {"ean": "EAN", "stock": "Qty"}, "match": match}
    )


CONFIGS = {
    c.id: c
    for c in [
        config("alpha", email_from=["*@alpha.example"], filename_patterns=["alpha_*"]),
        config(
            "beta",
            email_from=["orders@shared.example"],
            email_subject=["*beta*"],
            header_signature=["Kod EAN", "Stan mag."],
        ),
        config("gamma", email_from=["orders@shared.example"], email_subject=["*gamma*"]),
        config("delta", "xlsx", filename_patterns=["alpha_*"]),
    ]
}


def delivery(tmp_path: Path, name: str, content: str = "EAN,Qty\n", **extra: str) -> Delivery:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return Delivery(path, name, "test", **extra)  # type: ignore[arg-type]


def test_source_bound_file_is_trusted(tmp_path: Path) -> None:
    found = detect(Delivery(tmp_path / "x.csv", "x.csv", "http:h", supplier_id="beta"), CONFIGS)
    assert (found.supplier_id, found.method) == ("beta", "source")


def test_source_bound_file_with_wrong_format_is_rejected(tmp_path: Path) -> None:
    found = detect(Delivery(tmp_path / "x.csv", "x.csv", "http:h", supplier_id="delta"), CONFIGS)
    assert found.supplier_id is None
    assert "expects xlsx" in str(found.reason)


def test_email_sender_decides(tmp_path: Path) -> None:
    found = detect(delivery(tmp_path, "stock.csv", email_from="Stock@Alpha.example"), CONFIGS)
    assert (found.supplier_id, found.method) == ("alpha", "email")


def test_shared_sender_is_told_apart_by_subject(tmp_path: Path) -> None:
    found = detect(
        delivery(
            tmp_path, "s.csv", email_from="orders@shared.example", email_subject="Gamma stock"
        ),
        CONFIGS,
    )
    assert found.supplier_id == "gamma"


def test_filename_pattern_only_considers_matching_format(tmp_path: Path) -> None:
    found = detect(delivery(tmp_path, "ALPHA_2026-09-30.csv"), CONFIGS)
    assert (found.supplier_id, found.method) == ("alpha", "filename")


def test_header_signature_is_the_fallback(tmp_path: Path) -> None:
    found = detect(delivery(tmp_path, "export.csv", "Nazwa;Kod EAN;Stan mag.\nx;1;2\n"), CONFIGS)
    assert (found.supplier_id, found.method) == ("beta", "header")


def test_ambiguity_is_never_guessed(tmp_path: Path) -> None:
    configs = {**CONFIGS, "alpha2": config("alpha2", filename_patterns=["alpha_*"])}
    found = detect(delivery(tmp_path, "alpha_1.csv"), configs)
    assert found.supplier_id is None
    assert str(found.reason) == "matches several suppliers by filename: alpha, alpha2"


@pytest.mark.parametrize("name", ["notes.txt", "photo.jpg", "archive.zip"])
def test_non_catalogue_files_are_rejected(tmp_path: Path, name: str) -> None:
    assert detect(delivery(tmp_path, name), CONFIGS).supplier_id is None


def test_unknown_file_is_rejected_with_reason(tmp_path: Path) -> None:
    found = detect(delivery(tmp_path, "price_list.csv", "a,b\n"), CONFIGS)
    assert found.supplier_id is None
    assert found.reason is not None and found.reason.code == "unrecognised"
