# BaseLinker API: what the client relies on

Source of truth: the official method documentation at <https://api.baselinker.com>.
Each item below is marked with how it was established.

| Fact | Status |
|---|---|
| Single endpoint `POST https://api.baselinker.com/connector.php`, form fields `method` and `parameters` (JSON string) | documented |
| Token in the `X-BLToken` header (the `token` form field is deprecated) | documented |
| **100 requests per minute** | documented |
| `updateInventoryProductsStock`: `inventory_id`, `products = {product_id: {warehouse_id: qty}}`, **max 1000 products per call**, warehouse ids like `bl_123` | documented |
| `updateInventoryProductsStock` answer: `status`, `counter` (updated products), `warnings` (product id → message) | documented |
| `getInventoryProductsList`: `inventory_id`, `page`, **1000 products per page**, each product with `id`, `ean`, `sku`, `name`, `stock` per warehouse | documented |
| `getInventories`: catalogues with `inventory_id`, `warehouses`, `default_warehouse` | documented |
| Errors come back with **HTTP 200** and `{"status": "ERROR", "error_code", "error_message"}` | observed on the real API (request without a token) |
| `ERROR_BAD_TOKEN` / "Invalid user token" | observed on the real API |
| `ERROR_UNKNOWN_METHOD` / "An empty or unknown method has been used" | reported by API users, not verified |
| Code returned for an unknown `inventory_id` | **unknown**: the mock uses `ERROR_UNKNOWN_INVENTORY` |
| Answer when the request limit is exceeded | **unknown**: the mock uses `ERROR_RATE_LIMIT` |

## Design consequences

- The client checks `status` in every body; HTTP 200 does not mean success.
- The client never relies on a specific error code. Any `status: ERROR` stops the
  operation and is reported with its `error_code` and `error_message`. The two
  unknown codes therefore cannot change its behaviour.
- The limit is respected **proactively**: a sliding-window limiter allows at most 90
  requests per minute (below the documented 100), so the limit is never hit.
- An **outage** (no connection, timeout, HTTP 5xx, or a non-JSON page such as a
  maintenance notice) is waited out with growing pauses (2 s, 4 s, 8 s ... at most 5 min
  apart) for up to `api.outage_max_wait_minutes` in `config/policy.yaml` (default 120).
  After that the run stops, and the report says since when the API was unavailable
  and what was already sent. Waiting is safe because stock updates set absolute values.
  An API error (`status: ERROR`) is not retried, because retrying a rejected request does not fix it.
- Stock updates are sent in batches of at most 1000 products. If a batch fails, the
  result lists which batches were applied and which products were not sent.
- An empty object may arrive as `[]` (PHP encoding); the response models accept both.

## Mock API

`mock_api/` implements the three methods with the documented shapes and limits, the
observed error envelope and the codes above. It enforces 100 requests per minute
by rejecting the excess. Extra endpoints for the demo: `/_mock/health`, `/_mock/stats`,
`/_mock/products/{id}`.
