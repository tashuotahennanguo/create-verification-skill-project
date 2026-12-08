# 验收与提交评审单（CR Review）：商品安全库存 + 待支付订单超时失效 + 批量超时关单

> **能否提交**：`🟡 确认下方 4 条代码建议、1 条规范例外与上线顺序后可提交`（无 P0/P1 阻断）
> **评审与门禁**：第 `1` 轮收敛（`P0:0 / P1:0 / P2:4`）｜ 编译与回归：`mvn test-compile` 通过，存量回归 `59/59` 全绿 ｜ 规模：`14` 个生产文件（`+179 / -8`）
> **上线前置动作**：⚡ **先执行** `sql/migration_20261206_safety_stock_order_expiry.sql` 再发布应用；📣 通知前端/支付调用方识别新错误码 `409 ORDER_EXPIRED`

---

## 1. 做了什么（3 句话速览）

- 下单扣减与下单预览改为按 `stock - safety_stock` 计算可售量，后台人工调库 `adjustStock` 保持原语义（可击穿安全库存）。
- 新建待支付订单写入 `expires_at`（默认 +30 分钟），超时后支付返回 `409 ORDER_EXPIRED` 且近 24h 风控聚合自动释放额度；历史 `NULL` 订单兼容不受影响。
- 新增 `POST /api/v1/orders/close-expired?limit=50`（1..200），逐笔独立事务 CAS 关单回补库存，事务提交后幂等退券并发布 `ORDER_EXPIRED` 事件。

---

## 2. Spec / Design 验收核对（是否按约定实现）

> 逐条对照 `design.md` §2 已确认的 `AC-1..AC-10`，由 `java-reviewer` 实读源码核验（全部 `✅` 代表实现与设计一致）。

| 编号 | 预期行为与边界（来自 `design.md` §2） | 代码落点 | 验收结论 |
| :--- | :--- | :--- | :-: |
| `AC-1` | 下单走 `deductStockAboveSafety` 并落库 `expiresAt`；幂等查询完整带回 `expiresAt` | `OrderService#createOrder` · `OrderMapper.xml` | `✅ 符合` |
| `AC-2` | 建品 `safetyStock` 空落 0 / 传值落值；`adjustStock` 仍走 `deductStock` 不受安全库存限制 | `ProductService#createProduct / adjustStock` | `✅ 符合` |
| `AC-3` | 历史 `expiresAt=null` 与未超时待支付单均可通过新条件更新支付并发布 `ORDER_PAID` | `OrderService#payOrder` · `OrderMapper.xml` | `✅ 符合` |
| `AC-4` | 已超时支付抛 `409 ORDER_EXPIRED`、非待支付抛 `INVALID_ORDER_STATUS`，失败零写库零事件 | `OrderService#payOrder` | `✅ 符合` |
| `AC-5` | `previewOrder` 按 `stock - safetyStock` 拦截，超可售量直接抛 `409` 且不调风控/算价 RPC | `OrderService#previewOrder` | `✅ 符合` |
| `AC-6` | `safetyStock < 0` 与 `close-expired` 的 `limit` 越界（`0`/`201`）抛 `400 PARAM_INVALID` 且零扫描 | `CreateProductRequest` · `OrderService#closeExpiredOrders` | `✅ 符合` |
| `AC-7` | 近 24h 风控聚合在 SQL 内排除已过期待支付单，保留已支付、未超时及 `NULL` 待支付单 | `OrderService#recentValidAmount` · `OrderMapper.xml` | `✅ 符合` |
| `AC-8` | 已核销券但 `deductStockAboveSafety` 返回 0 时，按同一 `orderNo` 幂等退券且不插订单 | `OrderService#createOrder` | `✅ 符合` |
| `AC-9` | 批量关单仅 CAS 命中项回补库存，提交后退券/发 `ORDER_EXPIRED`（时间线「订单超时关闭」）；未命中零副作用 | `ExpiredOrderCloser#closeOne` · `OrderService#summarize` | `✅ 符合` |
| `AC-10` | 单笔 `closeOne` 异常被捕获隔离不中断整批；弱依赖退券/MQ 失败仅记日志不回滚已关单事务 | `OrderService#closeExpiredOrders` | `✅ 符合` |

- **改动边界核对**：`design.md` / `ai/spec.md` 未改动 ｜ `pom.xml` 无新增依赖 ｜ 无任务范围外越界修改。

---

## 3. 检出问题与项目规范核查（重点关注）

### 3.1 代码问题与评审建议（无 P0/P1 阻断，4 条值得确认的 P2 风险/优化）
| 级别 | 规则/来源 | 位置 | 问题描述与实际影响 | 建议做法 |
| :--- | :--- | :--- | :--- | :--- |
| `P2` | `[RULE-SEC-01]` | `OrderController.java:L48` | `close-expired` 挂在用户态前缀 `/api/v1/orders/**`，任意登录用户均可触发全站批量关单（`D-6` 接受 demo 语义，但生产化存在越权面） | 确认仅作内网/demo 备案，或迁至内部路径并补充管理员角色/白名单校验 |
| `P2` | `PITFALL-CONC-05` | `OrderService.java:L290` | 逐笔同步退券 Feign 未配置显式短超时（默认读超时 60s），下游抖动且 `limit=200` 时可能长时间占满请求线程 | 确认暂缓，或为该 Feign 客户端补短 connect/read 超时（如 1s/3s） |
| `P2` | `PITFALL-TX-02` | `ExpiredOrderCloser.java:L22` | `closeOne` 使用默认 `REQUIRED`，逐笔独立提交隐式依赖调用方无事务，后续若被事务方法复用将破坏单笔失败隔离 | 建议显式改为 `@Transactional(propagation = REQUIRES_NEW, rollbackFor = Exception.class)` |
| `P2` | `DEFENSIVE-CFG` | `OrderService.java:L149` | `auto-cancel-minutes <= 0` 缺少校验，线上配置误填会导致所有新订单创建瞬间即过期且无明显告警 | 建议在配置属性加 `@Positive` 或启动校验 |

