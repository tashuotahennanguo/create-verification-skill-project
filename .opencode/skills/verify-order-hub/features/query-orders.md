# Query orders

Querying orders lets an authenticated buyer list only their own orders with 1-indexed pagination and optional status filtering, see an explicit empty page when nothing matches, and never read another buyer's order by list or direct ID.

## Sub-features

- `order-list-default` returns the authenticated buyer's orders newest-first with `page`, `size`, `total`, and `items`.
- `order-list-filter-status` returns only rows whose `status` exactly matches the filter.
- `order-list-empty` returns HTTP `200` with `items: []` and `total: 0` when no row matches.
- `order-list-pagination` honors `page` and `size` and rejects `page < 1` or `size` outside `1..100` with HTTP `400`.
- `order-list-cross-user` returns only the caller's rows; another buyer's rows never appear.
- `order-get-own` returns the seeded order to its owner.
- `order-get-cross-user` returns HTTP `403` with code `FORBIDDEN` for another buyer's order.
- `order-get-not-found` returns HTTP `404` with code `ORDER_NOT_FOUND`.

## How to get to it (user POV)

- Send `GET /api/v1/orders?page=1&size=10` with an optional `&status=<STATUS>` and a buyer Bearer token.
- Send `GET /api/v1/orders/{orderNo}` with a buyer Bearer token.

## Driving it with verify-ctl

Preconditions:

- `doctor` passes on a fresh `launch`.
- Seed data contains `ORD-SEED-0001` (`buyer-1`, `PAID`, `SAVE20`) and `ORD-SEED-0002` (`buyer-1`, `PENDING_PAYMENT`).
- `verify_buyer` has no seed orders in a fresh schema.
- `$CTL` points at `.opencode/skills/verify-order-hub/scripts/verify-ctl.py`.

- **Default list as the seed owner.** Run `python $CTL req --user buyer-1 --expect-status 200 --save query-orders/list.json GET "/api/v1/orders?page=1&size=10"`. Response is HTTP `200`; `data.page` is `1`; `data.size` is `10`; `data.total` is `2`; `data.items` contains `ORD-SEED-0002` before `ORD-SEED-0001` (same seed timestamp, higher id first).
- **Filter by `PAID`.** Run `python $CTL req --user buyer-1 --expect-status 200 --save query-orders/filter-paid.json GET "/api/v1/orders?page=1&size=10&status=PAID"`. Response is HTTP `200`; `data.total` is `1`; the only item is `ORD-SEED-0001` with `status=PAID`; no `PENDING_PAYMENT` row appears.
- **Empty status result.** Run `python $CTL req --user buyer-1 --expect-status 200 --save query-orders/empty.json GET "/api/v1/orders?page=1&size=10&status=CANCELLED"`. Response is HTTP `200`; `data.items` is `[]`; `data.total` is `0`.
- **Pagination slice.** Run `python $CTL req --user buyer-1 --expect-status 200 --save query-orders/page-2.json GET "/api/v1/orders?page=2&size=1"`. Response is HTTP `200`; `data.total` is `2`; `data.items` has exactly one item (`ORD-SEED-0001`).
- **Reject `page=0`.** Run `python $CTL req --user buyer-1 --expect-status 400 --save query-orders/page-zero.json GET "/api/v1/orders?page=0&size=10"`. Response is HTTP `400`, code `PARAM_INVALID`.
- **Reject `size=101`.** Run `python $CTL req --user buyer-1 --expect-status 400 --save query-orders/size-too-large.json GET "/api/v1/orders?page=1&size=101"`. Response is HTTP `400`, code `PARAM_INVALID`.
- **Read the owner's order directly.** Run `python $CTL req --user buyer-1 --expect-status 200 --save query-orders/get-own.json GET /api/v1/orders/ORD-SEED-0001`. Response is HTTP `200`; `data.orderNo` is `ORD-SEED-0001`; `data.userId` is `buyer-1`.
- **Block cross-user direct access.** Run `python $CTL req --user verify_buyer --expect-status 403 --save query-orders/cross-user-direct.json GET /api/v1/orders/ORD-SEED-0001`. Response is HTTP `403`, code `FORBIDDEN`; the body must not contain the seeded order data.
- **Keep cross-user lists separate.** Run `python $CTL req --user verify_buyer --expect-status 200 --save query-orders/cross-user-list.json GET "/api/v1/orders?page=1&size=10"`. On a fresh schema, `data.total` is `0` and `data.items` is `[]`; after creating orders for `verify_buyer`, every item has `userId=verify_buyer` and no `buyer-1` order appears.
- **Not found.** Run `python $CTL req --user verify_buyer --expect-status 404 --save query-orders/not-found.json GET /api/v1/orders/ORD-NOT-EXIST`. Response is HTTP `404`, code `ORDER_NOT_FOUND`.

## Gotchas

- `page` is 1-indexed. `page=0` is rejected with `400`, unlike Spring Data's default 0-indexed pages.
- Seed orders belong to `buyer-1`, not `verify_buyer`. Querying seed orders as `verify_buyer` returns an empty page; fetching `ORD-SEED-0001` directly returns `403`.
- The two seed orders are inserted in one statement and can share the same `createdAt` second. The service sorts by `createdAt DESC, id DESC`, so `ORD-SEED-0002` is first in a fresh schema.
- `createdAt` is a MySQL `DATETIME` rendered without a timezone offset. Do not assert UTC conversion or a fixed timezone.
- Status filtering is an exact match on the trimmed string. Values outside `PENDING_PAYMENT`, `PAID`, and `CANCELLED` simply return an empty page, not an error.
- `size` is capped at `100`; `size=101` and `page=0` both return `400` with `PARAM_INVALID`.
- If a prior feature created orders for `verify_buyer`, the cross-user list is no longer empty. Assert that no item belongs to `buyer-1` rather than asserting `total=0`.
- Direct access checks ownership after existence: a missing order returns `404`, an existing order owned by someone else returns `403`.
