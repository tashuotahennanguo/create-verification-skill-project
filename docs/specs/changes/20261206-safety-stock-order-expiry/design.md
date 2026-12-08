# 技术方案：商品安全库存 + 待支付订单超时失效 + 批量超时关单

> **变更编号**：`20261206-safety-stock-order-expiry` ｜ **涉及模块**：`order-common` / `order-service` / `sql` ｜ **评审状态**：`待评审`

---

## 0. 一屏结论（TL;DR）

- **一句话方案**：`t_product` 增 `safety_stock`、`t_order` 增可空 `expires_at`；下单扣减与预览按 `stock - safety_stock` 判断可售量（新增独立扣减 SQL，人工调库 `deductStock` 语义原样保留）；创建待支付单写入 `now + autoCancelMinutes`；支付改为「未超时」SQL 条件更新并新增 `409 ORDER_EXPIRED`；近 24h 风控聚合排除已过期待支付单；新增 `POST /api/v1/orders/close-expired`，逐单独立事务 CAS 关单 + 事务外幂等退券/发事件。
- **需要你确认的事**：重点核对 **§1 行为变化清单（`B-1..B-7`）**、**§2 核心验证用例与边界（`AC-1..AC-10`）** 与 **§3 存量代码影响面与调用点**；已对齐/推荐落地的技术选型决策卡（`D-1..D-6`）收纳在文末折叠区供按需核查。

| 涉及模块 | 新增 / 修改文件 | 改表 / DDL | 改对外接口 | 改 RPC / MQ 契约 | 风险等级 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `sql` | 改 1 / 新 1 | `t_product.safety_stock`、`t_order.expires_at` + 1 索引 | 无 | 无 | 中（先迁移后发布） |
| `order-common` | 改 1 | 无 | 新增错误码 `ORDER_EXPIRED` | 无 | 低 |
| `order-service` | 新 1 / 改 9 | 读写新列 | 新增 `POST /api/v1/orders/close-expired` | 新增事件类型 `ORDER_EXPIRED`（payload 结构不变） | 高（支付/关单并发与补偿） |

## 1. 行为变化清单（Before → After）

| 编号 | 场景 | 改造前 | 改造后 | 影响对象 | 需确认 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `B-1` | 下单/预览可售库存口径 | `stock >= quantity` | `stock - safety_stock >= quantity`；存量商品默认 `safety_stock=0`，行为不变 | 存量商品（仅设置安全库存后生效） | `⚠️ 需确认` |
| `B-2` | 后台人工调库 `adjustStock` | 仅要求 `stock >= 扣减量` | **保持不变**：运营仍可把 `stock` 调减到低于 `safety_stock`（只要 `stock >= 0`） | 运营调库接口 | `已对齐` |
| `B-3` | 新建待支付订单 | 无过期概念 | 写入 `expires_at = now + 配置分钟数`（默认 30，取 `OrderHubProperties.rules.autoCancelMinutes`）；历史订单 `expires_at IS NULL` 永不自动超时 | 新订单 / 历史订单 | `⚠️ 需确认` |
| `B-4` | 支付已超时订单 | 只要 `PENDING_PAYMENT` 即可支付 | 返回 `409 ORDER_EXPIRED`，不产生任何状态变更/事件；`expires_at IS NULL` 订单仍可支付 | 全部支付调用方 | `⚠️ 需确认` |
| `B-5` | 近 24h 风控消费聚合 | 所有 `PENDING_PAYMENT/PAID` 全额计入 | 已超时的 `PENDING_PAYMENT` 不再计入（额度随之释放）；`expires_at IS NULL` 的待支付单与 `PAID` 仍计入 | 风控单日额度 | `⚠️ 需确认` |
| `B-6` | 超时关单 | 无入口 | 新增 `POST /api/v1/orders/close-expired?limit=50`（1..200），逐单 CAS 改为 `CANCELLED` + 回补库存 + 幂等退券 + 发 `ORDER_EXPIRED`；单笔失败不影响同批 | 运营/调度方 | `⚠️ 需确认` |
| `B-7` | 商品/订单响应 JSON | 无新字段 | 追加 `safetyStock` / `expiresAt`（纯增量，旧客户端可忽略）；时间线新增摘要「订单超时关闭」 | 旧客户端 | `已对齐` |

## 2. 核心验证用例与边界确认（前置审核，编码期不再生成单测）

