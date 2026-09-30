"""BaseLinker client, exercised against the mock API in-process."""

from __future__ import annotations

import datetime as dt

import httpx
import pytest
from fastapi.testclient import TestClient

from mock_api.app import create_app
from stocksync.baselinker import (
    BaseLinkerClient,
    BaseLinkerError,
    StockUpdateError,
    TransportError,
    fetch_snapshot,
)
from stocksync.baselinker.client import RetryPolicy
from stocksync.ratelimit import SlidingWindowLimiter
from tests.test_mock_api import TOKEN, make_store

URL = "http://testserver/connector.php"


class CountingLimiter(SlidingWindowLimiter):
    def __init__(self) -> None:
        super().__init__(10_000)
        self.acquired = 0

    def acquire(self) -> float:
        self.acquired += 1
        return super().acquire()


def client_for(products: int = 3, token: str = TOKEN) -> tuple[BaseLinkerClient, CountingLimiter]:
    limiter = CountingLimiter()
    http = TestClient(create_app(make_store(products), TOKEN, SlidingWindowLimiter(10_000)))
    return BaseLinkerClient(token, URL, http=http, limiter=limiter), limiter


def test_every_request_goes_through_the_limiter() -> None:
    client, limiter = client_for()
    client.get_inventories()
    list(client.iter_inventory_products(7))
    assert limiter.acquired == 2


def test_error_envelope_raises_with_code() -> None:
    client, _ = client_for(token="wrong")
    with pytest.raises(BaseLinkerError) as caught:
        client.get_inventories()
    assert caught.value.code == "ERROR_BAD_TOKEN"
    assert "wrong" not in str(caught.value)


def test_snapshot_reads_all_pages() -> None:
    client, limiter = client_for(products=2500)
    snapshot = fetch_snapshot(client, 7, "bl_1")
    assert len(snapshot.stock) == 2500
    assert snapshot.index.by_ean["2000000000001"] == "1"
    assert snapshot.stock["2500"] == 2500
    assert limiter.acquired == 3


def test_update_stock_is_sent_in_batches_of_1000() -> None:
    client, _ = client_for(products=2500)
    result = client.update_stock(7, {str(i): {"bl_1": 0} for i in range(1, 2501)})
    assert [len(b.product_ids) for b in result.batches] == [1000, 1000, 500]
    assert result.counter == 2500
    assert result.warnings == {}


def test_failed_batch_reports_what_was_applied_and_what_was_not() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json={"status": "SUCCESS", "counter": 1000, "warnings": []})
        return httpx.Response(
            200, json={"status": "ERROR", "error_code": "X", "error_message": "m"}
        )

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = BaseLinkerClient(TOKEN, URL, http=http, limiter=CountingLimiter())
    with pytest.raises(StockUpdateError) as caught:
        client.update_stock(7, {str(i): {"bl_1": 1} for i in range(1500)})
    assert len(caught.value.completed.batches) == 1
    assert len(caught.value.pending) == 500


def test_transport_errors_are_retried_with_backoff() -> None:
    attempts: list[int] = []
    slept: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) < 3:
            raise httpx.ConnectError("down")
        return httpx.Response(200, json={"status": "SUCCESS", "inventories": []})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = BaseLinkerClient(TOKEN, URL, http=http, limiter=CountingLimiter(), sleep=slept.append)
    assert client.get_inventories() == []
    assert slept == [2.0, 4.0]


def test_retry_policy_grows_caps_and_respects_the_budget() -> None:
    delays = list(RetryPolicy(max_wait_seconds=2 * 3600).delays())
    assert delays[:5] == [2, 4, 8, 16, 32]
    assert max(delays) == 300
    assert sum(delays) == pytest.approx(2 * 3600)


def test_outage_is_waited_out_then_reported_with_its_start_time() -> None:
    def maintenance(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>Maintenance</html>")

    slept: list[float] = []
    started = dt.datetime(2026, 9, 30, 0, 13, tzinfo=dt.UTC)
    client = BaseLinkerClient(
        TOKEN, URL, http=httpx.Client(transport=httpx.MockTransport(maintenance)),
        limiter=CountingLimiter(), retry=RetryPolicy(max_wait_seconds=600),
        sleep=slept.append, now=lambda: started,
    )  # fmt: skip
    with pytest.raises(TransportError) as caught:
        client.get_inventories()
    assert sum(slept) == pytest.approx(600)
    assert caught.value.unavailable_since == started
    assert caught.value.waited_seconds == pytest.approx(600)
    assert "unavailable for 10 min" in str(caught.value)


def test_api_errors_are_not_retried() -> None:
    api_error_calls: list[int] = []

    def api_error(request: httpx.Request) -> httpx.Response:
        api_error_calls.append(1)
        return httpx.Response(200, json={"status": "ERROR", "error_code": "E", "error_message": ""})

    client = BaseLinkerClient(
        TOKEN, URL, http=httpx.Client(transport=httpx.MockTransport(api_error)),
        limiter=CountingLimiter(), sleep=lambda _: None,
    )  # fmt: skip
    with pytest.raises(BaseLinkerError):
        client.get_inventories()
    assert len(api_error_calls) == 1


def test_php_style_empty_array_is_accepted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "SUCCESS", "products": []})

    client = BaseLinkerClient(
        TOKEN, URL, http=httpx.Client(transport=httpx.MockTransport(handler)),
        limiter=CountingLimiter(),
    )  # fmt: skip
    assert list(client.iter_inventory_products(7)) == []


def test_token_is_never_in_repr() -> None:
    client, _ = client_for()
    assert TOKEN not in repr(client)
