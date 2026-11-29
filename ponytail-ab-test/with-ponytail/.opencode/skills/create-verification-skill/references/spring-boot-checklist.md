# Java / Spring Boot 验证实战清单

在对 Java / Spring Boot 仓库运行 `create-verification-skill` 时，请先完整阅读本参考文档，将生成的 `.opencode/skills/verify-<app>/SKILL.md`（全中文）严格落地到 Spring Boot 的真实工程细节中。

## 1. 仓库调研（Spring Boot 专项）

在向用户提问前，先自行检查以下文件与代码：

- **构建与运行时**：`pom.xml`（Maven / `./mvnw`）或 `build.gradle*`（Gradle / `./gradlew`）、Java 版本（`<java.version>` / `sourceCompatibility` / `.sdkmanrc`）、多模块结构（哪个模块包含 `@SpringBootApplication`？）。
- **配置与 Profile**：`src/main/resources/application*.yml` / `.properties`、`bootstrap.yml`（Spring Cloud / Nacos / Apollo / Consul）、`docker-compose*.yml`、`.env.example`，以及代码中的 `@Value`、`@ConfigurationProperties`。
- **外部调用面**：
  - HTTP 接口：`@RestController`、`@RequestMapping`、OpenAPI/Swagger（`springdoc`、`springfox`、`openapi.yaml`）。
  - RPC / 消息 / 定时任务：`@KafkaListener`、`@RabbitListener`、`@RocketMQMessageListener`、`@Scheduled`、XXL-JOB 处理器、`@DubboService`、`@GrpcService`。
  - 管理端/Web 界面：`src/main/resources/static`、`templates` 或同级前端仓库。
- **数据库与种子数据**：Flyway（`db/migration/`）、Liquibase（`db/changelog/`）、`schema.sql` / `data.sql`、`src/test/` 中的 Testcontainers 配置。
- **认证与多组织权限**：Spring Security（`SecurityFilterChain`）、JWT / OAuth2 / Sa-Token / Shiro、标准账密登录接口（如 `/auth/login`）、切组织接口或租户上下文头（如 `X-Org-Id` / `X-Tenant-Id` / `X-User-Id` / `Authorization: Bearer ...`）、数据权限/租户字段（如 `org_id` / `tenant_id` / `dept_id` / `created_by`）。
- **可观测性**：`spring-boot-starter-actuator`（`/actuator/health`、`/actuator/info`、`management.server.port`）、日志配置（`logback-spring.xml`）。

## 2. 指定账号与组织认证前置确认

在生成认证脚本与开始业务实测前，必须主动向用户确认：

1. **是否需要单独测试标准账密登录接口下的某个指定账号及某个指定组织？**
   - 若需要：约定多身份档案（如 `ORG_A_ADMIN`、`ORG_A_MEMBER`、`ORG_B_ADMIN`），将真实账号、密码、组织 ID 或临时 Token 统一存放在已加入 `.gitignore` 的本地文件（如 `.verify/identities.env`），**绝不将真实密码或生产凭据写入 Git 追踪的文件中**。
   - 在 `verify-ctl` 中封装 `login <profile>` 子命令，支持登录、切换组织、缓存 Token，并在 `Doctor` 中通过 `/me` 或当前用户信息接口校验 Token 有效且绑定到了预期的账号与组织。
   - 若登录存在图形验证码 / 短信 / 企业 SSO 无法自动化，则支持读取本地 `.verify/tokens/<profile>.token` 中的现成 Token。
2. **是否需要验证接口越权（跨组织 / 跨账号 / 垂直越权）？**
   - 建立确定性的数据归属真值：优先使用双账号现造对比数据（组织 A 造 `ID_A`、组织 B 造 `ID_B`），或通过只读 SQL 锚定归属，或由用户直接提供样本 ID；
   - 越权验证不仅检查返回 `403`/`404` 和列表不泄露，还必须查库确认目标组织的数据行未被修改。

## 3. 启动与真正就绪（Launch & True Readiness）

- **避免测到旧 JAR**：启动前必须重新编译/打包，或校验最新源码时间不晚于 JAR 构建时间。优先打包一次（`./mvnw -q -DskipTests package` 或 `./gradlew -q bootJar`）后通过 `java -jar ...` 启动，并将精确 JVM PID 写入 `.verify/app.pid`，确保清理时精准可控（Maven/Gradle 包装器子进程容易隐藏真实 JVM PID）。
  - *附注（本地 IDEA 附着模式）*：若用户明确要求不打 JAR、直接用本地 IntelliJ IDEA 启动服务，则 Launch 改为检测用户 IDEA 端口就绪、Doctor 对比源码修改时间与进程启动时间防测旧代码、日志读取 IDEA 配置的 `Save console output to file` 落盘文件，且 Cleanup **严禁杀掉 IDEA 启动的进程**，仅清理测试数据。
- **端口与 Profile 隔离**：严禁与开发者常用的 `8080` 冲突。显式传入独立验证端口（如 `--server.port=${VERIFY_PORT:-18080}`）和专用 Profile（如 `--spring.profiles.active=verify` 或 `local`），并将标准输出/错误重定向至 `.verify/app.log`。
- **真正就绪标准**：TCP 端口可连**不等于**服务就绪。必须等待满足以下条件之一：
  1. `/actuator/health` 返回 HTTP `200` 且 `"status":"UP"`（且 `db`、`redis` 等核心组件均为 `UP`）；或
  2. 若项目未引入 Actuator，需确认真实只读接口返回预期 `2xx`，且 `.verify/app.log` 中出现 `Started <App>Application`，且数据库迁移/种子数据已完成。

