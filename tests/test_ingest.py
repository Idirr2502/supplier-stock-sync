"""Collecting from several sources: recognise, archive, reject, keep going on errors."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from stocksync.catalogues import CatalogueStore
from stocksync.config import load_supplier_configs
from stocksync.ingest import build_sources, collect
from stocksync.sources.base import Delivery, FetchOutcome, Source
from stocksync.sources.folder import FolderInbox
from stocksync.sources.ftp import FtpSource
from stocksync.sources.http import HttpSource, ValidatorCache

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = load_supplier_configs(ROOT / "suppliers")
NOW = dt.datetime(2026, 9, 30, 1, 0, tzinfo=dt.UTC)


class StaticSource(Source):
    def __init__(self, name: str, outcome_factory: object) -> None:
        self.name = name
        self._factory = outcome_factory

    def fetch(self, staging: Path) -> FetchOutcome:
        return self._factory(staging)  # type: ignore[operator, no-any-return]


def file_in(staging: Path, name: str, content: str = "ean,stock\n") -> Path:
    path = staging / name
    path.write_text(content, encoding="utf-8")
    return path


def test_collect_accepts_rejects_and_survives_a_broken_source(tmp_path: Path) -> None:
    store = CatalogueStore(tmp_path)

    def mailbox(staging: Path) -> FetchOutcome:
        known = Delivery(
            file_in(staging, "m1.csv"), "stock.csv", "imap:x", email_from="a@supplier-d.example"
        )
        unknown = Delivery(
            file_in(staging, "m2.csv"), "prices.csv", "imap:y", email_from="x@unknown.example"
        )
        return FetchOutcome("imap:test", deliveries=[known, unknown])

    def broken(staging: Path) -> FetchOutcome:
        return FetchOutcome("http:supplier_a", error="files.example: ConnectError")

    report = collect(
        [StaticSource("imap:test", mailbox), StaticSource("http:supplier_a", broken)],
        CONFIGS,
        store,
        now=lambda: NOW,
    )
    assert [s.supplier_id for s in report.accepted] == ["supplier_d"]
    assert [r.original_name for r in report.rejected] == ["prices.csv"]
    assert report.source_errors == {"http:supplier_a": "files.example: ConnectError"}
    assert store.latest("supplier_d") is not None
    assert list(store.staging.iterdir()) == []


def test_an_unexpected_source_failure_is_reported_and_the_rest_still_run(
    tmp_path: Path,
) -> None:
    store = CatalogueStore(tmp_path)

    def crash(staging: Path) -> FetchOutcome:
        raise RuntimeError("https://files.example/x.csv?token=abc")

    def mailbox(staging: Path) -> FetchOutcome:
        known = Delivery(
            file_in(staging, "m1.csv"), "stock.csv", "imap:x", email_from="a@supplier-d.example"
        )
        return FetchOutcome("imap:test", deliveries=[known])

    report = collect(
        [StaticSource("http:supplier_a", crash), StaticSource("imap:test", mailbox)],
        CONFIGS,
        store,
        now=lambda: NOW,
    )
    assert report.source_errors == {"http:supplier_a": "RuntimeError"}
    assert [s.supplier_id for s in report.accepted] == ["supplier_d"]


def test_a_malformed_link_is_a_source_error(tmp_path: Path) -> None:
    store = CatalogueStore(tmp_path)
    cache = ValidatorCache(tmp_path / "validators.json")
    link = HttpSource("supplier_a", "http://files.example:port80/x.csv?token=abc", "csv", cache)
    report = collect([link], CONFIGS, store, now=lambda: NOW)
    assert list(report.source_errors) == ["http:supplier_a"]
    assert "token" not in report.source_errors["http:supplier_a"]


def test_build_sources_follows_the_supplier_configs(tmp_path: Path) -> None:
    sources = build_sources(CONFIGS, CatalogueStore(tmp_path))
    kinds = {type(s).__name__ for s in sources}
    assert kinds == {HttpSource.__name__, FtpSource.__name__, FolderInbox.__name__}
    assert [s.name for s in sources if isinstance(s, FtpSource)] == ["ftp:supplier_f"]
    assert len([s for s in sources if isinstance(s, HttpSource)]) == 9


def test_identical_redelivery_is_reported_as_unchanged(tmp_path: Path) -> None:
    store = CatalogueStore(tmp_path)

    def link(staging: Path) -> FetchOutcome:
        path = file_in(staging, "supplier_a.csv", "same content")
        return FetchOutcome("http:supplier_a", [Delivery(path, path.name, "http:h", "supplier_a")])

    source = StaticSource("http:supplier_a", link)
    first = collect([source], CONFIGS, store, now=lambda: NOW)
    second = collect([source], CONFIGS, store, now=lambda: NOW + dt.timedelta(days=1))
    assert ([s.supplier_id for s in first.accepted], first.confirmed) == (["supplier_a"], [])
    assert (second.accepted, second.confirmed) == ([], ["supplier_a"])
    latest = store.latest("supplier_a")
    assert latest is not None and latest.confirmed_at == NOW + dt.timedelta(days=1)
