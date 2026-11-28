# Order lifecycle

The order lifecycle lets an authenticated buyer pay a pending order or cancel a pending order. Paying moves `PENDING_PAYMENT` to `PAID`; cancelling moves `PENDING_PAYMENT` to `CANCELLED` and restores inventory and the coupon consumed at creation. Both transitions publish an audit event, and both reject invalid states, non-owners, and missing orders.

## Sub-features

- `order-pay-happy` moves a pending order to `PAID` and emits `ORDER_PAID` without changing stock or coupon count.
- `order-pay-invalid-state` returns HTTP `409` with code `INVALID_ORDER_STATUS` when paying an already paid order.
- `order-cancel-happy` moves a pending order to `CANCELLED`, restores stock, releases the coupon, and emits `ORDER_CANCELLED`.
- `order-cancel-invalid-state` returns HTTP `409` with code `INVALID_ORDER_STATUS` when cancelling a non-pending order.
- `order-lifecycle-cross-user` returns HTTP `403` with code `FORBIDDEN` when a non-owner pays or cancels another buyer's order.
- `order-lifecycle-not-found` returns HTTP `404` with code `ORDER_NOT_FOUND` for an unknown order number.
- `order-lifecycle-persisted` proves status, stock, coupon, and event rows for both transitions.

## How to get to it (user POV)

- Create an order via `POST /api/v1/orders`.
- Pay it via `POST /api/v1/orders/{orderNo}/pay`.
- Cancel it via `POST /api/v1/orders/{orderNo}/cancel`.
- Read the result via `GET /api/v1/orders/{orderNo}` and the audit trail via `GET /api/v1/orders/{orderNo}/events`.

## Driving it with verify-ctl

Preconditions:

- `doctor` passes on a fresh `launch`, including `mq` and `mq-consumer`. If the run used `--no-mq`, skip the two `wait-event` bullets and report event proof as **not driven**; status/stock/coupon proof still applies.
- `SKU-1002` has stock `100`, `SKU-1001` has stock `50`, and `SAVE20` has `100` remaining.
- Seed order `ORD-SEED-0002` belongs to `buyer-1` and is `PENDING_PAYMENT`.
- `$CTL` points at `.opencode/skills/verify-order-hub/scripts/verify-ctl.py`.

