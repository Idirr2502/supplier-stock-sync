"""Typed views of the BaseLinker API responses this project uses."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

MAX_PRODUCTS_PER_STOCK_UPDATE = 1000
PRODUCTS_PER_PAGE = 1000


def _empty_list_as_dict(value: Any) -> Any:
    """PHP encodes an empty associative array as `[]`; treat it as `{}`."""
    return {} if value == [] else value


type PhpDict[K, V] = Annotated[dict[K, V], BeforeValidator(_empty_list_as_dict)]


class _Response(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Inventory(_Response):
    """One catalogue ("inventory") of the account."""

    inventory_id: int
    name: str
    warehouses: list[str] = Field(default_factory=list)
    default_warehouse: str | None = None
    is_default: bool = False


class GetInventoriesResponse(_Response):
    inventories: list[Inventory]


class InventoryProduct(_Response):
    """A product as listed by getInventoryProductsList."""

    id: int
    parent_id: int = 0
    ean: str = ""
    sku: str = ""
    name: str = ""
    stock: PhpDict[str, int] = Field(default_factory=dict)
    """Warehouse id (e.g. "bl_206") -> quantity."""


class GetInventoryProductsListResponse(_Response):
    products: PhpDict[str, InventoryProduct] = Field(default_factory=dict)
    """Keyed by product id; an empty page means the listing is complete."""


class UpdateStockResponse(_Response):
    counter: int
    """Number of updated products."""
    warnings: PhpDict[str, str] = Field(default_factory=dict)
    """Product id -> reason the update of that product failed."""
