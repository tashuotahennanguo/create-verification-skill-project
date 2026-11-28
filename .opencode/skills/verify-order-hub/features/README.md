# Order Hub verification map

This directory is the maintained source for verifying the caller-facing behavior of `order-service` (Spring Boot REST API) together with its real downstream `pricing-risk-service`, isolated MySQL schema, and isolated RocketMQ broker. Read this index before driving the service, then follow the matching feature file as the recipe.

## Baseline preconditions

- `launch` has completed for a fresh run: `pricing-risk-service` on `127.0.0.1:18082`, `order-service` on `127.0.0.1:18080`, both with profile `verify`.
- MySQL schema `order_hub_verify_<run_id>` was created from `sql/init.sql`; the developer `order_hub` schema was not touched.
- RocketMQ nameserver `127.0.0.1:19876` and broker `127.0.0.1:20911` are this run's isolated processes; topic `order-events-topic-<run_id>` exists and consumer group `order-service-event-consumer-<run_id>` has a heartbeat.
- Nacos registration is disabled. The RPC URL is pinned to the isolated pricing instance.
- `doctor` passes (all checks green) for the current run.
- The run id is available via `python $CTL run-id` and as `{run_id}` inside helper arguments; evidence paths resolve under `.verify-evidence/<run_id>/`.
- Never drive a JVM, schema, topic, or broker that this run did not start.

## Seed data (baseline, before any drive)

| Table | Value | Meaning |
| --- | --- | --- |
| `t_product` | `SKU-1001`, 49900 cents, stock 50, `ON_SALE` | Normal in-stock product. |
| `t_product` | `SKU-1002`, 19900 cents, stock 100, `ON_SALE` | Normal in-stock product for lifecycle tests. |
| `t_product` | `SKU-1003`, 29900 cents, stock 5, `ON_SALE` | Low-stock product for insufficient-stock tests. |
| `t_product` | `SKU-9999`, 9900 cents, stock 10, `OFF_SALE` | Off-sale rejection. |
| `t_coupon` | `SAVE20`, min 20000, discount 2000, remaining 100, `ACTIVE` | Usable coupon. |
| `t_coupon` | `VIP50`, min 50000, discount 5000, remaining 20, `ACTIVE` | High-threshold coupon. |
| `t_coupon` | `EXPIRED10`, min 1000, discount 1000, remaining 10, `DISABLED` | Invalid coupon. |
| `t_order` | `ORD-SEED-0001`, user `buyer-1`, `PAID`, `SAVE20` | Seeded paid order. |
| `t_order` | `ORD-SEED-0002`, user `buyer-1`, `PENDING_PAYMENT` | Seeded pending order. |

Auth is the demo scheme: `Authorization: Bearer demo-token-<userId>` (or `X-User-Id: <userId>`). Any user id is accepted except the risk blacklist `blocked-user` and `fraud-tester`. Risk also rejects a single-order original amount above `500000` cents.

## Driving conventions

Set the helper once per shell from the repository root:

```powershell
$CTL = ".opencode/skills/verify-order-hub/scripts/verify-ctl.py"
```

- Start every recipe from a **fresh `launch`** (new run id, new schema, fresh stock/coupon/order counts). Feature files quote baseline numbers.
- If you must drive several features on one run, capture the current stock/coupon/order state immediately before each step and assert relative deltas instead of the baseline numbers.
- Treat every command, header, path, and field name as literal. Keep flags unchanged.
- Send API requests through `req` so the request, response, status, timing, and redacted headers are captured consistently.
- Use `--field name=value` rather than a raw JSON body in PowerShell. Quote any argument containing `{...}`.
- `{run_id}`, `{order_no}`, `{sku}`, `{user}`, and `{db}` are substituted from run state. `POST /api/v1/orders` records `{order_no}`; `POST /api/v1/products` records `{sku}`.
- `--save` is relative to `.verify-evidence/<run_id>/` unless absolute or prefixed with `.verify-evidence`.
- Query side effects read-only through `db-query` (`SELECT` only).
- Run `logs --app order --check-clean --save ...` after every mutation feature; the slice must not contain `ERROR`, `Exception`, or `Caused by:` lines.
- Never delete `.verify-evidence/<run_id>/` during cleanup.

## Proof and skip reporting

- Capture both the action and the resulting state, not only an HTTP status code.
- Mutation proof requires four checks: the mutation response, a read-back `GET`, a read-only database check of committed side effects, and a clean application log slice.
- MQ proof additionally requires a `wait-event` transcript and a `t_order_event_log` row check. Never infer delivery from `201`; the producer catches broker failures.
- Record the feature ID, run id, and entry point with every artifact under `.verify-evidence/<run_id>/<feature>/`.
- Report an unreachable path with the attempted command and the unmet precondition (for example, `launch --no-mq` means the order-events feature is skipped).
- Never report a skipped entry point as verified through a different endpoint or a unit test.
- A baseline number that no longer matches is a signal to restart with a fresh launch, not a reason to weaken the assertion.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the caller-visible behavior. It then uses exactly four H2 sections in this order:

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every caller-facing entry point (HTTP method/path or event).
3. `Driving it with verify-ctl` starts with `Preconditions:` and uses labeled bullets pairing each action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

Keep internal implementation details (Java class names, Service/Mapper methods) out of the map. Name only external paths, stable fields, required state, commands, and observable proof.

## Features

- [Create an order](./create-order.md) — authenticated order creation, RPC risk/coupon, stock deduction, idempotency, validation rejections, and persistence proof.
- [Query orders](./query-orders.md) — paginated listing, status filtering, empty state, pagination validation, cross-user isolation, and not-found behavior.
- [Order lifecycle](./order-lifecycle.md) — pay and cancel transitions, stock restore, coupon release, invalid transitions, and event emission.
- [取消订单时拦截 VIP_LOCKED 备注](./order-cancel-vip-locked.md) — 备注包含 `VIP_LOCKED` 时取消返回 409 `INVALID_ORDER_STATUS`，且无状态、库存、优惠券或事件副作用。
- [Product inventory](./product-inventory.md) — product list/detail/create, duplicate rejection, stock adjustment, and validation.
- [Order event audit](./order-events.md) — RocketMQ `ORDER_CREATED`/`ORDER_PAID`/`ORDER_CANCELLED` rows and user-scoped event queries.

Auxiliary endpoint: `GET /api/v1/system/config` returns the resolved `maxQuantityPerOrder`, `autoCancelMinutes`, `mqEnabled`, `orderEventTopic`, and `pricingRiskRpcMode`. Use it for diagnosis; it is not a substitute for a feature proof.

## Recommended run sequence

1. `launch` (fresh run id).
2. `doctor` (must be green).
3. Drive one feature file end-to-end.
4. Capture evidence for every step.
5. `cleanup`.
6. Confirm evidence exists and no verification port is listening.
