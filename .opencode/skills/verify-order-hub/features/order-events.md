# Order event audit

The order event audit lets an authenticated buyer read the RocketMQ events that `order-service` published for one of their orders. Creating, paying, and cancelling an order each publish an event; the consumer persists it in `t_order_event_log`, and the API returns the persisted rows in insertion order. This is the proof that the asynchronous MQ path actually delivered, not just that the HTTP mutation returned success.

## Sub-features

- `event-created` consumes and persists `ORDER_CREATED` for a new order.
- `event-paid` consumes and persists `ORDER_PAID` after payment.
- `event-cancelled` consumes and persists `ORDER_CANCELLED` after cancellation.
- `event-api-ordered` returns the order's events in ascending insertion order with a JSON payload.
- `event-user-scoped` returns HTTP `403` for another buyer's order and HTTP `404` for an unknown order.
- `event-db-side-effect` proves the same rows exist in `t_order_event_log` with the expected `event_type` and `order_no`.

## How to get to it (user POV)

- Create/pay/cancel an order through the normal order endpoints.
- Send `GET /api/v1/orders/{orderNo}/events` with the owner's Bearer token.
- Inspect `t_order_event_log` read-only for the committed audit rows.
- Observe the producer/consumer lines in the order-service log.

## Driving it with verify-ctl

Preconditions:

- `doctor` passes and reports both `mq` and `mq-consumer` green. The run was **not** launched with `--no-mq`.
- The run's isolated broker is on `127.0.0.1:20911`, nameserver on `127.0.0.1:19876`, topic `order-events-topic-<run_id>`, consumer group `order-service-event-consumer-<run_id>`.
- A fresh schema is active; `SKU-1001` has stock `50` and `SAVE20` has `100` remaining.
- `$CTL` points at `.opencode/skills/verify-order-hub/scripts/verify-ctl.py`.

- **Create the order whose events will be audited.** Run `python $CTL req --user verify_buyer --expect-status 201 -H "Idempotency-Key: verify-events-{run_id}" --save order-events/create.json POST /api/v1/orders --field sku=SKU-1001 --field quantity=1 --field couponCode=SAVE20`. Response is HTTP `201`; the helper captures `{order_no}`. The producer log line `Published RocketMQ order event: destination=order-events-topic-<run_id>:ORDER_CREATED` appears in `.verify/<run_id>/logs/order-service.log`.
- **Wait for `ORDER_CREATED`.** Run `python $CTL wait-event --event-type ORDER_CREATED --timeout 20 --save order-events/created.json`. The result is `found: true`; `matchedEvents[0].eventType` is `ORDER_CREATED`; `orderNo` matches `{order_no}`; `payload` is a JSON string containing `eventId`, `orderNo`, `userId`, `eventType`, `sku`, `quantity`, `totalAmountCents`, and `occurredAt`.
- **Confirm the created row.** Run `python $CTL db-query "SELECT event_type, order_no, event_id FROM t_order_event_log WHERE order_no='{order_no}' ORDER BY id;" --save order-events/created-db.txt`. Exactly one row exists with `event_type=ORDER_CREATED` and the same `order_no`; `event_id` is a non-empty 32-character hex string.
- **Pay the order.** Run `python $CTL req --user verify_buyer --expect-status 200 --save order-events/pay.json POST "/api/v1/orders/{order_no}/pay"`. Response is HTTP `200`; `data.status` is `PAID`.
- **Wait for `ORDER_PAID`.** Run `python $CTL wait-event --event-type ORDER_PAID --timeout 20 --save order-events/paid.json`. The result is `found: true`; `matchedEvents[0].eventType` is `ORDER_PAID`; `matchedEvents[0].orderNo` matches. The consumer log line `Consumed RocketMQ order event and persisted audit log` appears for this order.
- **Confirm both rows and their order.** Run `python $CTL db-query "SELECT event_type, order_no FROM t_order_event_log WHERE order_no='{order_no}' ORDER BY id;" --save order-events/paid-db.txt`. Rows are `ORDER_CREATED` then `ORDER_PAID` (ascending `id`).
- **Create and cancel a second order.** Run `python $CTL req --user verify_buyer --expect-status 201 -H "Idempotency-Key: verify-events-cancel-{run_id}" --save order-events/create-cancel.json POST /api/v1/orders --field sku=SKU-1002 --field quantity=2`, then `python $CTL req --user verify_buyer --expect-status 200 --save order-events/cancel.json POST "/api/v1/orders/{order_no}/cancel"`. The helper now points `{order_no}` at the second order.
- **Wait for `ORDER_CANCELLED`.** Run `python $CTL wait-event --event-type ORDER_CANCELLED --timeout 20 --save order-events/cancelled.json`. The result is `found: true`; `matchedEvents[0].eventType` is `ORDER_CANCELLED` and `orderNo` matches the second order.
- **Read the event API.** Run `python $CTL req --user verify_buyer --expect-status 200 --save order-events/api.json GET "/api/v1/orders/{order_no}/events"`. Response is HTTP `200`; `data` is a JSON array in ascending `id` order; each row has `eventId`, `orderNo`, `eventType`, `payload`, and `consumedAt`.
- **Block cross-user event reads.** Run `python $CTL req --user verify_buyer_2 --expect-status 403 --save order-events/cross-user.json GET "/api/v1/orders/{order_no}/events"`. Response is HTTP `403`, code `FORBIDDEN`; no event rows are returned.
- **Unknown order.** Run `python $CTL req --user verify_buyer --expect-status 404 --save order-events/not-found.json GET /api/v1/orders/ORD-NOT-EXIST/events`. Response is HTTP `404`, code `ORDER_NOT_FOUND`.
- **Capture the log slice.** Run `python $CTL logs --app order --tail 220 --check-clean --save order-events/app-log-clean.txt`. The slice contains the publish and consume lines for all three event types and no `ERROR`, `Exception`, or `Caused by:` lines.

## Gotchas

- MQ is asynchronous and eventual. `wait-event` polls; do not assume an event exists immediately after `201`/`200`, and do not mark the feature verified if `wait-event` times out.
- A `201`/`200` response does **not** prove delivery. The producer catches broker failures and logs `ERROR` while returning success to the caller. Only `wait-event` plus the `t_order_event_log` row proves the event path.
- A new consumer group starts at `CONSUME_FROM_LAST_OFFSET`. Launch pre-creates the topic and waits for the consumer heartbeat; if you bypass launch, the first event can be missed and the feature will look broken.
- The topic and consumer group are unique per run. Reusing a consumer group across runs can skip old offsets or mix events.
- `GET /api/v1/orders/{orderNo}/events` checks ownership first. A non-owner gets `403`; an unknown order gets `404`; neither leaks event rows.
- Event rows are ordered by `id` ascending, which is consumption order, not the order's `occurredAt`.
- `payload` is a JSON **string**, not a nested object. Parse it if you need `eventId`/`sku`/`occurredAt`; assert on the outer `eventType` and `orderNo` first.
- `eventId` is unique, so a duplicate delivery is ignored by the consumer. This recipe does not drive a broker-side resend; report the duplicate-guard behavior as **not driven** rather than claiming it from code inspection.
- If the run was launched with `--no-mq`, `order-hub.mq.enabled=false` and the consumer is not created. Orders still work, but the events API returns `[]` and this feature must be reported as skipped, not verified.
- Do not query or purge another run's topic/consumer group. Use the run's `doctor` output to confirm the nameserver/broker/topic identity.
