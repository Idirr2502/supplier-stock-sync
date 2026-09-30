"""BaseLinker API client: one POST endpoint, method name + JSON parameters."""

from __future__ import annotations

import datetime as dt
import json
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from stocksync.baselinker.methods import (
    MAX_PRODUCTS_PER_STOCK_UPDATE,
    PRODUCTS_PER_PAGE,
    GetInventoriesResponse,
    GetInventoryProductsListResponse,
    Inventory,
    InventoryProduct,
    UpdateStockResponse,
)
from stocksync.ratelimit import SlidingWindowLimiter

DEFAULT_URL = "https://api.baselinker.com/connector.php"
DEFAULT_REQUESTS_PER_MINUTE = 90
"""Stay below the documented 100/minute, leaving room for clock skew and other tools."""

StockUpdate = Mapping[str, Mapping[str, int]]
"""product_id -> {warehouse_id: quantity}, the shape updateInventoryProductsStock expects."""


class BaseLinkerError(Exception):
    """The API answered `status: ERROR`."""

    def __init__(self, method: str, code: str, message: str) -> None:
        super().__init__(f"{method}: {code}: {message}")
        self.method = method
        self.code = code
        self.message = message


class TransportError(Exception):
    """The API stayed unreachable for longer than the retry policy allows."""

    def __init__(self, message: str, unavailable_since: dt.datetime, waited_seconds: float) -> None:
        super().__init__(message)
        self.unavailable_since = unavailable_since
        self.waited_seconds = waited_seconds


class _OutageError(Exception):
    """Internal: this attempt failed in a way worth retrying."""


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """How long to wait out an API outage (e.g. a nightly maintenance window)."""

    max_wait_seconds: float = 2 * 3600
    first_delay_seconds: float = 2.0
    max_delay_seconds: float = 300.0

    def delays(self) -> Iterator[float]:
        """Pauses between attempts: 2, 4, 8 ... capped, until the total budget is spent."""
        total, delay = 0.0, self.first_delay_seconds
        while total < self.max_wait_seconds:
            step = min(delay, self.max_delay_seconds, self.max_wait_seconds - total)
            yield step
            total += step
            delay *= 2


@dataclass(slots=True)
class BatchResult:
    """Outcome of one updateInventoryProductsStock call."""

    product_ids: list[str]
    counter: int
    warnings: dict[str, str]


@dataclass(slots=True)
class StockUpdateResult:
    """All batches of one stock update, in the order they were sent."""

    batches: list[BatchResult] = field(default_factory=list)

    @property
    def counter(self) -> int:
        return sum(b.counter for b in self.batches)

    @property
    def warnings(self) -> dict[str, str]:
        return {pid: msg for b in self.batches for pid, msg in b.warnings.items()}


class StockUpdateError(Exception):
    """A batch failed; `completed` holds the batches that were applied before it."""

    def __init__(self, completed: StockUpdateResult, pending: list[str], cause: Exception) -> None:
        super().__init__(f"stock update stopped after {len(completed.batches)} batch(es): {cause}")
        self.completed = completed
        self.pending = pending
        """Product ids that were not sent."""
        self.cause = cause


class BaseLinkerClient:
    """Synchronous client for the few methods the stock sync needs."""

    def __init__(
        self,
        token: str,
        url: str = DEFAULT_URL,
        *,
        http: httpx.Client | None = None,
        limiter: SlidingWindowLimiter | None = None,
        retry: RetryPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], dt.datetime] = lambda: dt.datetime.now().astimezone(),
    ) -> None:
        if not token:
            raise ValueError("BaseLinker API token is empty")
        self._token = token
        self._url = url
        self._http = http or httpx.Client(timeout=30.0)
        self._limiter = limiter or SlidingWindowLimiter(DEFAULT_REQUESTS_PER_MINUTE)
        self._retry = retry or RetryPolicy()
        self._sleep = sleep
        self._now = now

    def __repr__(self) -> str:
        return f"BaseLinkerClient(url={self._url!r})"

    def call(self, method: str, parameters: Mapping[str, Any]) -> dict[str, Any]:
        """Call one API method and return the decoded body of a SUCCESS response."""
        data = {"method": method, "parameters": json.dumps(parameters)}
        headers = {"X-BLToken": self._token}
        delays = self._retry.delays()
        unavailable_since: dt.datetime | None = None
        waited = 0.0
        while True:
            self._limiter.acquire()
            try:
                body = self._post(data, headers)
                break
            except _OutageError as outage:
                unavailable_since = unavailable_since or self._now()
                delay = next(delays, None)
                if delay is None:
                    raise TransportError(
                        f"{method}: API unavailable for {waited / 60:.0f} min ({outage})",
                        unavailable_since,
                        waited,
                    ) from outage.__cause__
                self._sleep(delay)
                waited += delay
        if body.get("status") != "SUCCESS":
            raise BaseLinkerError(
                method, str(body.get("error_code", "UNKNOWN")), str(body.get("error_message", ""))
            )
        return body

    def _post(self, data: dict[str, str], headers: dict[str, str]) -> dict[str, Any]:
        """One HTTP round trip; anything that looks like an outage raises `_OutageError`."""
        try:
            response = self._http.post(self._url, data=data, headers=headers)
        except httpx.TransportError as exc:
            raise _OutageError(type(exc).__name__) from exc
        if response.status_code >= 500:
            raise _OutageError(f"HTTP {response.status_code}")
        try:
            body = response.json()
        except json.JSONDecodeError as exc:
            raise _OutageError("response is not JSON") from exc
        if not isinstance(body, dict):
            raise _OutageError("unexpected response shape")
        return body

    def get_inventories(self) -> list[Inventory]:
        """All catalogues of the account, with their warehouses."""
        return GetInventoriesResponse.model_validate(self.call("getInventories", {})).inventories

    def iter_inventory_products(self, inventory_id: int) -> Iterator[InventoryProduct]:
        """Every product of a catalogue, following the documented 1000-per-page paging."""
        page = 1
        while True:
            body = self.call(
                "getInventoryProductsList", {"inventory_id": inventory_id, "page": page}
            )
            products = GetInventoryProductsListResponse.model_validate(body).products
            yield from products.values()
            if len(products) < PRODUCTS_PER_PAGE:
                return
            page += 1

    def update_stock(self, inventory_id: int, stock: StockUpdate) -> StockUpdateResult:
        """Send stock in batches of at most 1000 products."""
        product_ids = list(stock)
        result = StockUpdateResult()
        for start in range(0, len(product_ids), MAX_PRODUCTS_PER_STOCK_UPDATE):
            batch = product_ids[start : start + MAX_PRODUCTS_PER_STOCK_UPDATE]
            parameters = {
                "inventory_id": inventory_id,
                "products": {pid: dict(stock[pid]) for pid in batch},
            }
            try:
                body = self.call("updateInventoryProductsStock", parameters)
            except (BaseLinkerError, TransportError) as exc:
                raise StockUpdateError(result, product_ids[start:], exc) from exc
            response = UpdateStockResponse.model_validate(body)
            result.batches.append(BatchResult(batch, response.counter, dict(response.warnings)))
        return result