## 4. 环境隔离与共享中间件安全

按安全等级从高到低选择隔离方案：

1. **全隔离本地栈（最佳）**：使用带唯一项目名的 Docker Compose（`docker compose -p verify-<app>-<run_id> ...`）、Testcontainers，或本次运行专属临时库 + 独立 Redis DB 编号（`--spring.data.redis.database=15`）+ 独立 MQ Topic/消费组。
2. **隔离 Schema / H2 替代（可接受但必须披露）**：若生产使用 MySQL/PostgreSQL 而本地验证退回 H2，必须在验收报告中明确列出哪些 SQL 方言或迁移行为尚未在真实数据库上验证。
3. **共享开发/测试中间件（Nacos / MySQL / Redis / MQ）**：
   - **严禁**在共享实例上执行 `TRUNCATE`、`DROP` 或 `FLUSHDB`；
   - 所有写入数据必须带本次运行唯一前缀（如 `verify-<run_id>-...`），清理时只删除本次创建的记录；
   - **Nacos 注册与配置解耦**：若服务接入共享 Nacos/Eureka/Consul，验证启动时**必须禁用服务注册**（`--spring.cloud.nacos.discovery.register-enabled=false`），确保开发/测试环境流量绝不会路由到本机验证 JVM；若配置存放在 Nacos 中，允许继续从 Nacos 拉取配置并用命令行参数覆写隔离项（端口、数据源等），或按需使用本地脱敏配置文件并关闭 `nacos.config.enabled=false`。

## 5. 只读体检（Doctor）

生成的 **体检（Doctor）** 章节应通过一条快速的只读命令/脚本一次性检查以下内容：

1. `.verify/app.pid` 中记录的 PID 存活，且监听 `VERIFY_PORT` 的正是该 PID；
2. `/actuator/health`（或健康检查接口）报告 `UP`；
3. 运行中的构建产物与当前工作区一致（通过 `/actuator/info` 的 `git.commit.id.abbrev`，或比对启动时记录的 JAR 哈希/修改时间与最新源码时间）；
4. 认证与身份有效（能成功获取或验证指定测试账号及目标组织的 Token）。

## 6. Spring Boot 证据留存与中文验收报告标准

仅看到“HTTP 200”或“单元测试通过（`@MockBean`）”**不算**端到端自证。必须同时具备原始证据与人类可读中文报告：

- **请求与响应原文**：保存完整请求方法、路径、请求体（敏感 Header/密码必须脱敏为 `<redacted>`）与响应状态码、响应体，落盘至 `.verify-evidence/<run_id>/<feature>/`；
- **读回接口确认（Read-Back）**：所有新增/修改/删除类接口，必须紧跟一次对外只读 `GET`（或列表/详情查询）确认状态已真实持久化；
- **底层副作用核对**：对涉及的数据库行记录、Redis 键、MQ 消费/审计记录或生成文件执行只读核对并保存输出；
- **日志洁净度检查**：截取本次功能执行时间窗口内的 `.verify/app.log`，确认无预期外 `ERROR` 或未捕获异常堆栈；
- **面向人类的中文验收报告与模块总览台账（必选）**：每次运行在完成清理后，必须严格参照 [`report-template.md`](report-template.md) 生成 `.verify-evidence/<run_id>/REPORT.md`，用 5 段式表格与要点清晰呈现：总体结论、基本信息与隔离环境一览、启动与体检结果、功能与用例明细表（含 DB/MQ/日志核对及原始证据相对链接）、清理收尾状态以及环境差异/风险提示；同时参照 [`registry-template.md`](registry-template.md) 更新 `.opencode/skills/verify-<app>/REGISTRY.md`（按模块汇总全部已建流程、最新实测状态、一键重跑口令与历史运行流水）。生成 `verify-<app>` 时须将 `report-template.md` 与 `registry-template.md` 一并复制到 `.opencode/skills/verify-<app>/references/`。

## 7. JVM 安全清理规范（Cleanup）

- **严禁**执行 `pkill -f java`、`killall java` 或 `taskkill /IM java.exe` —— 开发者本机通常同时运行着 IntelliJ IDEA、Gradle/Maven 守护进程及其他业务服务；
- **只允许**按 `.verify/app.pid` 中记录的精确 PID 停止验证进程（优先发送优雅停机信号等待关闭钩子，超时再强杀；Windows 使用 `Stop-Process -Id <pid>`）；
- **只允许**销毁本次运行唯一项目名拉起的容器（`-p verify-<app>-<run_id>`）或本次自建的临时数据库；
- 删除临时运行态文件（`.verify/app.pid`、临时测试数据），**严禁删除 `.verify-evidence/<run_id>/`**（包括其中的 `REPORT.md` 与全部原始证据），并在清理完成后复核其仍存在于磁盘上。

## 8. 辅助脚本约定（Helpers）

当项目适合封装统一控制脚本（`.opencode/skills/verify-<app>/scripts/verify-ctl.py` 或 `verify-ctl.sh`）时，优先使用 Python 3 或跨平台脚本（避免在 Windows 与 macOS/Linux 混用团队中依赖单一系统工具），建议具备：
- 可组合子命令：`launch`、`doctor`、`login`、`req`、`db-check`、`report`、`cleanup`；
- 机器可读的 JSON 输出 + 明确的退出码与中文可操作报错信息；
- 自动缓存 Token、自动对保存的证据文件做敏感信息脱敏（`Authorization`、密码、密钥等）。
