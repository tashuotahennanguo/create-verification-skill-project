# 订单服务（order-service）验证功能地图

本目录维护 `order-service`（Spring Boot REST API）对外调用方可见行为的端到端验证配方。驱动服务前请先阅读本索引，再按具体功能文件执行。

## 基线前提条件

- 在独立端口 `18081` 上以 `verify` Profile 构建并启动 `order-service`（`--spring.profiles.active=verify --server.port=18081`）。
- 使用本次运行唯一项目名 `verify-order-$RUN_ID` 启动隔离的 MySQL 与 Redis，完成 Flyway 迁移与基线种子数据初始化（例如 `SKU-1001` 库存 `50`、测试账号 `verify_buyer` 所属组织 `ORG_A`、`verify_buyer_2` 所属组织 `ORG_B`）。
- 禁用注册中心注册（`--spring.cloud.nacos.discovery.register-enabled=false`），防止共享开发/测试环境流量路由到本机验证 JVM。
- 如用户要求测试指定账号与指定组织，在驱动业务前先确认并加载对应身份档案（凭据仅存放在已加入 `.gitignore` 的 `.verify/identities.env` 中）。
- 执行 `./.opencode/skills/verify-order-service/scripts/verify-ctl.py doctor`，确认 PID、端口 `18081`、`/actuator/health` 为 `UP`、代码版本一致以及当前登录身份/组织有效。
- 严禁驱动非本次验证运行启动的 JVM 或数据库（除非用户明确指定本地 IDEA 附着模式）。

## 驱动约定

- 除非配方前提另有说明，每条配方都应从干净基线状态开始。
- 严格照字面执行每个命令与 JSON 路径，不要随意改动请求头、路径与参数。
- 统一通过 `verify-ctl.py req` 发送 HTTP 请求，确保请求、响应与耗时一致落盘，并自动对 `Authorization` 等敏感信息脱敏。
- 统一通过 `verify-ctl.py db-query` 对数据库副作用进行只读查询。
- 验证完成后清理临时测试数据或回收本次隔离资源，**绝不删除 `.verify-evidence/$RUN_ID/`**。

## 证据留存、中文验收报告与跳过汇报规则

- 必须同时采集请求动作与结果状态，不能仅凭 HTTP 状态码判定通过。
- 写操作（增/删/改）必须完成四重取证：写操作响应、读回 `GET` 响应、只读数据库副作用核对，以及对应时间窗口内无 `ERROR` 的应用日志切片。
- 所有原始证据按 `.verify-evidence/$RUN_ID/<feature>/` 归档，并记录 `runId`、功能 ID 与接口入口。
- 每次验证结束（清理完成后）必须严格参照 `../references/report-template.md` 生成面向人类阅读的中文验收报告 `.verify-evidence/$RUN_ID/REPORT.md`，包含总体结论、基本信息与隔离环境表、启动与体检结果表、功能与用例明细表（附原始证据相对链接）、清理收尾状态及说明/风险提示。
- 若某条路径因前提不满足无法触达（例如缺少外部支付网关沙箱凭据），必须如实记录已尝试的命令和缺失前提，绝不能用其他接口或单元测试冒充已验证。

## 功能条目契约

每个功能文件以 H1 中文标题和一段调用方视角的功能简介开头，随后**严格按顺序包含四个中文二级标题**：

1. `## 子功能`：用简短 ID 与一句话列出覆盖的每项行为。
2. `## 调用入口（用户/调用方视角）`：列出每个外部入口（HTTP 接口、MQ Topic 或 CLI 命令）。
3. `## 使用 <工具名> 驱动验证`：以 `前提条件：` 开头，随后用带标签的列表项逐条配对给出动作、精确命令与可观测结果。
4. `## 注意事项与避坑点`：列出容易导致验证踩坑或误判的陷阱。

文档中不要写入内部代码实现细节（Java 类名、Service/Mapper 方法名），只描述外部接口路径、稳定字段、所需状态、执行命令与可观测证据。

## 功能索引

- [创建订单](./create-order.md)：覆盖认证下单、原子扣减库存、幂等重试、参数/库存校验拒绝及落库与日志自证。
- [查询订单与越权隔离](./query-orders.md)：覆盖分页查询、状态筛选、空结果集以及跨用户/跨组织越权隔离验证。
