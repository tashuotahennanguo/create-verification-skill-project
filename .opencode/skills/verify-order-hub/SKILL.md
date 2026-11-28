---
name: verify-order-hub
description: "对 Order Hub（Spring Boot REST API + OpenFeign RPC + RocketMQ + MySQL）的真实隔离运行实例执行端到端验证，采集原始证据并自动生成面向人类阅读的中文验收报告 REPORT.md。适用于代码改动、缺陷修复或提交 PR 前的自证。"
compatibility: opencode
---

# Verify Order Hub

Order Hub is a Java 21 / Spring Boot 3.2 multi-module demo with two runtime services:

- `order-service` (caller-facing REST API): products, orders, payment/cancel, order-event audit.
- `pricing-risk-service` (downstream RPC): risk checks and coupon pricing/consumption/release.

The verification surface is the HTTP API on `order-service`, with the real `pricing-risk-service`, MySQL schema, and RocketMQ broker running as isolated dependencies. The primary caller is an authenticated buyer using `Authorization: Bearer demo-token-<userId>`.

**This checkout has been proven with this skill** on Windows 11 + Java 21 + Maven 3.6.3 + MySQL 8.0.11 + RocketMQ 5.5.0. See [Proven run](#proven-run).

---

## 执行前身份确认（前置）

- 若用户未在指令中指定测试身份，正式驱动接口前先简短向用户确认：本次是否需要单独测试指定账号（或若后续接入标准账密登录/多组织体系，确认具体测试账号、所属组织及是否包含跨账号/跨组织越权验证）。

---

## Isolation model (read before launching)

| Resource | Verification use | Safety rule |
| --- | --- | --- |
| Order API | `127.0.0.1:18080`, `verify` profile | Never drive a process this run did not launch. |
| Pricing RPC | `127.0.0.1:18082`, `verify` profile | Direct URL; Nacos discovery is not used for this call. |
| MySQL | Dedicated schema `order_hub_verify_<run_id>` on the shared local MySQL | Schema is created from `sql/init.sql` and dropped by cleanup. Never touch the developer `order_hub` schema. |
| RocketMQ | Dedicated nameserver `19876` and broker `20911` under `.verify/<run_id>/rocketmq` | Unique topic `order-events-topic-<run_id>` and consumer group `order-service-event-consumer-<run_id>`. |
| Nacos | Shared `127.0.0.1:8848`, read-only config import | `spring.cloud.nacos.discovery.register-enabled=false`; no registration, no config writes, no dev traffic routing. |
| Evidence | `.verify-evidence/<run_id>/` | Never deleted by cleanup. |

The launcher pins the datasource URL, risk rules, MQ topic/group, and RPC URL on the command line, so a shared Nacos `order-service.yml` cannot redirect the verification run.

---

## Launch

Run from the repository root:

```powershell
$CTL = ".opencode/skills/verify-order-hub/scripts/verify-ctl.py"
python $CTL launch
```

`launch` performs all of the following and exits non-zero on the first failure:

1. Runs `mvn -q -DskipTests package` (skip with `--skip-build` only when the jars are known current).
2. Records the commit, jar SHA-256 values, PIDs, ports, and run id in `.verify/<run_id>/state.json`.
3. Creates a fresh schema `order_hub_verify_<run_id>` and applies `sql/init.sql` with only the `CREATE DATABASE`/`USE` name rewritten. It refuses to reuse an existing schema.
4. Starts an isolated RocketMQ nameserver/broker with small heaps and an isolated store, waits for broker registration, and pre-creates the order-events topic.
5. Starts `pricing-risk-service` on `18082`, waits for `/actuator/health` = `UP`, `components.db` = `UP`, and `Started PricingRiskApplication` in its log.
6. Starts `order-service` on `18080` with the unique topic/consumer group and direct RPC URL, waits for the same readiness signals plus `Started OrderServiceApplication`.
7. Waits for the RocketMQ consumer heartbeat for this run's group, so the first order's `ORDER_CREATED` event is not skipped by `CONSUME_FROM_LAST_OFFSET`.
8. Writes `.verify-evidence/<run_id>/launch/launch.json` with the readiness evidence. Run `doctor` next as the independent gate.

Useful options:

```powershell
python $CTL launch --run-id my_ticket_123       # reproducible run id
python $CTL launch --no-mq                      # MQ unavailable; order-events feature is then NOT verified
python $CTL launch --skip-build                 # only for a known-current jar; doctor re-checks freshness
```

Environment overrides: `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD` (defaults `127.0.0.1:3306`, `root`, `123456`), and `ROCKETMQ_HOME`. Use `--run-id` to choose a run id.

Artifacts and logs:

- State/PIDs/scratch: `.verify/<run_id>/`
- Service logs: `.verify/<run_id>/logs/order-service.log`, `.verify/<run_id>/logs/pricing-risk-service.log`
- RocketMQ logs: `.verify/<run_id>/rocketmq/home/logs/rocketmqlogs/{namesrv,broker}.log`
- Evidence: `.verify-evidence/<run_id>/launch/`

**True readiness is not "port open."** A launch is ready only when health, DB, startup log, and (when MQ is enabled) the consumer heartbeat all pass. `launch` already enforces this.

If a launch fails, the script attempts cleanup and keeps `.verify/<run_id>/` for diagnosis. Read the failure, fix the cause, then run `cleanup` before retrying.

---

## Doctor

Run this at the start of every session and whenever a result looks wrong:

```powershell
python $CTL doctor
```

It is read-only and writes `.verify-evidence/<run_id>/doctor.json`. Exit code `0` means all checks passed. It validates:

1. Run phase is still `running`.
2. Current git HEAD equals the commit recorded at launch.
3. Both jar SHA-256 values still match the launched jars.
4. No `src/main` file is newer than the launched jars (stale-build guard).
5. Every recorded PID is alive and its command line matches this run's jar/port.
6. Every recorded port is owned by the expected PID.
7. `order-service` health is `UP` and its `db` component is `UP`.
8. `pricing-risk-service` health is `UP`.
9. The isolated schema still has the required seed rows (`SKU-1001`, seed orders, coupons).
10. RocketMQ broker is registered with the isolated nameserver (when MQ is enabled).
11. The order-service consumer group has a live heartbeat (when MQ is enabled).
12. An authenticated `GET /api/v1/orders?page=1&size=1` succeeds as `buyer-1`.

If a check fails, do not drive the feature. Run `cleanup`, fix the reported cause, and `launch` again.

---

## Drive

All feature recipes live in [`features/`](features/README.md). Read the index first. The commands below are the primitives those recipes use.

Set the helper path once per shell:

```powershell
$CTL = ".opencode/skills/verify-order-hub/scripts/verify-ctl.py"
```

### Authenticated request

```powershell
python $CTL req --user verify_buyer --expect-status 201 `
  -H "Idempotency-Key: verify-happy-{run_id}" `
  --save create-order/create.json `
  POST /api/v1/orders `
  --field sku=SKU-1001 --field quantity=1 --field couponCode=SAVE20
```

- `--save` is relative to `.verify-evidence/<current run>/` unless it is absolute or starts with `.verify-evidence`.
- `{run_id}`, `{order_no}`, `{sku}`, `{user}`, and `{db}` are substituted from the run state. Quote any argument containing braces in PowerShell.
- Creating an order records `data.orderNo` as `{order_no}`; creating a product records `data.sku` as `{sku}`.
- `--expect-status` turns a status mismatch into exit code `1` while still saving the transcript.
- Use `--field name=value` instead of a raw JSON body on PowerShell. It avoids the Win32 argument-quoting trap. Values are typed: integers/numbers/booleans/`null` are converted; everything else is a string.
- `--service pricing` targets `18082` and sends no auth header by default.
- `--no-auth` proves unauthenticated rejection.

### Read-back and database side effects

```powershell
python $CTL req --user verify_buyer --expect-status 200 --save create-order/readback.json GET "/api/v1/orders/{order_no}"

python $CTL db-query "SELECT order_no, status FROM t_order WHERE order_no='{order_no}'; SELECT sku, stock FROM t_product WHERE sku='SKU-1001'; SELECT code, remaining_count FROM t_coupon WHERE code='SAVE20';" --save create-order/db-check.txt
```

`db-query` runs against the run's schema only. Treat it as read-only: feature recipes use `SELECT` only.

### Event audit (MQ)

```powershell
python $CTL wait-event --event-type ORDER_CREATED --timeout 20 --save order-events/created.json
```

`wait-event` polls `GET /api/v1/orders/{order_no}/events` until the requested event type appears or the timeout expires. It exits `1` on timeout and saves the final transcript.

### Logs

```powershell
python $CTL logs --app order --tail 120 --check-clean --save create-order/app-log-clean.txt
```

`--app` is `order`, `pricing`, `broker`, or `namesrv`. `--check-clean` fails on `ERROR`, `Exception`, or `Caused by:` lines in the selected slice.

### Utility

```powershell
python $CTL run-id
python $CTL status
python $CTL json-get create-order/create.json response.body.data.orderNo
```

---

## Evidence

Every proof artifact goes under `.verify-evidence/<run_id>/`. A mutation is only verified when all four exist:

1. **Action + response transcript** from `req --save`, including method, URL, redacted headers, request body, status, response body, and timing.
2. **Read-back** through a user-facing `GET` (order detail, product detail, list, or event list).
3. **Database side-effect proof** through `db-query --save` (order row, stock value, coupon count, event log row).
4. **Clean log slice** from `logs --check-clean --save`.

MQ-backed behavior additionally requires a `wait-event` transcript and a `t_order_event_log` row check. An HTTP `201` alone never proves event delivery: the producer catches broker failures and still returns success.

Additional rules:

- Exercise the real caller path. Never call internal setters, test-only endpoints, or mutate the database to fake a result.
- Capture both the action and the resulting state, not just the final status code.
- Verify side effects: committed rows, deducted/restored stock, coupon count changes, event-log rows, and the absence of server `ERROR` stack traces.
- Mocks are not allowed inside this demo. The only external boundary is the simulated payment transition (no real payment gateway).
- If a journey is unreachable, report the exact command and unmet precondition (for example, `RocketMQ is not installed; launched with --no-mq`) in `Gotchas` and in the run summary. Never claim it was verified through another endpoint or a unit test.
- If you use `--no-mq`, the order-events feature is **skipped**, not verified; the API still returns `201` for orders.
- **每次运行必须生成中文验收报告（`REPORT.md`）并同步更新模块总览台账（`REGISTRY.md`）**：完成 `cleanup` 后，必须严格参照 [`references/report-template.md`](references/report-template.md) 生成 `.verify-evidence/<run_id>/REPORT.md`，并参照 [`references/registry-template.md`](references/registry-template.md) 同步更新本目录下的 [`REGISTRY.md`](REGISTRY.md)（刷新对应模块的最新实测状态/时间/Commit/Run ID，并在历史执行记录表顶部追加本次运行）。

---

## Cleanup

```powershell
python $CTL cleanup
```

Cleanup:

- Stops **only** the PIDs recorded in `.verify/<run_id>/state.json`, after checking each command line is this run's jar or RocketMQ entry point.
- Uses `taskkill /PID <pid> /T` (Windows) or `SIGTERM` then `SIGKILL` (POSIX). It never kills by process name, so IntelliJ, Maven daemons, and other JVMs are untouched.
- Waits for all four ports to close.
- Drops only `order_hub_verify_<run_id>` (guarded by a name regex and the `createdByRun` flag).
- Removes `.verify/<run_id>/` scratch state, including the generated MySQL credentials file.
- Writes `.verify-evidence/<run_id>/cleanup.json` **before** deleting scratch state.

Options: `--keep-db` leaves the schema for inspection; `--keep-state` leaves PIDs/logs for debugging. Both still write `cleanup.json`.

After cleanup, confirm `.verify-evidence/<run_id>/` still exists and no verification port is listening. If cleanup reports `INCOMPLETE`, inspect `cleanup.json`; do not start a second run until the reported PID/port is resolved.

---

## Helpers

`scripts/verify-ctl.py` is the only helper. It requires Python 3.8+ and the standard library; it does not need `requests`, `jq`, Docker, or bash.

| Command | Purpose | Exit codes |
| --- | --- | --- |
| `launch` | build + isolated MySQL/MQ + both services + readiness | `0` ready, `1` launch/readiness failure (cleanup attempted) |
| `doctor` | read-only readiness/isolation checks | `0` all pass, `1` any check fails |
| `login <user>` | record the default demo user for `req` | `0` |
| `req` | HTTP action + evidence transcript | `0` HTTP response received and, when `--expect-status` is set, matched; `1` network error or status mismatch |
| `wait-event` | poll order events until a type appears | `0` found, `1` timeout |
| `db-query` | SQL against the run schema | `0` SQL succeeded, `1` SQL/connection failure |
| `logs` | log slice, optional clean check | `0` read/clean, `1` clean check failed |
| `json-get` | read a dotted path from a captured JSON file | `0` found, `1` missing |
| `run-id` | print the active run id | `0` |
| `status` | show recorded PIDs/ports without checks | `0` |
| `cleanup` | stop this run's PIDs, drop schema, keep evidence | `0` complete, `1` incomplete |

`req` accepts `--user`, `--service order|pricing`, `--no-auth`, `-H/--header`, `--field/-F`, `--save`, `--expect-status`, and `--timeout`. Secrets (`Authorization`, `X-User-Id`, `Cookie`, datasource password) are redacted from transcripts and startup log lines.

---

## Feature map

Start at [`features/README.md`](features/README.md).

- [Create an order](features/create-order.md) — happy path, idempotency, risk/coupon/stock/quantity/off-sale rejections, auth.
- [Query orders](features/query-orders.md) — pagination, status filter, empty state, cross-user isolation, not found.
- [Order lifecycle](features/order-lifecycle.md) — pay/cancel transitions, stock restore, coupon release, invalid transitions.
- [Product inventory](features/product-inventory.md) — list/detail/create/duplicate/stock adjustment/validation.
- [Order event audit](features/order-events.md) — RocketMQ `ORDER_CREATED`/`ORDER_PAID`/`ORDER_CANCELLED` rows and user-scoped event queries.

Auxiliary endpoint not covered by a dedicated recipe: `GET /api/v1/system/config` exposes the resolved risk rules, MQ topic, and RPC mode (`direct-url` under `verify`). Drive it with `python $CTL req --no-auth --expect-status 200 --save system/config.json GET /api/v1/system/config`. Use it when diagnosing configuration, not as a substitute for a feature proof.

---

## Gotchas

- **PowerShell quoting.** Wrap arguments containing `{...}`, `?`, `&`, or spaces in double quotes. Unquoted `--field sku=VERIFY-{run_id}` can make PowerShell treat braces as a script block. Prefer `--field` over raw JSON.
- **Never reuse an idempotency key across runs.** Keys are unique per `(user_id, idempotency_key)` in the run schema. Every recipe embeds `{run_id}`.
- **Coupon consumption happens before local stock deduction.** On `INSUFFICIENT_STOCK`, the order service calls the pricing service to release the coupon. Always check the coupon count after a stock rejection; a compensation failure is a real defect.
- **Risk runs after quantity and product checks.** `quantity=21` returns `QUANTITY_LIMIT_EXCEEDED` without an RPC call; `quantity=11` of `SKU-1001` passes the quantity rule but is rejected by the `500000`-cent risk limit with `RISK_REJECTED`.
- **Seed orders belong to `buyer-1`, not `verify_buyer`.** Query recipes that use `ORD-SEED-0001/0002` must authenticate as `buyer-1`.
- **The event consumer starts at the end of a new topic.** Launch pre-creates the topic and waits for the consumer heartbeat; if you bypass launch, the first event can be missed.
- **MQ publish failures are swallowed.** The API can return `201` while the broker is down. Only `wait-event` + `t_order_event_log` proves delivery.
- **`INSUFFICIENT_STOCK` from stock adjustment is `409`, not `400`.** The same error code is used by order creation and `PUT /api/v1/products/{sku}/stock` with a too-negative delta.
- **Product endpoints are unauthenticated.** `--no-auth` is correct for products; adding a token is harmless but does not prove authorization.
- **A fresh launch is required per feature run.** Feature files assume baseline stock/coupon/order counts. If you drive several features on one run, assert deltas from the state captured immediately before each step instead of the baseline numbers.
- **Do not use the developer profiles or ports.** `8081`/`8082` are the services' default ports and can collide with an IDE run; the local Nacos console uses `8080`. This skill always uses `18080`/`18082` and isolated MQ ports.
- **RocketMQ 5.5.0 is launched directly with small heaps.** If `ROCKETMQ_HOME` is not set, the helper searches `D:/CodeEnvironment/rocketmq-*`, `C:/CodeEnvironment/rocketmq-*`, `/opt/rocketmq*`, and the home directory.
- **Ports must be free.** `18080`, `18082`, `19876`, and `20911` must not be owned by another process. If launch fails on a bind error, stop the unrelated owner or pass alternate `--order-port`, `--pricing-port`, `--namesrv-port`, and `--broker-port` values.
- **Shared Nacos must be reachable at startup.** The optional config import and Nacos health indicators expect `127.0.0.1:8848`. Registration remains disabled, so no dev traffic is routed to this run. If Nacos is down, start it or point `NACOS_SERVER_ADDR` at a reachable instance before launching.

---

## Known boundaries / not verified here

- Shared Nacos is read-only in this run. Dynamic config changes and service-discovery load balancing are **not** verified; the RPC path uses a direct URL. `/api/v1/system/config` reports the resolved mode.
- The local RocketMQ is a single isolated broker (no HA, no ACL, no production persistence tuning). Broker failover and message replay under production topology are out of scope.
- MySQL is the developer's shared local 8.0.11 server; each run gets its own schema. The repo has no Flyway/Liquibase migrations, so `sql/init.sql` is the schema source. Other SQL dialects are unverified.
- Authentication is the demo header scheme (`Bearer demo-token-<userId>` or `X-User-Id`), not a real JWT/OAuth flow.
- Payment is a simulated status transition (`PENDING_PAYMENT` → `PAID`); no external payment gateway is called.
- When launched with `--no-mq`, all order/event behavior except audit rows is verifiable; the order-events feature must be reported as skipped.
- The helper has POSIX branches (`SIGTERM`/`SIGKILL`, `lsof`/`ss`, `bash`-friendly paths), but this checkout was proven only on Windows 11 + PowerShell. Treat the POSIX branch as untested until it is exercised on that platform.

---

## Proven run

- Date: 2026-11-29 (Asia/Shanghai)
- Commit: `73daeec`
- Environment: Windows 11, Java 21.0.5, Maven 3.6.3, MySQL 8.0.11, RocketMQ 5.5.0, Nacos (local, read-only)
- Build path exercised: `mvn -q -DskipTests package` succeeded; an earlier launch also correctly refused a run whose consumer had not registered before the topic pre-create fix.
- Final end-to-end run: `proof3`.
- Doctor: all checks passed, including PID/port ownership, jar hashes, build freshness, DB seed, MQ broker, MQ consumer heartbeat, and auth.
- Driven feature: **create-order** — unauthenticated `401`, happy `201` with `SAVE20` (`47900` cents), idempotent retry returned the same `orderNo`, stock `50 → 49`, coupon `100 → 99`, `ORDER_CREATED` consumed into `t_order_event_log`, and the order log slice had no `ERROR`/`Exception`. Evidence: `.verify-evidence/proof3/`.
- Cleanup: all four PIDs stopped, all four ports closed, schema `order_hub_verify_proof3` dropped, evidence retained at `.verify-evidence/proof3/`.
- MQ-disabled path: `launch --no-mq` + `doctor` (MQ checks skipped) + `cleanup` passed; only the order/pricing ports were checked and the isolated schema was dropped.

---

## Maintenance

Commit `.opencode/skills/verify-order-hub/` with the change. `.verify/` and `.verify-evidence/` are already in `.gitignore`; keep them ignored.

When routes, DTOs, seed data, error codes, ports, or MQ behavior change, run `maintain-verification-skill` (`/maintain-verification-skill`) to re-audit this skill and its feature map before relying on it again.
