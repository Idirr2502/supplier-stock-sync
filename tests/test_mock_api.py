"""The mock BaseLinker API follows the documented contract."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mock_api.app import create_app
from mock_api.store import Product, Store
from stocksync.ratelimit import SlidingWindowLimiter

TOKEN = "test-token"


def make_store(count: int = 3) -> Store:
    store = Store(inventory_id=7, warehouse_id="bl_1")
    for i in range(1, count + 1):
        store.products[i] = Product(i, f"20000000000{i:02d}", f"S{i}", f"P{i}", {"bl_1": i})
    return store


def post(client: TestClient, method: str, params: dict[str, Any], token: str = TOKEN) -> Any:
    data = {"method": method, "parameters": json.dumps(params)}
    response = client.post("/connector.php", data=data, headers={"X-BLToken": token})
    assert response.status_code == 200
    return response.json()


@pytest.fixture
def store() -> Store:
    return make_store()


@pytest.fixture
def client(store: Store) -> TestClient:
    return TestClient(create_app(store, TOKEN))


def test_bad_token(client: TestClient) -> None:
    body = post(client, "getInventories", {}, token="wrong")
    assert body == {
        "status": "ERROR",
        "error_code": "ERROR_BAD_TOKEN",
        "error_message": "Invalid user token",
    }


def test_unknown_method(client: TestClient) -> None:
    assert post(client, "getNothing", {})["error_code"] == "ERROR_UNKNOWN_METHOD"


def test_get_inventories(client: TestClient) -> None:
    body = post(client, "getInventories", {})
    (inventory,) = body["inventories"]
    assert (inventory["inventory_id"], inventory["warehouses"]) == (7, ["bl_1"])


def test_products_list_is_paged_by_1000() -> None:
    client = TestClient(create_app(make_store(1500), TOKEN))
    pages = [
        post(client, "getInventoryProductsList", {"inventory_id": 7, "page": p}) for p in (1, 2, 3)
    ]
    assert [len(p["products"]) for p in pages] == [1000, 500, 0]
    assert pages[0]["products"]["1"]["stock"] == {"bl_1": 1}


def test_update_stock_counts_and_warns(client: TestClient, store: Store) -> None:
    params = {
        "inventory_id": 7,
        "products": {"1": {"bl_1": 40}, "99": {"bl_1": 1}, "2": {"bl_9": 1}},
    }
    body = post(client, "updateInventoryProductsStock", params)
    assert body["status"] == "SUCCESS"
    assert body["counter"] == 1
    assert set(body["warnings"]) == {"99", "2"}
    assert store.products[1].stock == {"bl_1": 40}
    assert store.products[2].stock == {"bl_1": 2}


def test_update_stock_rejects_more_than_1000_products(client: TestClient) -> None:
    products = {str(i): {"bl_1": 1} for i in range(1001)}
    body = post(client, "updateInventoryProductsStock", {"inventory_id": 7, "products": products})
    assert body["error_code"] == "ERROR_PRODUCTS_LIMIT"


def test_unknown_inventory(client: TestClient) -> None:
    body = post(client, "getInventoryProductsList", {"inventory_id": 8})
    assert body["error_code"] == "ERROR_UNKNOWN_INVENTORY"


def test_rate_limit_is_enforced(store: Store) -> None:
    client = TestClient(create_app(store, TOKEN, SlidingWindowLimiter(100)))
    codes = [post(client, "getInventories", {}).get("error_code") for _ in range(101)]
    assert codes[:100] == [None] * 100
    assert codes[100] == "ERROR_RATE_LIMIT"
