# 技术方案：商品安全库存 + 待支付订单超时失效 + 批量超时关单

> **变更编号**：`20261206-safety-stock-order-expiry` ｜ **涉及模块**：`order-common` / `order-service` / `sql` ｜ **评审状态**：`待评审`

## 0. 一屏结论（TL;DR）

- **一句话方案**：`t_product` 增 `safety_stock`、`t_order` 增可空 `expires_at`；下单扣减与预览按 `stock - safety_stock` 判断可售量（新增独立扣减 SQL，人工调库 `deductStock` 语义原样保留）；创建待支付单写入 `now + autoCancelMinutes`；支付改为「未超时」SQL 条件更新并新增 `409 ORDER_EXPIRED`；近 24h 风控聚合排除已过期待支付单；新增 `POST /api/v1/orders/close-expired`，逐单独立事务 CAS 关单 + 事务外幂等退券/发事件。
- **需要你拍板的 N 件事**：重点确认行为变化 `B-1..B-7` 与设计取舍 `D-1..D-6`。

| 涉及模块 | 新增 / 修改文件 | 改表 / DDL | 改对外接口 | 改 RPC / MQ 契约 | 风险等级 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `sql` | 改 1 / 新 1 | `t_product.safety_stock`、`t_order.expires_at` + 1 索引 | 无 | 无 | 中（先迁移后发布） |
| `order-common` | 改 1 | 无 | 新增错误码 `ORDER_EXPIRED` | 无 | 低 |
| `order-service` | 新 2 / 改 9 | 读写新列 | 新增 `POST /api/v1/orders/close-expired` | 新增事件类型 `ORDER_EXPIRED`（payload 结构不变） | 高（支付/关单并发与补偿） |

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

## 2. 关键设计决策（决策卡）

### `D-1` 订单扣库存与人工调库使用两条 SQL
- **选择**：新增 `ProductMapper#deductStockAboveSafety`（`WHERE stock - safety_stock >= qty`）专供下单；`deductStock` 原样保留给 `ProductService#adjustStock`。
- **备选（放弃）**：给 `deductStock` 加 `ignoreSafetyStock` 开关 —— 公共方法语义混杂、调用方易误传，正是需求点名的破坏风险。
- **代价与关联**：Mapper 多一个方法；两个扣减入口需在评审中核对调用方（`B-1`/`B-2`）。

### `D-2` `expires_at` 由应用层写入、DB 允许 NULL
- **选择**：列 `DATETIME NULL`；`createOrder` 用 `LocalDateTime.now().plusMinutes(autoCancelMinutes)` 显式写入。
- **备选（放弃）**：DB `DEFAULT CURRENT_TIMESTAMP + INTERVAL 30 MINUTE` —— 无法读取 Spring 配置、跨方言不可移植、测试不可控。
- **代价与关联**：依赖应用时钟；历史数据无需回填（`B-3`）。

### `D-3` 支付以「未超时」条件更新作为唯一闸门
- **选择**：`UPDATE t_order SET status='PAID' WHERE order_no=? AND status='PENDING_PAYMENT' AND (expires_at IS NULL OR expires_at > #{now})`；影响行数为 0 时按快照 `expires_at` 与**当前时刻**判定：已超时抛 `ORDER_EXPIRED`，否则抛既有 `INVALID_ORDER_STATUS`。
- **备选（放弃）**：先查后更 —— 查询与更新之间正是超时临界点，会误付。
- **代价与关联**：并发下若订单已被关单，错误码按 `expires_at` 优先判为 `ORDER_EXPIRED`（同为 409，语义仍正确）；幂等查询 `selectByUserAndIdempotencyKey` 的显式列清单必须补 `expires_at`，否则幂等命中返回的超时单仍可支付（`B-4`）。

### `D-4` 风控聚合在 SQL 内排除已超时待支付单
- **选择**：聚合条件改为 `status='PAID' OR (status='PENDING_PAYMENT' AND (expires_at IS NULL OR expires_at > #{now}))`，仍按 `created_at >= since` 取近 24h。
- **备选（放弃）**：应用层拉全量再过滤 —— 大用户全表扫描、口径漂移。
- **代价与关联**：Mapper 方法签名增加 `now` 参数（调用点 1 处）；命中既有 `idx_order_user_status`（`B-5`）。

