"""In-memory catalogue behind the mock BaseLinker API."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class Product:
    id: int
    ean: str
    sku: str
    name: str
    stock: dict[str, int] = field(default_factory=dict)


@dataclass(slots=True)
class Store:
    """One inventory with one warehouse, seeded from a CSV file."""

    inventory_id: int
    warehouse_id: str
    products: dict[int, Product] = field(default_factory=dict)
    stock_updates: int = 0
    """Number of successful updateInventoryProductsStock calls."""
    products_updated: int = 0

    @classmethod
    def from_csv(cls, path: Path, *, inventory_id: int, warehouse_id: str) -> Store:
        """Seed file columns: product_id, ean, sku, name, stock (header row required)."""
        store = cls(inventory_id=inventory_id, warehouse_id=warehouse_id)
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                product_id = int(row["product_id"])
                store.products[product_id] = Product(
                    id=product_id,
                    ean=row["ean"],
                    sku=row["sku"],
                    name=row["name"],
                    stock={warehouse_id: int(row["stock"])},
                )
        return store

    def inventory(self) -> dict[str, object]:
        return {
            "inventory_id": self.inventory_id,
            "name": "Demo catalogue",
            "description": "Synthetic data for the stock sync demo",
            "languages": ["pl"],
            "default_language": "pl",
            "price_groups": [1],
            "default_price_group": 1,
            "warehouses": [self.warehouse_id],
            "default_warehouse": self.warehouse_id,
            "reservations": False,
            "is_default": True,
        }
