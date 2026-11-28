# Create an order

Creating an order lets an authenticated buyer place an order for an on-sale SKU, calls the downstream pricing/risk service to check risk and consume a coupon, deducts inventory atomically, persists a `PENDING_PAYMENT` order, and publishes an `ORDER_CREATED` event. Invalid or unaffordable requests must fail without leaving partial order, stock, or coupon changes.

## Sub-features

- `order-create-happy` creates a `PENDING_PAYMENT` order with a `SAVE20` discount, deducts stock, consumes one coupon, and emits `ORDER_CREATED`.
- `order-create-idempotent` returns the same `orderNo` on a retry with the same `Idempotency-Key` and does not double-deduct stock or coupon.
- `order-create-unauthenticated` returns HTTP `401` with code `UNAUTHORIZED`.
- `order-create-risk-rejected` returns HTTP `403` with code `RISK_REJECTED` for `blocked-user` and leaves stock/coupon unchanged.
- `order-create-amount-risk` returns HTTP `403` with code `RISK_REJECTED` when the original amount exceeds `500000` cents.
- `order-create-coupon-invalid` returns HTTP `400` with code `COUPON_INVALID` for a disabled coupon and leaves stock/coupon unchanged.
- `order-create-insufficient-stock` returns HTTP `409` with code `INSUFFICIENT_STOCK`, leaves stock unchanged, and releases the coupon consumed during pricing.
- `order-create-quantity-limit` returns HTTP `400` with code `QUANTITY_LIMIT_EXCEEDED` for quantity `21`.
- `order-create-off-sale` returns HTTP `409` with code `PRODUCT_OFF_SALE` for `SKU-9999`.
- `order-create-persisted` proves the created row, stock, coupon count, and `ORDER_CREATED` audit row through read-back, SQL, and the event API.

## How to get to it (user POV)

- Send `POST /api/v1/orders` with `Authorization: Bearer demo-token-<userId>` and optional `Idempotency-Key`.
- Read the created order via `GET /api/v1/orders/{orderNo}`.
- Read the event audit trail via `GET /api/v1/orders/{orderNo}/events`.
- Inspect committed state with read-only SQL against `t_order`, `t_product`, `t_coupon`, and `t_order_event_log`.

## Driving it with verify-ctl

Preconditions:

- `doctor` passes and the run is a fresh `launch` (schema `order_hub_verify_<run_id>`).
- `doctor` reports `mq` and `mq-consumer` green. If the run used `--no-mq`, skip the `wait-event` bullet and report the event proof as **not driven**; the order/stock/coupon proof still applies.
- `SKU-1001` has stock `50`, `SKU-1003` has stock `5`, `SAVE20` has `100` remaining, `EXPIRED10` is `DISABLED`, and `SKU-9999` is `OFF_SALE`.
- `$CTL` points at `.opencode/skills/verify-order-hub/scripts/verify-ctl.py`.