> 将原编码期 Red→Green 用例与故障路径预演前置至此，由人工在编码前一次拍板；确认后直接由 `ai/spec.md` 继承，作为 `java-coder` 实现对照、`java-reviewer` 逻辑审计与后续 `/gen-tests`、`/verify` 验证基准。

| 用例编号 | 类别 | 前置条件与触发动作（Given / When） | 期望结果与无副作用约束（Then） | 关联决策 |
| :--- | :--- | :--- | :--- | :--- |
| `AC-1` | 正常主路径 | 在售商品 `stock=5, safetyStock=3`；调用 `createOrder(qty=2)`（默认 `autoCancelMinutes=30`） | 走 `deductStockAboveSafety`（不调 `deductStock`）；落库 `expiresAt ≈ now + 30min`；幂等查询可完整带回 `expiresAt` | `D-1, D-2, B-1, B-3` |
| `AC-2` | 正常主路径 | 建品传 `safetyStock=null` 与 `5`；随后对 `stock=5, safetyStock=5` 调用 `adjustStock(-5)` | 建品分别落库 `0` 与 `5`；人工调库走既有 `deductStock`（不校验安全库存），允许 `stock` 降至 `0` | `D-1, B-2, B-7` |
| `AC-3` | 正常主路径 | 历史订单 `expiresAt=null` 与未超时待支付单（`expiresAt=now+10min`）分别调用 `payOrder` | 均通过 `updateStatusToPaidIfNotExpired` 置为 `PAID` 并发布 `ORDER_PAID`（不再调用旧 `updateStatusIfMatch`） | `D-3, B-3, B-4` |
| `AC-4` | 权限/状态拦截 | 已超时待支付单（`expiresAt<=now`）调用 `payOrder`；非 `PENDING_PAYMENT`（如 `PAID`）调用 `payOrder` | 前者抛 `409 ORDER_EXPIRED`，后者抛 `409 INVALID_ORDER_STATUS`；两条失败路径均**零写库、不发事件**（仍先做归属权校验） | `D-3, B-4` |
| `AC-5` | 边界与输入校验 | 商品 `stock=5, safetyStock=3`：`previewOrder` 分别传 `qty=2`（边界通过）与 `qty=3`（超可售量）；另测 `safetyStock=null` 传 `qty=5` | `qty=2` 与 `null/5` 放行进入风控/算价；`qty=3` 直接抛 `409 INSUFFICIENT_STOCK`，**不触发风控/算价 RPC 与写操作** | `D-1, B-1` |
| `AC-6` | 边界与输入校验 | `createProduct` 传 `safetyStock=-1`；`close-expired` 传 `limit=0` 或 `limit=201` | 均抛 `400 PARAM_INVALID`；**不触发任何扫描或写操作** | `D-1, D-6` |
| `AC-7` | 正常主路径 | 用户近 24h 内同时存在已支付单、未超时待支付单、历史 `NULL` 待支付单与**已过期待支付单**；触发下单/预览风控聚合 | `sumRecentValidOrderAmountCents` 仅计入前 3 类，自动排除已过期待支付单，额度即时释放 | `D-4, B-5` |
| `AC-8` | 并发/故障补偿 | 下单已核销券 `SAVE20`，但 `deductStockAboveSafety` 返回 `0`（并发抢空或触及安全库存） | 抛 `409 INSUFFICIENT_STOCK`，按同一 `orderNo` 幂等调用 `releaseCouponSafely`；**不插入订单记录** | `D-1, B-1` |
| `AC-9` | 并发/故障补偿 | `close-expired` 扫描 2 笔超时单：第 1 笔 CAS 命中，第 2 笔被并发支付抢先导致 `cancelExpiredIfPending` 返回 `0` | 返回关闭数 `1`；第 1 笔按 `closeOne 事务提交 → 事务外退券 → 发 ORDER_EXPIRED` 顺序执行且时间线摘要为「订单超时关闭」；第 2 笔**不回补库存、不退券、不发事件** | `D-5, B-6, B-7` |
| `AC-10` | 并发/故障补偿 | `close-expired` 扫描 2 笔超时单：第 1 笔 `closeOne` 抛运行时异常，第 2 笔正常命中 | 捕获并记录第 1 笔异常后继续处理第 2 笔，整批不中断，最终返回 `1`；弱依赖退券/MQ 失败仅记日志不回滚已关单事务 | `D-5, B-6` |

