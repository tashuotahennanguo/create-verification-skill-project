# Create an order

Create an order lets an authenticated buyer place an order for an in-stock SKU, deducts inventory atomically, enforces idempotency on retries, and rejects invalid requests without mutating state.

## Sub-features

- `order-create-happy` creates a `PENDING_PAYMENT` order and decrements available stock.
- `order-create-idempotent` returns the same order ID without double-deducting stock when retried with the same `Idempotency-Key`.
- `order-create-insufficient-stock` returns HTTP `409` with error code `INSUFFICIENT_STOCK` and leaves stock unchanged.
- `order-create-unauthenticated` returns HTTP `401` when `Authorization` header is missing.

## How to get to it (user POV)

- Send `POST /api/v1/orders` with a valid buyer Bearer token and `Idempotency-Key` header.
- Read back the created order via `GET /api/v1/orders/{orderId}`.

## Driving it with verify-ctl

Preconditions:

- `verify-ctl.sh doctor` passes on `http://127.0.0.1:18081` with a fresh `verify` database.
- `SKU-1001` exists with `available_stock = 50` and `unit_price_cents = 1990`.
- `verify_buyer` token is loaded via `verify-ctl.sh login verify_buyer`.

- **Unauthenticated guard.** Submit without a token. Run `verify-ctl.sh req --no-auth POST /api/v1/orders '{"sku":"SKU-1001","quantity":1}'`. Response status is `401` and no row is inserted into `orders`.
- **Create order.** Place a valid order for quantity `2`. Run `verify-ctl.sh req POST /api/v1/orders '{"sku":"SKU-1001","quantity":2}' -H "Idempotency-Key: verify-$RUN_ID-001" --save .verify-evidence/$RUN_ID/create-order/create.json`. Response status is `201`, body contains `orderId`, `status: "PENDING_PAYMENT"`, and `totalAmountCents: 3980`.
- **Verify idempotent retry.** Repeat the exact same request with `Idempotency-Key: verify-$RUN_ID-001`. Run `verify-ctl.sh req POST /api/v1/orders '{"sku":"SKU-1001","quantity":2}' -H "Idempotency-Key: verify-$RUN_ID-001" --save .verify-evidence/$RUN_ID/create-order/retry.json`. Response returns the identical `orderId` and does not create a second order.
- **Confirm persistence (read-back).** Fetch the order via public API. Run `verify-ctl.sh req GET "/api/v1/orders/$ORDER_ID" --save .verify-evidence/$RUN_ID/create-order/readback.json`. Response status is `200`, `sku` is `SKU-1001`, `quantity` is `2`, and `status` is `PENDING_PAYMENT`.
- **Verify DB side effects.** Inspect committed rows. Run `verify-ctl.sh db-query "SELECT status, quantity, total_amount_cents FROM orders WHERE id='$ORDER_ID'; SELECT available_stock FROM inventory WHERE sku='SKU-1001';" --save .verify-evidence/$RUN_ID/create-order/db-check.txt`. Order row matches and `available_stock` is `48` (not `46`).
- **Insufficient stock rejection.** Attempt to order `999` units. Run `verify-ctl.sh req POST /api/v1/orders '{"sku":"SKU-1001","quantity":999}' -H "Idempotency-Key: verify-$RUN_ID-002" --save .verify-evidence/$RUN_ID/create-order/insufficient.json`. Response status is `409`, `error.code` is `INSUFFICIENT_STOCK`, and `available_stock` remains `48`.
- **Log proof.** Capture log lines from this run window. Run `verify-ctl.sh logs --since "$STEP_START" --save .verify-evidence/$RUN_ID/create-order/app.log`. No `ERROR` or unhandled stack traces appear.

## Gotchas

- `Idempotency-Key` is cached in Redis for 24h; reusing a hardcoded key across runs returns stale responses from an earlier run if Redis was not reset. Always embed `$RUN_ID`.
- Monetary fields are serialized in integer cents (`totalAmountCents`), not decimal strings.
- Do not rely on `POST` returning `201` alone — a misconfigured `@Transactional` boundary can return `201` while failing to commit inventory deduction; always run the read-back `GET` and DB check.
- If payment webhook confirmation is tested later, note that the external payment gateway is stubbed under profile `verify`; record that boundary in the run summary.