- **Unauthenticated guard.** Submit without a token. Run `python $CTL req --no-auth --expect-status 401 --save create-order/unauthenticated.json POST /api/v1/orders --field sku=SKU-1001 --field quantity=1`. Response is HTTP `401`, code `UNAUTHORIZED`, and no order row is created.
- **Create the happy-path order.** Place one unit of `SKU-1001` with `SAVE20`. Run `python $CTL req --user verify_buyer --expect-status 201 -H "Idempotency-Key: verify-happy-{run_id}" --save create-order/create.json POST /api/v1/orders --field sku=SKU-1001 --field quantity=1 --field couponCode=SAVE20 --field remark=verify-happy`. Response is HTTP `201`; `data.orderNo` is non-empty; `data.status` is `PENDING_PAYMENT`; `data.originalAmountCents` is `49900`; `data.discountAmountCents` is `2000`; `data.totalAmountCents` is `47900`; `data.couponCode` is `SAVE20`.
- **Confirm persistence through the API.** Run `python $CTL req --user verify_buyer --expect-status 200 --save create-order/readback.json GET "/api/v1/orders/{order_no}"`. Response is HTTP `200` with the same `orderNo`, `sku`, `quantity`, `totalAmountCents`, `couponCode`, and `PENDING_PAYMENT` status.
- **Confirm committed side effects.** Run `python $CTL db-query "SELECT order_no, user_id, sku, quantity, total_amount_cents, coupon_code, status FROM t_order WHERE idempotency_key='verify-happy-{run_id}'; SELECT sku, stock FROM t_product WHERE sku='SKU-1001'; SELECT code, remaining_count FROM t_coupon WHERE code='SAVE20';" --save create-order/db-check.txt`. Exactly one order row exists with `total_amount_cents=47900`; `SKU-1001` stock is `49`; `SAVE20.remaining_count` is `99`.
- **Prove the created event.** Run `python $CTL wait-event --event-type ORDER_CREATED --timeout 20 --save order-events/created.json`. The matched event has `eventType=ORDER_CREATED` and the same `orderNo`.
- **Verify idempotent retry.** Repeat the exact create request with the same header. Run `python $CTL req --user verify_buyer --expect-status 201 -H "Idempotency-Key: verify-happy-{run_id}" --save create-order/retry.json POST /api/v1/orders --field sku=SKU-1001 --field quantity=1 --field couponCode=SAVE20 --field remark=verify-happy`. Response is HTTP `201` with the identical `orderNo`. Run `python $CTL db-query "SELECT order_no, total_amount_cents, status FROM t_order WHERE idempotency_key='verify-happy-{run_id}'; SELECT sku, stock FROM t_product WHERE sku='SKU-1001'; SELECT code, remaining_count FROM t_coupon WHERE code='SAVE20';" --save create-order/retry-db.txt`. The result is still exactly one order row, stock `49`, and coupon `99`.
- **Reject a blacklisted buyer.** Run `python $CTL req --user blocked-user --expect-status 403 --save create-order/risk-rejected.json POST /api/v1/orders --field sku=SKU-1001 --field quantity=1`. Response is HTTP `403`, code `RISK_REJECTED`; the DB query still shows stock `49` and coupon `99`.
- **Reject an over-limit amount.** Run `python $CTL req --user verify_buyer --expect-status 403 --save create-order/amount-risk.json POST /api/v1/orders --field sku=SKU-1001 --field quantity=11`. Quantity `11` is allowed by the quantity rule, but `11 × 49900 = 548900` exceeds the `500000`-cent risk limit. Response is HTTP `403`, code `RISK_REJECTED`; no order row and no stock/coupon change.
- **Reject a disabled coupon.** Run `python $CTL req --user verify_buyer --expect-status 400 --save create-order/coupon-invalid.json POST /api/v1/orders --field sku=SKU-1001 --field quantity=1 --field couponCode=EXPIRED10`. Response is HTTP `400`, code `COUPON_INVALID`; stock stays `49` and `SAVE20` stays `99`.
- **Reject insufficient stock and release the coupon.** Run `python $CTL req --user verify_buyer --expect-status 409 --save create-order/insufficient-stock.json POST /api/v1/orders --field sku=SKU-1003 --field quantity=6 --field couponCode=SAVE20`. Response is HTTP `409`, code `INSUFFICIENT_STOCK`. Run `python $CTL db-query "SELECT sku, stock FROM t_product WHERE sku='SKU-1003'; SELECT code, remaining_count FROM t_coupon WHERE code='SAVE20'; SELECT COUNT(*) AS orders FROM t_order WHERE sku='SKU-1003';" --save create-order/insufficient-db.txt`. `SKU-1003` stock stays `5`; `SAVE20` stays `99` (consumed then released); no `SKU-1003` order row exists.
- **Reject the quantity limit.** Run `python $CTL req --user verify_buyer --expect-status 400 --save create-order/quantity-limit.json POST /api/v1/orders --field sku=SKU-1001 --field quantity=21`. Response is HTTP `400`, code `QUANTITY_LIMIT_EXCEEDED`; stock/coupon unchanged.
- **Reject an off-sale product.** Run `python $CTL req --user verify_buyer --expect-status 409 --save create-order/off-sale.json POST /api/v1/orders --field sku=SKU-9999 --field quantity=1`. Response is HTTP `409`, code `PRODUCT_OFF_SALE`; no order row.
- **Confirm the negative paths left no residue.** Run `python $CTL db-query "SELECT sku, stock FROM t_product WHERE sku='SKU-1001'; SELECT code, remaining_count FROM t_coupon WHERE code='SAVE20'; SELECT COUNT(*) AS verify_buyer_orders FROM t_order WHERE user_id='verify_buyer';" --save create-order/negative-db.txt`. `SKU-1001` stock is `49`, `SAVE20` is `99`, and `verify_buyer_orders` is `1` (the happy-path order; the idempotent retry did not add a row, and no rejection path inserted one).
- **Capture the log slice.** Run `python $CTL logs --app order --tail 200 --check-clean --save create-order/app-log-clean.txt`. The slice contains the publish/consume lines for `ORDER_CREATED` and no `ERROR`, `Exception`, or `Caused by:` lines from this feature.

## Gotchas

- `Idempotency-Key` is unique per `(user_id, idempotency_key)` inside the run schema. Always include `{run_id}`; a hardcoded key can collide with an earlier step in the same run.
- The coupon is consumed during the pricing RPC **before** the local stock update. On `INSUFFICIENT_STOCK`, the order service must call the release RPC. Verify the coupon count; a count of `98` instead of `99` means compensation failed.
- Risk checks run after quantity and product checks. A quantity of `21` never reaches risk; a quantity of `11` of `SKU-1001` does, and is rejected for amount rather than quantity.
- `blocked-user` and `fraud-tester` are blacklisted. Any other user id is accepted by this demo auth.
- HTTP `201` is returned for the happy path even though the controller returns a `Result` envelope; assert on `data.status`, not only the HTTP code.
- Money is integer cents. `47900` means `479.00`, not `47900` yuan.
- If `wait-event` times out, do not mark the feature verified. Check `doctor` (MQ broker + consumer heartbeat), the order log for `Published RocketMQ order event`, and the broker log before retrying.
- Product and coupon names/seed values are Chinese; do not paste console-mangled text into assertions. Assert on SKU/code/count fields.
