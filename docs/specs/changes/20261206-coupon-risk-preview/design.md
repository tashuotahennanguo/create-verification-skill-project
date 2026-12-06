# 技术方案：优惠券限次/有效期/防重退券 + 近24小时消费风控 + 下单试算预览

> **变更编号**：`20261206-coupon-risk-preview` ｜ **涉及模块**：`order-common` / `order-service` / `pricing-risk-service` / `sql` ｜ **评审状态**：`已确认`

## 0. 一屏结论（TL;DR）

- **一句话方案**：新增 `t_coupon_usage` 核销流水表作为退券幂等唯一事实源，核销时 `FOR UPDATE` 锁券行校验有效期与单用户次数；`order-service` 聚合近 24h 消费金额下传风控、前移 `orderNo` 绑定流水与全路径补偿，并新增只读 `POST /api/v1/orders/preview`（算价 `dryRun=true`）。
- **需要你拍板的事**：重点确认存量行为变化 `B-1 ~ B-4`（老券默认限次 1、历史无流水订单不回补、灰度发布窗口）与设计取舍 `D-1 ~ D-5`。

| 涉及模块 | 新增 / 修改 | 改表 / DDL | 改对外接口 / RPC 契约 | 风险 |
| :--- | :--- | :--- | :--- | :--- |
| `sql` | 新 1 / 改 1 | `t_coupon` 增 2 列 + 新表 `t_coupon_usage` | 无 | 高（存量库需先迁移） |
| `order-common` | 改 3 | 无 | 3 个 RPC DTO 共增 5 个可空字段 | 中（窗口见 `B-3`） |
| `pricing-risk-service` | 新 2 / 改 5 | 读写新列与流水表 | 接收 `recent24h`/`dryRun`/`orderNo` | 高（锁券 + 幂等退券） |
| `order-service` | 新 1 / 改 5 | 新增近 24h 只读聚合 SQL | 新增 `POST /api/v1/orders/preview` | 高（下单与补偿闭环） |

## 1. 行为变化清单（Before → After）

| 编号 | 场景 | 改造前 | 改造后 | 影响对象 | 需确认 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `B-1` | 老券单用户使用次数 | 无限制，可重复核销 | `per_user_limit` 默认 `1`，第 2 次返回 `409 COUPON_EXHAUSTED` | 存量用户 / 旧种子券 | `⚠️ 需确认` |
| `B-2` | 历史无流水订单取消退券 | 无条件 `remaining_count + 1`（会多加） | 仅按 `t_coupon_usage` 流水回补，**上线前历史订单不再回补** | 存量未完成订单 | `⚠️ 需确认` |
| `B-3` | 跨服务灰度发布窗口 | 不校验 `orderNo`，无 `dryRun` | 真实核销缺 `orderNo` 抛 400；旧 pricing 忽略 `dryRun` 会误核销 | 灰度跨版本流量 | `⚠️ 同批发布` |
| `B-4` | 单日风控累计口径 | 仅黑名单 + 单笔上限（50 万分） | 新增近 24h 有效订单实付 + **本次原价** ≤ 100 万分（券不释放额度） | 高频大额用户 | `已对齐` |

## 2. 关键设计决策（决策卡）

### `D-1` 退券幂等的唯一事实源
- **选择**：新增 `t_coupon_usage`（`uk_usage_order_no`），退券按 `WHERE order_no=? AND coupon_code=? AND status='CONSUMED'` **影响行数 = 1 才回补 `remaining_count`**。
- **备选（放弃）**：在 `t_order` 加退券标记 —— 破坏微服务边界，且库存不足未落订单时无 `t_order` 行。**代价**：历史订单无流水不回补（`B-2`）。

### `D-2` 单用户限次并发防护
- **选择**：真实核销事务内先 `SELECT ... FOR UPDATE` 锁住 `t_coupon` 券行，再统计该用户 `CONSUMED` 流水数；超限即拒。
- **备选（放弃）**：Redis 锁或 `(coupon_code, user_id)` 唯一索引 —— 本仓无 Redis，且唯一索引无法支持 `per_user_limit > 1`。**代价**：同券核销在行锁串行化。

### `D-3` `orderNo` 前移生成统一补偿闭环
- **选择**：`generateOrderNo()` 提前至风控/算价 RPC 前，核销流水与全部补偿路径共用真实 `orderNo`，删除硬编码 `"COMPENSATE-NO-STOCK"`。
- **备选（放弃）**：保持后置生成 + 占位符 —— 无法命中 `uk_usage_order_no`，退券幂等失效。**代价**：风控拒绝会丢弃未落库的号串（零副作用）。

### `D-4` 近 24h 消费聚合下沉在 `order-service`
- **选择**：`order-service` 聚合近 24h `PENDING_PAYMENT/PAID` 实付额（命中 `idx_order_user_status`），随 `RiskCheckRequest` 单向传给风控。
- **备选（放弃）**：`pricing-risk-service` 反查订单库或反调订单 RPC —— 打破服务边界并形成循环依赖。

### `D-5` 下单预览采用只读编排 + `dryRun=true`
- **选择**：`POST /api/v1/orders/preview` 无事务、零写方法，算价传 `dryRun=true`；风控拒/券不可用返回 **HTTP 200 结论**，商品/库存/参数异常仍抛 `BizException`。
- **备选（放弃）**：另造独立算价服务 —— 与核销校验重复，易口径漂移。**代价**：库存为快照判断不预占。