## 3. 存量代码影响面与调用点分析（源码检索实查）

> 以下均为经全仓 `git grep` 实查的受影响存量组件与调用点，用于在编码前确认兼容策略与发版配合。

| 存量组件 / 表 / 方法 | 现有调用点（`文件:行号`，实查） | 改动类型 | 对存量业务的真实影响与应对策略 | 风险 |
| :--- | :--- | :--- | :--- | :-: |
| `t_product` / `t_order` 表 | `OrderMapper.xml`、`ProductMapper.xml` 全部 CRUD | 表结构变更 | 新版应用会读写 `safety_stock` 与 `expires_at`；**必须先执行迁移脚本再发布应用**，否则报未知列错误（新列带默认值/可空，老数据无需刷数） | 🔴 高 |
| `OrderService#payOrder` | `OrderController.java:L68`（`POST /orders/{orderNo}/pay`） | 逻辑替换 | 超过 `expires_at` 的待支付单将返回新错误码 `409 ORDER_EXPIRED`（老单 `expires_at IS NULL` 仍可支付）；**需提前通知前端/调用方适配新错误码提示** | 🔴 高 |
| `OrderMapper#sumRecentValidOrderAmountCents` | `OrderService.java:L449`（`recentValidAmount`，供下单与预览共用） | 签名变更 + 口径变化 | 方法由 2 参改为 3 参（新增 `now`），仅 `order-service` 内部 1 处生产调用点与既有单测同步适配；业务上已过期待支付单不再占近 24h 风控额度 | 🟡 中 |
| `ProductMapper#restoreStock` | `OrderService.java:L309`（取消订单）、`ProductService.java:L75`（人工调库） | 新增调用方 | 新增 `ExpiredOrderCloser#closeOne` 调用方，与既有手动取消/支付存在同一订单并发竞争；通过 `cancelExpiredIfPending` CAS 影响行数=1 独占回补权防重复加库存 | 🟡 中 |
| `OrderMapper#selectByUserAndIdempotencyKey` | `OrderService.java:L64`（下单幂等命中） | SQL 补列 | 显式 SELECT 列清单补 `expires_at`，避免幂等命中返回的订单丢失过期时间；对老单返回 `null` 完全兼容 | 🟢 低 |
| `ProductMapper#deductStock` | `ProductService.java:L77`（`adjustStock` 后台调库） | 语义保持不变 | 下单改走新 SQL `deductStockAboveSafety`，`deductStock` 原样留给后台人工调库，确保运营盘点/调库业务不受安全库存限制 | 🟢 低 |
| `OrderService` 构造器 | Spring 自动注入；`OrderServiceTest` 手工构造 | 构造器加参 | 末尾追加第 8 参 `ExpiredOrderCloser`，Spring 装配无感；仅同步适配 `OrderServiceTest` 既有手工构造调用 | 🟢 低 |

## 4. 变更全景图

```mermaid
flowchart LR
    PC["ProductController#createProduct"]:::mod --> PS["ProductService<br/>createProduct / adjustStock"]:::mod
    PS --> PDM["ProductMapper#deductStock<br/>（人工调库，语义不变）"]:::reuse
    PS --> PDM2["ProductMapper#deductStockAboveSafety<br/>（新增）"]:::new
    OC["OrderController<br/>create/preview/pay<br/>+close-expired"]:::mod --> OS["OrderService<br/>createOrder/previewOrder/payOrder<br/>closeExpiredOrders"]:::mod
    OS --> PDM2
    OS --> OM["OrderMapper<br/>+expires_at 条件支付/聚合/扫描/关单"]:::mod
    OS --> EOC["ExpiredOrderCloser<br/>逐单事务"]:::new
    EOC --> OM
    EOC --> PRS["ProductMapper#restoreStock"]:::reuse
    OS --> GW["PricingRiskRpcGateway<br/>releaseCouponSafely"]:::reuse
    OS --> MQ["OrderEventProducer<br/>ORDER_EXPIRED"]:::reuse
    OM --> DB[("t_product.safety_stock<br/>t_order.expires_at")]:::new
    classDef new fill:#dafbe1,stroke:#1a7f37,color:#116329
    classDef mod fill:#fff8c5,stroke:#9a6700,color:#6f4200
    classDef reuse fill:#f6f8fa,stroke:#57606a,color:#24292f
```

