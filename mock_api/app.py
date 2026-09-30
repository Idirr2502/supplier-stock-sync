"""Mock of the BaseLinker API (`POST /connector.php`) for the offline demo and tests."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, Request

from mock_api.store import Store
from stocksync.baselinker.methods import MAX_PRODUCTS_PER_STOCK_UPDATE, PRODUCTS_PER_PAGE
from stocksync.ratelimit import BASELINKER_REQUESTS_PER_MINUTE, SlidingWindowLimiter

ERROR_BAD_TOKEN = ("ERROR_BAD_TOKEN", "Invalid user token")
ERROR_UNKNOWN_METHOD = ("ERROR_UNKNOWN_METHOD", "An empty or unknown method has been used")
ERROR_RATE_LIMIT = ("ERROR_RATE_LIMIT", "Query limit exceeded (mock)")
ERROR_UNKNOWN_INVENTORY = ("ERROR_UNKNOWN_INVENTORY", "Unknown inventory_id (mock)")
ERROR_BAD_PARAMETERS = ("ERROR_BAD_PARAMETERS", "Invalid parameters (mock)")
ERROR_PRODUCTS_LIMIT = ("ERROR_PRODUCTS_LIMIT", "Maximum 1000 products at a time (mock)")

Handler = Callable[[Store, dict[str, Any]], dict[str, Any]]


def error(code_and_message: tuple[str, str]) -> dict[str, Any]:
    code, message = code_and_message
    return {"status": "ERROR", "error_code": code, "error_message": message}


def _inventory_or_error(store: Store, parameters: dict[str, Any]) -> dict[str, Any] | None:
    if parameters.get("inventory_id") != store.inventory_id:
        return error(ERROR_UNKNOWN_INVENTORY)
    return None


def get_inventories(store: Store, parameters: dict[str, Any]) -> dict[str, Any]:
    return {"status": "SUCCESS", "inventories": [store.inventory()]}


def get_inventory_products_list(store: Store, parameters: dict[str, Any]) -> dict[str, Any]:
    if failure := _inventory_or_error(store, parameters):
        return failure
    page = int(parameters.get("page", 1))
    products = sorted(store.products.values(), key=lambda p: p.id)
    if ean := parameters.get("filter_ean"):
        products = [p for p in products if p.ean == ean]
    chunk = products[(page - 1) * PRODUCTS_PER_PAGE : page * PRODUCTS_PER_PAGE]
    listed = {
        str(p.id): {
            "id": p.id,
            "parent_id": 0,
            "ean": p.ean,
            "sku": p.sku,
            "name": p.name,
            "prices": {},
            "stock": dict(p.stock),
        }
        for p in chunk
    }
    return {"status": "SUCCESS", "products": listed}


def update_inventory_products_stock(store: Store, parameters: dict[str, Any]) -> dict[str, Any]:
    if failure := _inventory_or_error(store, parameters):
        return failure
    products = parameters.get("products")
    if not isinstance(products, dict):
        return error(ERROR_BAD_PARAMETERS)
    if len(products) > MAX_PRODUCTS_PER_STOCK_UPDATE:
        return error(ERROR_PRODUCTS_LIMIT)
    counter, warnings = 0, {}
    for raw_id, stocks in products.items():
        product = store.products.get(int(raw_id)) if str(raw_id).isdigit() else None
        if product is None:
            warnings[str(raw_id)] = "Product not found (mock)"
            continue
        if not isinstance(stocks, dict) or any(w != store.warehouse_id for w in stocks):
            warnings[str(raw_id)] = "Unknown warehouse (mock)"
            continue
        product.stock.update({w: int(q) for w, q in stocks.items()})
        counter += 1
    store.stock_updates += 1
    store.products_updated += counter
    return {"status": "SUCCESS", "counter": counter, "warnings": warnings}


METHODS: dict[str, Handler] = {
    "getInventories": get_inventories,
    "getInventoryProductsList": get_inventory_products_list,
    "updateInventoryProductsStock": update_inventory_products_stock,
}


def create_app(store: Store, token: str, limiter: SlidingWindowLimiter | None = None) -> FastAPI:
    """Build the mock around a given store, token and limiter (injectable for tests)."""
    limiter = limiter or SlidingWindowLimiter(BASELINKER_REQUESTS_PER_MINUTE)
    app = FastAPI(title="BaseLinker API mock", docs_url="/_mock/docs", openapi_url=None)

    @app.post("/connector.php")
    async def connector(
        request: Request, x_bltoken: str | None = Header(default=None)
    ) -> dict[str, Any]:
        form = await request.form()
        sent_token = x_bltoken or str(form.get("token") or "")
        if sent_token != token:
            return error(ERROR_BAD_TOKEN)
        if not limiter.try_acquire():
            return error(ERROR_RATE_LIMIT)
        handler = METHODS.get(str(form.get("method") or ""))
        if handler is None:
            return error(ERROR_UNKNOWN_METHOD)
        try:
            parameters = json.loads(str(form.get("parameters") or "{}"))
        except json.JSONDecodeError:
            return error(ERROR_BAD_PARAMETERS)
        if not isinstance(parameters, dict):
            return error(ERROR_BAD_PARAMETERS)
        return handler(store, parameters)

    @app.get("/_mock/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/_mock/stats")
    def stats() -> dict[str, int]:
        return {
            "products": len(store.products),
            "stock_updates": store.stock_updates,
            "products_updated": store.products_updated,
        }

    @app.get("/_mock/products/{product_id}")
    def product(product_id: int) -> dict[str, Any]:
        found = store.products.get(product_id)
        return {"found": False} if found is None else {"found": True, **found.__dict__}

    return app


def app_from_env() -> FastAPI:
    """Factory used by uvicorn in Docker (`--factory mock_api.app:app_from_env`)."""
    store = Store.from_csv(
        Path(os.environ["MOCK_SEED"]),
        inventory_id=int(os.environ.get("MOCK_INVENTORY_ID", "1")),
        warehouse_id=os.environ.get("MOCK_WAREHOUSE_ID", "bl_1"),
    )
    return create_app(store, token=os.environ["MOCK_BL_TOKEN"])
