# Java / Spring Boot Verification Checklist

Read this reference when running `create-verification-skill` on a Java / Spring Boot repository. Use it to ground the generated `.opencode/skills/verify-<app>/SKILL.md` in Spring Boot realities.

## 1. Repo Interview (Spring Boot Specifics)

Inspect these files before asking the user anything:

- **Build & Runtime:** `pom.xml` (Maven / `./mvnw`) or `build.gradle*` (Gradle / `./gradlew`), Java version (`<java.version>` / `sourceCompatibility` / `.sdkmanrc`), multi-module layout (which module has `@SpringBootApplication`?).
- **Config & Profiles:** `src/main/resources/application*.yml` / `.properties`, `bootstrap.yml` (Spring Cloud / Nacos / Apollo / Consul), `docker-compose*.yml`, `.env.example`.
- **Surfaces:**
  - HTTP APIs: `@RestController`, `@RequestMapping`, OpenAPI/Swagger (`springdoc`, `springfox`, `openapi.yaml`).
  - RPC / Messaging / Jobs: `@KafkaListener`, `@RabbitListener`, `@RocketMQMessageListener`, `@Scheduled`, XXL-JOB handlers, `@DubboService`, `@GrpcService`.
  - Admin/Web UI: `src/main/resources/static`, `templates`, or sibling frontend repo.
- **Database & Seed Data:** Flyway (`db/migration/`), Liquibase (`db/changelog/`), `schema.sql` / `data.sql`, Testcontainers setup in `src/test/`.
- **Auth:** Spring Security (`SecurityFilterChain`), JWT/OAuth2/Sa-Token/Shiro, test users or token issuance endpoints, gateway headers (e.g., `X-User-Id`, `Authorization: Bearer ...`).
- **Observability:** `spring-boot-starter-actuator` (`/actuator/health`, `/actuator/info`, `management.server.port`), logging config (`logback-spring.xml`).

## 2. Launch & True Readiness

- **Avoid stale JARs:** Always build or compile before launching, or use `bootRun` / `spring-boot:run`. Prefer packaging once (`./mvnw -q -DskipTests package` or `./gradlew -q bootJar`) and launching `java -jar ...` with a dedicated PID file (`.verify/app.pid`) so process teardown is deterministic (Maven/Gradle wrapper child processes can hide the real JVM PID).
- **Port & Profile Isolation:** Never collide with a developer's default `8080`. Pass an explicit verification port (e.g., `--server.port=${VERIFY_PORT:-18080}`) and dedicated profile (e.g., `--spring.profiles.active=verify` or `local`), and redirect stdout/stderr to `.verify/app.log`.
- **True Readiness:** TCP port open is NOT ready. Wait until:
  1. `/actuator/health` returns HTTP 200 with `"status":"UP"` (and critical components like `db`/`redis` are `UP`), OR
  2. If Actuator is absent, a real read-only endpoint returns expected 2xx AND `Started <App>Application` appears in `.verify/app.log`, AND migrations/seed data have finished.

## 3. Environment Isolation & Shared-Infra Safety

Rank isolation options from safest to fallback:

1. **Fully isolated local stack (Best):** Dedicated Docker Compose project (`docker compose -p verify-<app>-<run_id> ...`) or Testcontainers / local isolated schema + Redis DB index (`--spring.data.redis.database=15`).
2. **Isolated DB schema / H2 fallback (Acceptable with disclosure):** If production uses MySQL/PostgreSQL and local verification falls back to H2, explicitly state in the handoff what SQL dialect/migration behavior remains unverified.
3. **Shared dev/test middleware (Nacos/MySQL/Redis/MQ):**
   - **Never** truncate tables, flush Redis, or drop schemas on a shared instance.
   - Use uniquely prefixed test data (e.g., `verify-<run_id>-...`) and clean up only records created by this run.
   - If the service registers into a shared registry (Nacos/Eureka/Consul), disable registration during local verification (e.g., `--spring.cloud.nacos.discovery.register-enabled=false`) so dev traffic is never routed to the verification JVM!

## 4. Doctor Check (Read-Only)

The generated `Doctor` section should verify all of the following in one fast read-only command/script:

1. PID in `.verify/app.pid` is alive and owns `VERIFY_PORT`.
2. `/actuator/health` (or health endpoint) reports `UP`.
3. Build identity matches the current workspace HEAD (check `/actuator/info` `git.commit.id.abbrev` if `git-commit-id-maven-plugin` is configured, or compare JAR mtime/hash recorded at Launch against `git rev-parse --short HEAD`).
4. Auth check succeeds (can obtain or validate a token for the verification user).

## 5. Evidence Standards for Spring Boot Services

"HTTP 200" or "unit tests passed (`@MockBean`)" is **not** end-to-end proof. Require:

- **Action + Response:** Full request method/path/payload (secrets redacted) and response status + JSON body saved under `.verify-evidence/<run_id>/<feature>/`.
- **Read-Back Confirmation:** For any create/update/delete endpoint, perform a subsequent user-facing `GET` (or list/search) to confirm persisted state.
- **Side-Effect Proof:** Where applicable, record a read-only check of the underlying DB row, Redis key, outbox/MQ message, or generated file.
- **Log Cleanliness:** Capture the slice of `.verify/app.log` written during the feature drive and verify no unexpected `ERROR` or unhandled exceptions occurred.

## 6. Safe Cleanup (JVM-Safe!)

- **NEVER** run `pkill -f java`, `killall java`, or `taskkill /IM java.exe` — developers run IntelliJ IDEA, Gradle/Maven daemons, and other Spring Boot services in JVMs.
- Kill **only** the exact PID stored in `.verify/app.pid` (graceful `SIGTERM` first, wait for shutdown hook, `SIGKILL` only on timeout; on Windows `Stop-Process -Id <pid>`).
- Tear down **only** containers started with the run's unique Compose project name (`-p verify-<app>-<run_id>`).
- Delete temporary scratch files (`.verify/app.pid`, temp seed rows), **never** `.verify-evidence/<run_id>/`. Verify artifacts still exist after cleanup.

## 7. Helper Script Conventions

When the project benefits from a helper CLI (`.opencode/skills/verify-<app>/scripts/verify-ctl.sh` or `verify-ctl.py`), prefer Python 3 or POSIX bash (avoid assuming OS-only tools if team members mix Windows and macOS/Linux) with:
- Composable subcommands: `launch`, `doctor`, `login`, `req`, `db-check`, `cleanup`.
- Machine-readable JSON output + clear non-zero exit codes with actionable error messages.
- Automatic token caching and secret redaction in saved evidence files.