- **Create a payable order.** Run `python $CTL req --user verify_buyer --expect-status 201 -H "Idempotency-Key: verify-lifecycle-pay-{run_id}" --save order-lifecycle/create-pay.json POST /api/v1/orders --field sku=SKU-1002 --field quantity=2 --field couponCode=SAVE20`. Response is HTTP `201`; `data.status` is `PENDING_PAYMENT`; `data.originalAmountCents` is `39800`; `data.discountAmountCents` is `2000`; `data.totalAmountCents` is `37800`. `SKU-1002` stock is `98`; `SAVE20` is `99`.
- **Pay the order.** Run `python $CTL req --user verify_buyer --expect-status 200 --save order-lifecycle/pay.json POST "/api/v1/orders/{order_no}/pay"`. Response is HTTP `200`; `data.status` is `PAID`. Run `python $CTL db-query "SELECT order_no, status FROM t_order WHERE order_no='{order_no}'; SELECT sku, stock FROM t_product WHERE sku='SKU-1002'; SELECT code, remaining_count FROM t_coupon WHERE code='SAVE20';" --save order-lifecycle/pay-db.txt`. The row is `PAID`; stock stays `98`; coupon stays `99`.
- **Prove the paid event.** Run `python $CTL wait-event --event-type ORDER_PAID --timeout 20 --save order-events/paid.json`. The matched event has `eventType=ORDER_PAID` and the same `orderNo`.
- **Reject a second payment.** Run `python $CTL req --user verify_buyer --expect-status 409 --save order-lifecycle/pay-again.json POST "/api/v1/orders/{order_no}/pay"`. Response is HTTP `409`, code `INVALID_ORDER_STATUS`; the order remains `PAID`.
- **Reject cancelling the paid order.** While `{order_no}` still points at the paid order, run `python $CTL req --user verify_buyer --expect-status 409 --save order-lifecycle/cancel-paid.json POST "/api/v1/orders/{order_no}/cancel"`. Response is HTTP `409`, code `INVALID_ORDER_STATUS`; the paid order remains `PAID`, and `SKU-1002` stock/coupon stay `98`/`99`.
- **Create a cancellable coupon order.** Run `python $CTL req --user verify_buyer --expect-status 201 -H "Idempotency-Key: verify-lifecycle-cancel-{run_id}" --save order-lifecycle/create-cancel.json POST /api/v1/orders --field sku=SKU-1001 --field quantity=1 --field couponCode=SAVE20`. Response is HTTP `201` with a new `orderNo`; `SKU-1001` stock is `49`; `SAVE20` is `98`.
- **Cancel it.** Run `python $CTL req --user verify_buyer --expect-status 200 --save order-lifecycle/cancel.json POST "/api/v1/orders/{order_no}/cancel"`. Response is HTTP `200`; `data.status` is `CANCELLED`. Run `python $CTL db-query "SELECT order_no, status FROM t_order WHERE order_no='{order_no}'; SELECT sku, stock FROM t_product WHERE sku='SKU-1001'; SELECT code, remaining_count FROM t_coupon WHERE code='SAVE20';" --save order-lifecycle/cancel-db.txt`. The row is `CANCELLED`; `SKU-1001` stock is back to `50`; `SAVE20` is back to `99`.
- **Prove the cancelled event.** Run `python $CTL wait-event --event-type ORDER_CANCELLED --timeout 20 --save order-events/cancelled.json`. The matched event has `eventType=ORDER_CANCELLED` and the same `orderNo`.
- **Reject a second cancellation.** Run `python $CTL req --user verify_buyer --expect-status 409 --save order-lifecycle/cancel-again.json POST "/api/v1/orders/{order_no}/cancel"`. Response is HTTP `409`, code `INVALID_ORDER_STATUS`; stock and coupon count do not change again.
- **Block cross-user transitions.** Run `python $CTL req --user verify_buyer --expect-status 403 --save order-lifecycle/cross-user.json POST /api/v1/orders/ORD-SEED-0002/cancel`. Response is HTTP `403`, code `FORBIDDEN`; `ORD-SEED-0002` remains `PENDING_PAYMENT` and belongs to `buyer-1`.
- **Unknown order.** Run `python $CTL req --user verify_buyer --expect-status 404 --save order-lifecycle/not-found.json POST /api/v1/orders/ORD-NOT-EXIST/cancel`. Response is HTTP `404`, code `ORDER_NOT_FOUND`.
- **Capture the log slice.** Run `python $CTL logs --app order --tail 200 --check-clean --save order-lifecycle/app-log-clean.txt`. The slice contains the `ORDER_PAID`/`ORDER_CANCELLED` publish/consume lines and no `ERROR`, `Exception`, or `Caused by:` lines.

## Gotchas

- Pay and cancel both call the ownership check first. A non-owner gets `403`; a missing order gets `404`; only then is the status checked, so a non-owner never learns or changes the status.
- Both transitions use a conditional status update. A second call on an already transitioned order returns `409`, not `200`.
- Cancel restores stock by the ordered quantity and releases the coupon by code. If the coupon release RPC fails, the order is still cancelled and stock is restored, but the coupon count stays low and the pricing service logs an `ERROR`; treat that as a defect.
- Pay does not consume or release a coupon. A paid order keeps its coupon consumption.
- `SAVE20` has a `20000`-cent minimum, so the `SKU-1002 × 2 = 39800` order qualifies. A lower-value order would fail pricing before lifecycle.
- The event is published after commit. Pay/cancel can return `200` before `wait-event` sees the row; poll, do not sleep a fixed amount and assume.
- Baseline stock/coupon numbers assume this is the first feature run. If you ran create-order first, capture the pre-step values and assert deltas.
- Cancelling `ORD-SEED-0002` as `buyer-1` would be a valid lifecycle drive in a different scenario, but this recipe uses it only to prove cross-user rejection. Do not mutate seed data and then reuse the seed-based assertions.