### `D-5` 批量关单：逐单独立事务 + 事务外退券/发 MQ + 单笔异常隔离
- **选择**：`OrderService#closeExpiredOrders` 不加 `@Transactional`（扫描 + 循环 + try/catch）；每笔由新组件 `ExpiredOrderCloser#closeOne`（`@Transactional(rollbackFor = Exception.class)`）完成「CAS 改 `CANCELLED` + `restoreStock`」；方法返回后（事务已提交）再执行 `releaseCouponSafely` 与 `ORDER_EXPIRED` 事件发布。
- **备选（放弃）**：整批一个大事务 —— 外部退券 RPC 被包进长事务、单笔失败全批回滚；同 Bean 自调用 `@Transactional` —— 代理失效、事务不生效。
- **代价与关联**：新增 1 个类；退券/MQ 失败仅记日志（沿用既有「关单成功、退券尽力而为」语义），由 `/verify` 核查（`B-6`）。

### `D-6` 关单入口契约
- **选择**：`POST /api/v1/orders/close-expired`，`limit` 默认 50、范围 1..200（越界抛 `PARAM_INVALID`），返回 `Result<Integer>`（本次实际关闭笔数）；沿用 `AuthInterceptor` 鉴权（demo 环境任意合法身份可调用）。
- **备选（放弃）**：无上限全表扫描（易扫表风暴）；返回订单列表（无消费方，徒增契约）。
- **代价与关联**：仅提供幂等入口，不做内置定时任务（见 §6）。

## 3. 变更全景图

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

## 4. 核心流程（批量超时关单，最复杂链路）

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

## 5. 核心风险核对（仅列涉及维度）

| 风险维度 | 本次设计结论与保障机制 |
| :--- | :--- |
| **事务边界** | `closeOne` 是唯一新增写事务（CAS + 回补库存）；`closeExpiredOrders`、退券 RPC、MQ 发布均在事务外；`createOrder`/`payOrder` 沿用 `@Transactional(rollbackFor = Exception.class)` + `publishAfterCommit`。 |
| **并发与幂等** | 支付/关单都用 `order_no + status` 条件更新（CAS）作为唯一闸门，杜绝临界点误付与重复回补；退券复用 `t_coupon_usage` 按 `orderNo` 幂等；下单沿用 `(user_id, idempotency_key)` 唯一键。 |
| **第三方/外部依赖容错** | `releaseCouponSafely` / `OrderEventProducer` 均为既有的「失败记日志不抛出」弱依赖：关单与库存回补已完成，退券/事件失败不影响主流程。 |
| **性能与批量边界** | 扫描 SQL 新增复合索引 `idx_order_status_expires(status, expires_at)`，`LIMIT` 上限 200 防扫表；每笔一次 CAS + 一次库存更新，无 N+1 查询。 |
| **兼容性与回滚** | 新列均可空/带默认值，先执行增量迁移再发布代码；历史待支付单 `expires_at IS NULL` 保持可支付、可计入风控；代码回滚保留新列无害。 |

> **本次不涉及**：缓存一致性（全实时 DB）、MQ 消费端改造（消费逻辑按 `eventType` 通用落库）、分布式锁、`pricing-risk-service` 代码变更。

## 6. 明确不做什么（Out of Scope）

- 不新增定时任务/调度框架（XXL-Job、`@Scheduled`），只提供幂等关单入口，由外部调度周期调用；
- 不修改 `ProductService#adjustStock`、`deductStock` 与既有取消/退款语义；不新增安全库存调库接口；
- 不加 `safety_stock <= stock` 等跨字段校验（需求只要求 `>= 0`，安全库存高于库存时表现为「无可售量」）；
- 不做历史订单 `expires_at` 回填、不对退券/事件失败做自动重试队列、不新增 DTO/策略模式/依赖。

## 附录（可折叠摘要，完整 DDL / DTO / AC 见 `ai/spec.md`）

<details>
<summary>展开查看：数据表 / 接口 / 上线验证速览</summary>

- **数据变更**：`t_product.safety_stock INT NOT NULL DEFAULT 0`；`t_order.expires_at DATETIME NULL` + `idx_order_status_expires(status, expires_at)`；同步 `sql/init.sql` 与 `sql/migration_20261206_safety_stock_order_expiry.sql`（种子数据不变，避免破坏既有 `/verify` 基线）。
- **契约摘要**：`CreateProductRequest.safetyStock`（可选，`@Min(0)`，null 落 0）；`POST /api/v1/orders/close-expired?limit=`（默认 50，上限 200，返回关闭笔数）；`ErrorCode.ORDER_EXPIRED`（409）。
- **发布与验证要点**：先迁移后发布；`/verify` 验收点：安全库存拦截下单但人工调库可击穿、超时支付 409、关单后库存/券/事件/时间线（订单超时关闭）四方取证、历史 NULL 待支付单仍可支付。可通过命令行覆盖 `--order-hub.rules.auto-cancel-minutes=0` 快速制造超时单。

</details>