> 图例：🟢 新增 ｜ 🟡 修改 ｜ ⚪ 复用既有组件

## 5. 核心流程（批量超时关单，最复杂链路）

```mermaid
sequenceDiagram
    participant Op as 调度/运营
    participant C as OrderController
    participant S as OrderService
    participant X as ExpiredOrderCloser
    participant DB as MySQL
    participant R as pricing-risk
    Op->>C: POST /close-expired?limit=50（鉴权头）
    C->>S: closeExpiredOrders(limit)
    S->>DB: selectExpiredPendingOrders(now, limit)
    loop 每笔候选
        S->>X: closeOne(order, now) 独立事务
        X->>DB: CAS CANCELLED（PENDING + expires_at<=now）
        alt CAS 命中
            X->>DB: restoreStock 回补库存
            X-->>S: true（事务已提交）
            S->>R: releaseCouponSafely（事务外、按 orderNo 幂等）
            S->>S: 发布 ORDER_EXPIRED（提交后，失败仅日志）
        else CAS 未命中 / 抛异常
            S->>S: 记录日志，继续下一笔
        end
    end
    S-->>C: 实际关闭笔数
    C-->>Op: Result<Integer>
```

## 6. 核心风险核对（仅列涉及维度）

| 风险维度 | 本次设计结论与保障机制 |
| :--- | :--- |
| **事务边界** | `closeOne` 是唯一新增写事务（CAS + 回补库存）；`closeExpiredOrders`、退券 RPC、MQ 发布均在事务外；`createOrder`/`payOrder` 沿用 `@Transactional(rollbackFor = Exception.class)` + `publishAfterCommit`。 |
| **并发与幂等** | 支付/关单均以 `order_no + status` 条件更新（CAS）作为唯一闸门，杜绝临界点误付与重复回补；退券复用 `t_coupon_usage` 按 `orderNo` 幂等；下单沿用 `(user_id, idempotency_key)` 唯一键。 |
| **第三方/外部依赖容错** | `releaseCouponSafely` / `OrderEventProducer` 均为既有的「失败记日志不抛出」弱依赖：关单与库存回补已完成，退券/事件失败不影响主流程。 |
| **性能与批量边界** | 扫描 SQL 新增复合索引 `idx_order_status_expires(status, expires_at)`，`LIMIT` 上限 200 防扫表；每笔一次 CAS + 一次库存更新，无 N+1 查询。 |
| **兼容性与回滚** | 新列均可空/带默认值，先执行增量迁移再发布代码；历史待支付单 `expires_at IS NULL` 保持可支付、可计入风控；代码回滚保留新列无害。 |

> **本次不涉及**：缓存一致性（全实时 DB）、MQ 消费端改造（消费逻辑按 `eventType` 通用落库）、分布式锁、`pricing-risk-service` 代码变更。

## 7. 明确不做什么（Out of Scope）

- 不新增定时任务/调度框架（XXL-Job、`@Scheduled`），只提供幂等关单入口，由外部调度周期调用；
- 不修改 `ProductService#adjustStock`、`deductStock` 与既有取消/退款语义；不新增安全库存调库接口；
- 不加 `safety_stock <= stock` 等跨字段校验（需求只要求 `>= 0`，安全库存高于库存时表现为「无可售量」）；
- 不做历史订单 `expires_at` 回填、不对退券/事件失败做自动重试队列、不新增 DTO/策略模式/依赖。

## 附录（折叠备查，按需展开）

<details>
<summary>展开查看：关键设计决策（D-1..D-6，已对齐/默认推荐技术选型，供备案与追溯）</summary>

### `D-1` 订单扣库存与人工调库使用两条 SQL
- **选择**：新增 `ProductMapper#deductStockAboveSafety`（`WHERE stock - safety_stock >= qty`）专供下单；`deductStock` 原样保留给 `ProductService#adjustStock`。
- **备选（放弃）**：给 `deductStock` 加 `ignoreSafetyStock` 开关 —— 公共方法语义混杂、调用方易误传，正是需求点名的破坏风险。
- **代价与关联**：Mapper 多一个方法；两个扣减入口需在评审中核对调用方（`B-1`/`B-2`）。