## 3. 变更全景图

```mermaid
flowchart LR
    CTRL["OrderController<br/>create / +preview"]:::mod --> CREATE["OrderService#createOrder<br/>聚合 + orderNo前移 + 补偿"]:::mod
    CTRL --> PREV["OrderService#previewOrder<br/>无事务只读编排"]:::new
    CREATE & PREV --> OMAP["OrderMapper<br/>+近24h聚合SQL"]:::new
    CREATE & PREV --> GW["PricingRiskRpcGateway"]:::reuse
    GW --> RISK["PricingRisk#checkRisk<br/>+单日上限"]:::mod
    GW --> CALC["PricingRisk#calculate<br/>FOR UPDATE / 限次 / dryRun"]:::mod
    GW --> REL["PricingRisk#releaseCoupon<br/>按流水幂等回补"]:::mod
    CALC & REL --> DB[("t_coupon(+2列)<br/>t_coupon_usage(新表)")]:::new
    classDef new fill:#dafbe1,stroke:#1a7f37,color:#116329
    classDef mod fill:#fff8c5,stroke:#9a6700,color:#6f4200
    classDef reuse fill:#f6f8fa,stroke:#57606a,color:#24292f
```

> 图例：🟢 新增 ｜ 🟡 修改 ｜ ⚪ 复用既有组件

## 4. 核心流程（下单核销 + 近 24h 风控 + 补偿闭环）

```mermaid
sequenceDiagram
    participant C as Controller
    participant S as OrderService
    participant DB as MySQL(order)
    participant R as PricingRiskService
    C->>S: createOrder(userId, req)
    S->>DB: 幂等查重 + 商品校验 + 近24h有效订单聚合
    S->>S: 前移生成 orderNo
    S->>R: risk/check {originalAmount, recent24hAmount}
    S->>R: pricing/calculate {orderNo, dryRun=false}（FOR UPDATE 锁券 + 限次 + 写流水）
    S->>DB: deductStock 原子扣库存
    alt 算价超时 / 扣库异常 / 库存不足 / 落库失败
        S->>R: release-coupon {couponCode, orderNo}（流水 CONSUMED→RELEASED=1 才回补）
    end
    S->>DB: INSERT t_order → afterCommit 发 ORDER_CREATED
```

## 5. 核心风险核对（仅列涉及维度）

| 风险维度 | 本次设计结论与保障机制 |
| :--- | :--- |
| **事务边界** | `calculateAndConsumeCoupon` / `releaseCoupon` 均为 `@Transactional(rollbackFor = Exception.class)`；`createOrder` 沿用事务内 RPC 模式；`previewOrder` 无事务纯只读。 |
| **并发与幂等** | 核销用 `FOR UPDATE` + 计数 + `uk_usage_order_no`；退券用条件更新 `WHERE status='CONSUMED'` 判影响行数；下单沿用 `(user_id, idempotency_key)` 唯一键。 |
| **RPC 失败与补偿** | 算价 `RPC_CALL_FAILED`、扣库异常、库存不足、落库失败统一用真实 `orderNo` 调幂等 `releaseCouponSafely`；确定性券拒绝下游已回滚，不触发补偿。 |
| **金额与 SQL** | `Math.multiplyExact` / `Math.addExact` / `COALESCE` 防溢出与 null；全 `#{}` 绑定，命中既有 `idx_order_user_status` 与新索引 `idx_usage_coupon_user_status`。 |
| **迁移与回滚** | 存量库先跑 `sql/migration_20261206_coupon_risk_preview.sql`，两服务建议同批发布（`B-3`）；回滚直接退代码，新表/列保留无害。 |

> **本次不涉及**：缓存一致性（全实时 DB）、MQ 消费端改造（预览不发 MQ，下单仍走 `afterCommit`）。

## 6. 明确不做什么（Out of Scope）

- 不改支付/取消/退款状态机与既有 `ErrorCode` 枚举（过期复用 `COUPON_INVALID`，限次/余量复用 `COUPON_EXHAUSTED`）；
- 不做历史券流水回填、不做预览库存预占，不引入新微服务 / `CouponService` / 策略模式 / 新 Maven 依赖。

## 附录（可折叠摘要，完整 DDL 与 DTO 字段表见 `spec.md`）

<details>
<summary>展开查看：数据表 / 接口 / 配置 / 上线验证速览</summary>

- **DDL**：`t_coupon` 增 `per_user_limit INT NOT NULL DEFAULT 1`、`expires_at DATETIME NULL`；新表 `t_coupon_usage`；同步 `sql/init.sql`（增 `EXPIRED20` 种子）与迁移脚本 `sql/migration_20261206_coupon_risk_preview.sql`。
- **接口与配置**：新增 `POST /api/v1/orders/preview`（复用 `CreateOrderRequest` + `AuthInterceptor`）；`pricing-risk.max-daily-order-cents: 1000000`。
- **`/verify` 验收点**：迁移脚本实跑、`SAVE20` 同用户第 2 次 409、`EXPIRED20` 400、重复退券只回补一次、单日超限 403、预览零写取证。

</details>
