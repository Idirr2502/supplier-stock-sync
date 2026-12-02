"""A whole run against the mock BaseLinker API, in-process."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from mock_api.app import create_app
from mock_api.store import Product, Store
from stocksync.baselinker import BaseLinkerClient
from stocksync.baselinker.client import RetryPolicy
from stocksync.catalogues import CatalogueStore
from stocksync.config import SupplierConfig
from stocksync.policy import Policy
from stocksync.ratelimit import SlidingWindowLimiter
from stocksync.run import RunResult, RunStatus, execute_run
from stocksync.run_files import text_summary, write_run_files
from stocksync.settings import BaseLinkerSettings
from stocksync.sources.base import Delivery
from stocksync.state import LastAppliedStore

TOKEN = "run-test-token"  # pragma: allowlist secret
NOW = dt.datetime(2026, 9, 30, 1, 0, tzinfo=dt.UTC)
SETTINGS = BaseLinkerSettings("http://testserver/connector.php", TOKEN, 7, "bl_1")
EANS = [f"20000000001{n:02d}" for n in range(10)]


def config(sid: str) -> SupplierConfig:
    return SupplierConfig.model_validate(
        {"id": sid, "format": "csv", "columns": {"ean": 0, "stock": 1}}
    )


CONFIGS = {"a": config("a"), "b": config("b")}
LOOSE = {"guards": {"max_zeroed_products": 0.5}}


class Setup:
    def __init__(self, tmp_path: Path) -> None:
        self.shop = Store(inventory_id=7, warehouse_id="bl_1")
        for n, ean in enumerate(EANS, start=1):
            self.shop.products[n] = Product(n, ean, f"SKU-{n}", f"Item {n}", {"bl_1": 1})
        self.store = CatalogueStore(tmp_path)
        self.http = TestClient(create_app(self.shop, TOKEN, SlidingWindowLimiter(10_000)))

    def catalogue(self, sid: str, rows: dict[int, int]) -> None:
        path = self.store.staging / f"{sid}.csv"
        path.write_text(
            "ean,stock\n" + "".join(f"{EANS[i]},{q}\n" for i, q in rows.items()), "utf-8"
        )
        self.store.accept(Delivery(path, path.name, "test"), sid, NOW)

    def run(
        self,
        *,
        apply: bool,
        http: httpx.Client | None = None,
        at: dt.datetime = NOW,
        **policy: object,
    ) -> RunResult:
        client = BaseLinkerClient(
            TOKEN, SETTINGS.url, http=http or self.http,
            limiter=SlidingWindowLimiter(10_000),
            retry=RetryPolicy(max_wait_seconds=4), sleep=lambda _: None, now=lambda: NOW,
        )  # fmt: skip
        return execute_run(
            configs=CONFIGS, store=self.store, client=client, settings=SETTINGS,
            policy=Policy.model_validate({**LOOSE, **policy}), sources=None, apply=apply,
            now=lambda: at,
        )  # fmt: skip

    def shop_stock(self) -> dict[int, int]:
        return {pid: p.stock["bl_1"] for pid, p in self.shop.products.items()}

    @property
    def applied(self) -> LastAppliedStore:
        return LastAppliedStore(self.store.root / "state" / "last_applied.json")


@pytest.fixture
def setup(tmp_path: Path) -> Setup:
    s = Setup(tmp_path)
    s.catalogue("a", {0: 5, 1: 0, 2: 7, 3: 1, 4: 1})
    s.catalogue("b", {0: 3, 5: 2, 6: 1, 7: 1, 8: 1})
    return s


def test_dry_run_plans_but_sends_and_records_nothing(setup: Setup) -> None:
    result = setup.run(apply=False)
    assert result.status is RunStatus.COMPLETED
    assert {c.product_id: c.new for c in result.plan.changes} == {  # type: ignore[union-attr]
        "1": 8, "2": 0, "3": 7, "6": 2,
    }  # fmt: skip
    assert setup.shop.stock_updates == 0
    assert not setup.applied.path.exists()


def test_apply_sends_only_changes_and_a_rerun_changes_nothing(setup: Setup) -> None:
    first = setup.run(apply=True)
    assert first.status is RunStatus.COMPLETED
    assert first.update is not None and first.update.counter == 4
    stock = setup.shop_stock()
    assert (stock[1], stock[2], stock[3], stock[6], stock[10]) == (8, 0, 7, 2, 1)
    assert set(setup.applied.load()) == {"a", "b"}

    second = setup.run(apply=True)
    assert second.plan is not None and second.plan.changes == []
    assert second.update is None
    assert setup.shop.stock_updates == 1


def test_guard_violation_sends_nothing(setup: Setup) -> None:
    result = setup.run(apply=True, guards={"max_zeroed_products": 0.0})
    assert result.status is RunStatus.ABORTED
    assert str(result.abort_reasons[0]).startswith("guard: would set 1 of")
    assert setup.shop.stock_updates == 0
    assert not setup.applied.path.exists()


def test_all_catalogues_stale_sends_nothing(setup: Setup) -> None:
    result = setup.run(apply=True, at=NOW + dt.timedelta(days=4))
    assert result.status is RunStatus.ABORTED
    assert [r.code for r in result.abort_reasons] == ["no_usable_supplier"]
    assert setup.shop.stock_updates == 0


def test_one_held_supplier_is_partial_and_the_rest_is_sent(setup: Setup, tmp_path: Path) -> None:
    (setup.store.latest("a").path).write_text("garbage\n", encoding="utf-8")  # type: ignore[union-attr]
    result = setup.run(apply=True)
    assert result.status is RunStatus.PARTIAL
    assert any(str(r).startswith("a: ") for r in result.attention)
    stock = setup.shop_stock()
    assert (stock[1], stock[6], stock[3]) == (3, 2, 1)


def test_api_outage_during_update_aborts_and_reports(setup: Setup) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if b"updateInventoryProductsStock" in request.content:
            raise httpx.ConnectError("maintenance")
        forwarded = setup.http.post(
            "/connector.php", content=request.content, headers=dict(request.headers)
        )
        return httpx.Response(200, content=forwarded.content)

    result = setup.run(apply=True, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert result.status is RunStatus.ABORTED
    assert result.api_unavailable_since == NOW
    assert [r.code for r in result.abort_reasons] == ["update_stopped"]
    assert result.abort_reasons[0].params["sent"] == 0
    assert sorted(result.unsent_products) == ["1", "2", "3", "6"]
    assert not setup.applied.path.exists()


def test_run_folders_never_collide(setup: Setup, tmp_path: Path) -> None:
    result = setup.run(apply=False)
    first = write_run_files(result, tmp_path / "reports")
    second = write_run_files(result, tmp_path / "reports")
    assert first != second
    assert second.name == first.name + "_1"


def test_run_files_and_summary(setup: Setup, tmp_path: Path) -> None:
    result = setup.run(apply=False)
    folder = write_run_files(result, tmp_path / "reports")
    assert folder.name.endswith("_dry-run")
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "completed"
    assert summary["sections"]["shared_eans"][0]["ean"] == EANS[0]
    assert (folder / "changes.csv").read_text("utf-8").count("\n") == 1 + len(result.plan.changes)  # type: ignore[union-attr]
    text = text_summary(result)
    assert text.startswith("COMPLETED  [DRY RUN (nothing sent)]")
    assert "to check: 1 shared EAN(s), 0 repeated in a file" in text