### `D-2` `expires_at` 由应用层写入、DB 允许 NULL
- **选择**：列 `DATETIME NULL`；`createOrder` 用 `LocalDateTime.now().plusMinutes(autoCancelMinutes)` 显式写入。
- **备选（放弃）**：DB `DEFAULT CURRENT_TIMESTAMP + INTERVAL 30 MINUTE` —— 无法读取 Spring 配置、跨方言不可移植。
- **代价与关联**：依赖应用时钟；历史数据无需回填（`B-3`）。

### `D-3` 支付以「未超时」条件更新作为唯一闸门
- **选择**：`UPDATE t_order SET status='PAID' WHERE order_no=? AND status='PENDING_PAYMENT' AND (expires_at IS NULL OR expires_at > #{now})`；影响行数为 0 时按快照 `expires_at` 与当前时刻判定：已超时抛 `ORDER_EXPIRED`，否则抛 `INVALID_ORDER_STATUS`。
- **备选（放弃）**：先查后更 —— 查询与更新之间正是超时临界点，会误付。
- **代价与关联**：并发下已被关单的超时单优先返回 `ORDER_EXPIRED`（同 409）；幂等查询 `selectByUserAndIdempotencyKey` 显式列清单须补 `expires_at`（`B-4`）。

### `D-4` 风控聚合在 SQL 内排除已超时待支付单
- **选择**：聚合条件改为 `status='PAID' OR (status='PENDING_PAYMENT' AND (expires_at IS NULL OR expires_at > #{now}))`，仍按 `created_at >= since` 取近 24h。
- **备选（放弃）**：应用层拉全量再过滤 —— 大用户全表扫描、口径漂移。
- **代价与关联**：Mapper 方法增加 `now` 参数（调用点 1 处）；命中既有 `idx_order_user_status`（`B-5`）。

### `D-5` 批量关单：逐单独立事务 + 事务外退券/发 MQ + 单笔异常隔离
- **选择**：`OrderService#closeExpiredOrders` 不加 `@Transactional`（扫描 + 循环 + try/catch）；每笔由新组件 `ExpiredOrderCloser#closeOne`（`@Transactional(rollbackFor = Exception.class)`）完成「CAS 改 `CANCELLED` + `restoreStock`」；返回 `true`（事务已提交）后再执行 `releaseCouponSafely` 与 `ORDER_EXPIRED` 事件发布。
- **备选（放弃）**：整批大事务（RPC 被包进长事务且单笔失败全批回滚）；同 Bean 自调用 `@Transactional`（代理失效）。
- **代价与关联**：新增 1 个类；退券/MQ 失败仅记日志（沿用既有「关单成功、退券尽力而为」语义，`B-6`）。

### `D-6` 关单入口契约
- **选择**：`POST /api/v1/orders/close-expired`，`limit` 默认 50、范围 `1..200`（越界抛 `PARAM_INVALID`），返回 `Result<Integer>`（实际关闭笔数）；沿用 `AuthInterceptor` 鉴权。
- **备选（放弃）**：无上限全表扫描（扫表风暴）；返回订单列表（无消费方，徒增契约）。
- **代价与关联**：仅提供幂等入口，不做内置定时任务（见 §7）。

</details>

<details>
<summary>展开查看：数据表 / 接口 / 上线验证速览（完整 DDL / DTO / AC 见 `ai/spec.md`）</summary>

- **数据变更**：`t_product.safety_stock INT NOT NULL DEFAULT 0`；`t_order.expires_at DATETIME NULL` + `idx_order_status_expires(status, expires_at)`；同步 `sql/init.sql` 与 `sql/migration_20261206_safety_stock_order_expiry.sql`（种子数据不变，避免破坏既有 `/verify` 基线）。
- **契约摘要**：`CreateProductRequest.safetyStock`（可选，`@Min(0)`，null 落 0）；`POST /api/v1/orders/close-expired?limit=`（默认 50，上限 200，返回关闭笔数）；`ErrorCode.ORDER_EXPIRED`（409）。
- **发布与验证要点**：先迁移后发布；`/verify` 验收点：安全库存拦截下单但人工调库可击穿、超时支付 409、关单后库存/券/事件/时间线（订单超时关闭）四方取证、历史 NULL 待支付单仍可支付。可通过命令行覆盖 `--order-hub.rules.auto-cancel-minutes=0` 快速制造超时单。

</details>