### 3.2 项目约定与规范核查（`CONSTITUTION.md` / `RULE.md` / `AGENTS.md`）
> 已核对 `CONSTITUTION.md`、`RULE.md`、`AGENTS.md` 全部适用条款（事务 `RULE-TX-01`、禁用 Fastjson `RULE-JSON-01`、参数化 SQL、金额/时间类型、五方字段一致等均合规），**检出以下 1 项规范例外与 1 项轻微文档不同步**：

| 规范编号与来源 | 级别 | 状态 | 位置 | 不符合/例外说明与处理建议 |
| :--- | :-: | :-: | :--- | :--- |
| `[RULE-SEC-01] (RULE.md)` | `P1` | `⚠️ 设计例外` | `OrderController.java:L48` | 规范要求用户态接口须校验当前用户归属权，但 `close-expired` 为全站批量写入口；因 `design.md` `D-6` 已提前拍板接受 demo 语义故未打回，上线前请确认是否加内网隔离或管理员鉴权 |
| `DDL 注释同步 (CONSTITUTION)` | `P2` | `⚠️ 轻微遗漏` | `sql/init.sql` | `t_order_event_log.event_type` 列注释未同步补写新增的 `ORDER_EXPIRED` 事件类型，不影响运行，可顺手补齐 |

---

## 4. 编码期隐式拍板、存量影响与上线提醒

### 4.1 编码期隐式拍板（1 条影响运行行为）
| 编号 | 位置 | AI 实际做法与理由 | 备选方案 |
| :--- | :--- | :--- | :--- |
| `ID-8` | `OrderService.java:L284` | `closeExpiredOrders` 用 `catch (Exception)` 吞掉单笔异常并打 error 日志，留待下轮扫描幂等重试（确保单笔异常不中断整批） | 遇异常立即中止整批并上抛（告警直接，但阻塞后续关单） |

### 4.2 存量影响与上线 / 验证清单
- **上线必做**：先在目标库执行 `sql/migration_20261206_safety_stock_order_expiry.sql`（新列带默认值/可空，无需刷历史数据），再发布应用。
- **存量调用方影响**：`OrderController#payOrder` 对已超时订单将返回新错误码 `409 ORDER_EXPIRED`，请确认前端/支付调用方已适配文案；历史 `expires_at IS NULL` 老单、`ProductService#adjustStock` 人工调库均不受影响。
- **待验证项**：真实 MySQL DDL 迁移、Spring 代理下逐笔事务提交时序、支付与关单并发竞态均留待 `/verify` 端到端实测；本需求涉及库存/状态机/并发补偿，**强烈建议 CR 定稿后运行 `/gen-tests` 补齐单测并用 JaCoCo 增量覆盖率兜底**。

---

<details>
<summary>展开查看：变更文件清单（14 个生产文件）</summary>

- `[MODIFIED]` `order-common/src/main/java/com/company/common/api/ErrorCode.java` (`+1/-0`) — 新增 `ORDER_EXPIRED (409)`
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/controller/OrderController.java` (`+5/-0`) — 新增 `POST /close-expired`
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/dto/CreateProductRequest.java` (`+3/-0`) — 新增可选 `safetyStock (@Min(0))`
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/entity/Order.java` (`+1/-0`) — 新增 `expiresAt`
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/entity/Product.java` (`+1/-0`) — 新增 `safetyStock`
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/mapper/OrderMapper.java` (`+12/-1`) — 支付条件更新、3 参风控聚合、超时扫描与 CAS 关单
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/mapper/ProductMapper.java` (`+2/-0`) — 新增 `deductStockAboveSafety`
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/service/OrderService.java` (`+46/-4`) — 安全库存下单/预览、写过期时间、条件支付、批量关单与时间线文案
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/service/ProductService.java` (`+2/-0`) — 建品落库 `safetyStock`（`adjustStock` 保持不变）
- `[ADDED]` `order-service/src/main/java/com/company/orderhub/service/ExpiredOrderCloser.java` (`+31/-0`) — 单笔独立事务 CAS 关单 + 回补库存
- `[MODIFIED]` `order-service/src/main/resources/mapper/OrderMapper.xml` (`+34/-2`) — 幂等查询补 `expires_at` 及新增/修改 4 段 SQL
- `[MODIFIED]` `order-service/src/main/resources/mapper/ProductMapper.xml` (`+8/-0`) — `stock - safety_stock >= #{quantity}` 条件扣减 SQL
- `[MODIFIED]` `sql/init.sql` (`+4/-1`) — 同步新列与复合索引 `idx_order_status_expires`
- `[ADDED]` `sql/migration_20261206_safety_stock_order_expiry.sql` (`+13/-0`) — 存量库增量迁移脚本

</details>
