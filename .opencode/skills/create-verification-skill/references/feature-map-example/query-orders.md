# Query orders

Query orders lets an authenticated buyer list their own orders with pagination and status filtering, see an explicit empty page when nothing matches, and never see orders belonging to another buyer.

## Sub-features

- `order-list-default` returns paginated orders for the authenticated buyer sorted newest-first.
- `order-list-filter-status` filters results strictly by order status.
- `order-list-empty` returns HTTP `200` with an empty `items: []` and `total: 0` when no orders match.
- `order-list-tenant-isolation` prevents `verify_buyer_2` from viewing `verify_buyer`'s orders by list or direct ID.

## How to get to it (user POV)

- Send `GET /api/v1/orders?page=1&size=10` (optional `&status=<STATUS>`) with a buyer Bearer token.
- Send `GET /api/v1/orders/{orderId}` with a buyer Bearer token.

## Driving it with verify-ctl

Preconditions:

- `verify-ctl.sh doctor` passes on `http://127.0.0.1:18081`.
- Baseline seed includes at least one `PAID` order and one `PENDING_PAYMENT` order for `verify_buyer`, and zero orders for `verify_buyer_2`.

- **Default list.** Fetch first page for `verify_buyer`. Run `verify-ctl.sh req GET "/api/v1/orders?page=1&size=10" --save .verify-evidence/$RUN_ID/query-orders/list.json`. Response status is `200`, `items` contains both seeded orders sorted by `createdAt` descending, and `total` matches item count.
- **Filter by status.** Request only `PAID` orders. Run `verify-ctl.sh req GET "/api/v1/orders?page=1&size=10&status=PAID" --save .verify-evidence/$RUN_ID/query-orders/filter-paid.json`. Every item in `items` has `status: "PAID"` and no `PENDING_PAYMENT` order appears.
- **Empty match.** Filter by a status with no seeded orders (`CANCELLED`). Run `verify-ctl.sh req GET "/api/v1/orders?page=1&size=10&status=CANCELLED" --save .verify-evidence/$RUN_ID/query-orders/empty.json`. Response status is `200`, `items` is `[]`, and `total` is `0`.
- **Cross-user isolation.** Authenticate as `verify_buyer_2` and attempt to list and fetch `verify_buyer`'s order. Run `verify-ctl.sh login verify_buyer_2`, then `verify-ctl.sh req GET "/api/v1/orders?page=1&size=10" --save .verify-evidence/$RUN_ID/query-orders/buyer2-list.json` and `verify-ctl.sh req GET "/api/v1/orders/$BUYER1_ORDER_ID" --save .verify-evidence/$RUN_ID/query-orders/buyer2-direct.json`. List returns `items: []`; direct fetch returns HTTP `403` or `404` (never `200`).

## Gotchas

- `page` parameter is 1-indexed (`page=1` is the first page), unlike Spring Data's default 0-indexed `Pageable`. Passing `page=0` returns HTTP `400`.
- `createdAt` timestamps are UTC ISO-8601 strings; verify ordering against UTC, not local machine timezone.
- Switching users via `verify-ctl.sh login` overwrites the active cached token in `.verify/token`; log back in as `verify_buyer` before running subsequent recipes.
