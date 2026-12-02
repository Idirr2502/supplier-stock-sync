"""The catalogue archive."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from stocksync.catalogues import CatalogueStore
from stocksync.sources.base import Delivery

T0 = dt.datetime(2026, 9, 30, 1, 0, tzinfo=dt.UTC)


def drop(store: CatalogueStore, name: str, content: str, origin: str = "test") -> Delivery:
    path = store.staging / name
    path.write_text(content, encoding="utf-8")
    return Delivery(path, name, origin)


def test_accept_archives_and_latest_is_newest(tmp_path: Path) -> None:
    store = CatalogueStore(tmp_path)
    store.accept(drop(store, "a.csv", "v1"), "alpha", T0)
    newest, is_new = store.accept(drop(store, "a.csv", "v2"), "alpha", T0 + dt.timedelta(hours=1))
    assert is_new
    latest = store.latest("alpha")
    assert latest == newest
    assert latest.path.read_text(encoding="utf-8") == "v2"
    assert [s.path.read_text(encoding="utf-8") for s in store.history("alpha")] == ["v1", "v2"]


def test_identical_file_only_confirms_the_newest(tmp_path: Path) -> None:
    store = CatalogueStore(tmp_path)
    first, _ = store.accept(drop(store, "a.csv", "same"), "alpha", T0)
    later = T0 + dt.timedelta(days=2)
    again, is_new = store.accept(drop(store, "a.csv", "same"), "alpha", later)
    assert not is_new
    assert len(store.history("alpha")) == 1
    assert again.path == first.path
    assert (again.received_at, again.confirmed_at) == (T0, later)
    assert again.age(later) == dt.timedelta(0)


def test_confirm_unchanged_refreshes_age(tmp_path: Path) -> None:
    store = CatalogueStore(tmp_path)
    store.accept(drop(store, "a.csv", "v1", origin="http:h"), "alpha", T0)
    later = T0 + dt.timedelta(days=4)
    confirmed = store.confirm_unchanged("alpha", "http:", later)
    assert confirmed is not None and confirmed.age(later) == dt.timedelta(0)
    assert store.confirm_unchanged("nobody", "http:", later) is None


def test_stale_link_cannot_override_a_fresher_email(tmp_path: Path) -> None:
    store = CatalogueStore(tmp_path)
    store.accept(drop(store, "a.csv", "old", origin="http:h"), "alpha", T0)
    fresher, _ = store.accept(
        drop(store, "mail.csv", "new", origin="imap:x"), "alpha", T0 + dt.timedelta(hours=1)
    )
    later = T0 + dt.timedelta(days=1)
    _, is_new = store.accept(drop(store, "a.csv", "old", origin="http:h"), "alpha", later)
    store.confirm_unchanged("alpha", "http:", later)
    assert not is_new
    latest = store.latest("alpha")
    assert latest is not None and latest.path == fresher.path
    assert latest.confirmed_at == T0 + dt.timedelta(hours=1)


def test_reject_keeps_file_and_reason(tmp_path: Path) -> None:
    store = CatalogueStore(tmp_path)
    target = store.reject(drop(store, "odd.csv", "x"), "no supplier matches", T0)
    assert target.parent == store.rejected
    assert "no supplier matches" in target.with_name(target.name + ".json").read_text("utf-8")


def test_prune_by_age_always_keeps_the_newest(tmp_path: Path) -> None:
    store = CatalogueStore(tmp_path)
    for n in range(5):
        store.accept(drop(store, "a.csv", f"v{n}"), "alpha", T0 + dt.timedelta(days=n))
    assert len(store.prune("alpha", older_than=T0 + dt.timedelta(days=3))) == 3
    assert [s.path.read_text(encoding="utf-8") for s in store.history("alpha")] == ["v3", "v4"]
    store.prune("alpha", older_than=T0 + dt.timedelta(days=30))
    assert [s.path.read_text(encoding="utf-8") for s in store.history("alpha")] == ["v4"]


@pytest.mark.parametrize("origin", ["http:h", "imap:x"])
def test_a_return_to_an_earlier_file_becomes_the_newest(tmp_path: Path, origin: str) -> None:
    store = CatalogueStore(tmp_path)
    store.accept(drop(store, "a.csv", "good", origin=origin), "alpha", T0)
    store.accept(drop(store, "a.csv", "broken", origin=origin), "alpha", T0 + dt.timedelta(days=1))
    later = T0 + dt.timedelta(days=2)
    back, is_new = store.accept(drop(store, "a.csv", "good", origin=origin), "alpha", later)
    assert is_new
    latest = store.latest("alpha")
    assert latest == back and latest.path.read_text(encoding="utf-8") == "good"


def test_not_modified_after_a_return_confirms_the_returned_file(tmp_path: Path) -> None:
    store = CatalogueStore(tmp_path)
    store.accept(drop(store, "a.csv", "good", origin="http:h"), "alpha", T0)
    store.accept(drop(store, "a.csv", "broken", origin="http:h"), "alpha", T0 + dt.timedelta(1))
    store.accept(drop(store, "a.csv", "good", origin="http:h"), "alpha", T0 + dt.timedelta(2))
    confirmed = store.confirm_unchanged("alpha", "http:", T0 + dt.timedelta(3))
    assert confirmed is not None and confirmed.path.read_text(encoding="utf-8") == "good"
    assert store.latest("alpha") == confirmed
