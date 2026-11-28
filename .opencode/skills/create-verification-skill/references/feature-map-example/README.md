# Order Service verification map

This directory is the maintained source for verifying the caller-facing behavior of `order-service` (Spring Boot REST API). Read this index before driving the service, then follow the matching feature file as the recipe.

## Baseline preconditions

- Build and launch `order-service` on isolated port `18081` with profile `verify` (`--spring.profiles.active=verify --server.port=18081`).
- Start disposable MySQL and Redis containers under Compose project `verify-order-$RUN_ID` with Flyway migrations applied and baseline seed data (`SKU-1001` with stock `50`, test user `verify_buyer`).
- Disable service registry registration (`--spring.cloud.nacos.discovery.register-enabled=false`) so shared dev traffic never routes to this JVM.
- Run `./.opencode/skills/verify-order-service/scripts/verify-ctl.sh doctor` and confirm PID, port `18081`, `/actuator/health` = `UP`, commit SHA match, and valid buyer token.
- Never drive a JVM or database that was not started by this verification run.

## Driving conventions

- Start every recipe from the baseline state unless its preconditions say otherwise.
- Treat every command and JSON path as literal. Keep headers, paths, and flags unchanged.
- Send API requests through `verify-ctl.sh req` so requests, responses, and timestamps are captured consistently (with `Authorization` headers redacted).
- Query database side effects read-only through `verify-ctl.sh db-query`.
- Clean up created test orders or tear down the disposable Compose project after the run. Never remove `.verify-evidence/$RUN_ID/` during cleanup.

## Proof and skip reporting

- Capture both the request/action and the resulting state, not only an HTTP status code.
- Mutation proof requires three checks: the mutation response, a read-back `GET` response, and a read-only database check of committed side effects (plus clean application log slice with no `ERROR`).
- Record the feature ID, run ID, and entry point with every artifact under `.verify-evidence/$RUN_ID/<feature>/`.
- Report an unreachable path with the attempted command and the unmet precondition (e.g., missing external payment gateway sandbox credentials).
- Never report a skipped entry point as verified through a different endpoint or unit test.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the caller-visible behavior. It then uses exactly four H2 sections in this order:

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every caller-facing entry point (HTTP endpoint, MQ topic, or CLI).
3. `Driving it with <harness>` starts with `Preconditions:` and uses labeled bullets pairing each action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

Keep internal implementation details (Java class names, Service/Mapper methods) out of the map. Name only external paths, stable fields, required state, commands, and observable proof.

## Features

- [Create an order](./create-order.md) covers authenticated order creation, stock deduction, validation rejection, idempotency, and persistence proof.
- [Query orders](./query-orders.md) covers paginated order listing, status filtering, empty states, and cross-user isolation.
