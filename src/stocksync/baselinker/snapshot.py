"""Current state of the BaseLinker catalogue: EAN index and stock per product."""

from __future__ import annotations

from dataclasses import dataclass, field

from stocksync.baselinker.client import BaseLinkerClient
from stocksync.normalize import normalize_ean
from stocksync.product_index import ProductIndex


@dataclass(slots=True)
class InventorySnapshot:
    """What the shop holds right now, as the input for planning an update."""

    index: ProductIndex
    stock: dict[str, int] = field(default_factory=dict)
    """product_id -> current quantity in the synchronised warehouse."""
    labels: dict[str, tuple[str, str]] = field(default_factory=dict)
    """product_id -> (sku, name), for the change table in the report."""
    products_without_ean: int = 0


def fetch_snapshot(
    client: BaseLinkerClient, inventory_id: int, warehouse_id: str
) -> InventorySnapshot:
    """Read every product of the catalogue once: EAN -> ID mapping plus current stock."""
    snapshot = InventorySnapshot(index=ProductIndex())
    for product in client.iter_inventory_products(inventory_id):
        product_id = str(product.id)
        snapshot.stock[product_id] = product.stock.get(warehouse_id, 0)
        snapshot.labels[product_id] = (product.sku, product.name)
        ean = normalize_ean(product.ean)
        if ean is None:
            snapshot.products_without_ean += 1
        else:
            snapshot.index.add(ean, product_id)
    return snapshot
