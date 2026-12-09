# 技术方案：商品安全库存 + 待支付订单超时失效 + 批量超时关单

> **变更编号**：`20261206-safety-stock-order-expiry` ｜ **涉及模块**：`order-common` / `order-service` / `sql` ｜ **评审状态**：`待评审`

---

## 0. 一屏结论与拍板清单（TL;DR）

- **一句话方案**：商品新增 `safety_stock`，下单与预览按 `stock - safety_stock` 校验可售量（后台人工调库保持原语义不变）；待支付单写入 `expires_at`（默认 +30min），超时支付返 `409 ORDER_EXPIRED` 且风控近 24h 聚合自动释放额度；新增 `POST /api/v1/orders/close-expired` 逐单独立事务 CAS 关单回补库存，事务外幂等退券并发事件。
- **快捷回复语法**：`OK`（全部按推荐执行）｜ `Q1=B` ｜ `AC-4 删除` ｜ `并行补测` / `跳过单测`。
- **单测策略（前置拍板）**：本需求涉及并发支付/关单与补偿（高风险），**默认推荐编码后与 review 并行执行 `/gen-tests`**（可回复 `跳过单测` 关闭）。

### 需要你拍板（3 条；其余 §1~§3 供核对）

| 编号 | 待拍板问题 | 推荐选项 A（默认） | 备选选项 B（代价） | 不确认的后果 |
| :--- | :--- | :--- | :--- | :--- |
| `Q-1` | 历史待支付单（`expires_at=NULL`）如何处理？ | **A：永不自动超时**，保持可支付且计入风控（无需刷数） | B：迁移时按 `created_at+30m` 回填（需锁表刷数，可能误关历史单） | 决定迁移复杂度与老单兼容 |
| `Q-2` | 批量关单接口的鉴权方式？ | **A：沿用现有 `AuthInterceptor`**（与现有 demo 接口一致） | B：独立内部路径 + 管理员角色校验（需改拦截器与调用方） | 生产化越权风险与联调成本 |
| `Q-3` | 编码后是否与 review 并行补单测？ | **A：并行执行 `/gen-tests`**（零文件冲突，自动回写 `cr-review.md`） | B：仅代码审计，CR 后按需再补测 | 决定 AC 是 `🧪 单测通过` 还是 `🔎 审计符合` |

| 涉及模块 | 新增 / 修改文件 | 改表 / DDL | 改对外接口 | 改 RPC / MQ 契约 | 风险等级 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `sql` / `order-common` / `order-service` | 新 2 / 改 11 | `t_product.safety_stock`、`t_order.expires_at` + 1 索引 | 新增 `POST /api/v1/orders/close-expired`；新增 `409 ORDER_EXPIRED` | 新增事件 `ORDER_EXPIRED`（payload 不变） | 🔴 高 |

---

## 1. 行为变化与对外契约清单

### 1.1 行为变化清单（Before → After）

| 编号 | 场景 | 改造前 | 改造后 | 影响对象 | 状态 |
| :--- | :--- | :--- | :--- | :--- | :-: |
| `B-1` | 下单/预览可售库存 | `stock >= qty` | `stock - safety_stock >= qty`（默认 `safety_stock=0`，存量无感） | 设置安全库存的商品 | `⚠️ 需确认` |
| `B-2` | 后台人工调库 `adjustStock` | `stock >= 扣减量` | **保持不变**，允许调减到低于安全库存（只要 `stock >= 0`） | 运营调库 | `供知情` |
| `B-3` | 新建待支付单 & 支付超时 | 无过期，待支付均可付 | 写 `expires_at=now+30m`；超时支付返 `409 ORDER_EXPIRED`（历史 `NULL` 仍可付） | 全部支付调用方 | `⚠️ 需确认` |
| `B-4` | 近 24h 风控消费聚合 | 全部待支付计入 | 已过期待支付单不再计入，额度即时释放（`NULL` 待支付与已支付仍计入） | 风控单日额度 | `⚠️ 需确认` |
| `B-5` | 批量超时关单 | 无入口 | 新增 `POST /orders/close-expired?limit=50`（1..200），逐单 CAS 关单/补库/退券/发事件 | 调度/运营 | `⚠️ 需确认` |
| `B-6` | 商品/订单响应 JSON | 无新字段 | 增量返回 `safetyStock` / `expiresAt`；时间线新增「订单超时关闭」 | 旧客户端（兼容） | `供知情` |

### 1.2 对外契约与数据结构变更清单（不可逆命名，编码前确认）

| 契约类型 | 精确标识 / 路径 / 表名 | 新增或变更项（名称、类型、约束） | 兼容性说明 |
| :--- | :--- | :--- | :--- |
| `HTTP 接口` | `POST /api/v1/orders/close-expired` | Query `limit`（Integer，默认 50，范围 `1..200`）→ `Result<Integer>`（实际关闭笔数） | 纯新增入口 |
| `请求/响应字段` | `CreateProductRequest` / `Product` / `Order` | `safetyStock`（Integer，`@Min(0)`，空落 0）；`expiresAt`（LocalDateTime，可空） | 纯增量字段，旧客户端可忽略 |
| `错误码` | `ErrorCode.ORDER_EXPIRED` | HTTP `409`，文案「订单已超时失效」 | 需提前通知前端/支付方适配 |
| `DDL / 表列` | `t_product` / `t_order` | `t_product.safety_stock INT NOT NULL DEFAULT 0`；`t_order.expires_at DATETIME NULL` + `idx_order_status_expires(status, expires_at)` | 先执行迁移脚本再发布，无需刷数 |
| `MQ 事件` | `ORDER_EXPIRED` | 沿用既有事件表与 MQ payload 结构，仅新增事件类型值 | 消费端按通用事件类型兼容 |

---

## 2. 核心验证用例与边界确认（8 条，分级前置拍板）

> 优先核对**核心**行；方法/SQL 命名细节下沉到 `ai/spec.md`，此处仅确认业务行为与无副作用边界。

| 编号 | 重要度 | 验证方式 | 场景与触发动作（Given / When） | 期望结果与无副作用约束（Then） |
| :--- | :-: | :-: | :--- | :--- |
| `AC-1` | `核心` | `单测+verify` | 在售商品 `stock=5, safetyStock=3`，下单 `qty=2`（默认 30min 超时） | 扣减成功，落库 `expiresAt ≈ now+30m`，幂等重试返回完整 `expiresAt` |
| `AC-2` | `核心` | `单测+verify` | 建品传 `safetyStock=null` / `5`；随后对 `stock=5, safetyStock=5` 人工调库 `-5` | 建品分别落 `0` 与 `5`；人工调库不受安全库存限制，允许 `stock` 降至 `0` |
| `AC-3` | `核心` | `单测+verify` | 历史 `expiresAt=null` 与未超时待支付单分别支付；已超时单与已支付单分别支付 | 前两者置 `PAID` 发事件；超时单返 `409 ORDER_EXPIRED`、非待支付返 `INVALID_ORDER_STATUS`，失败路径**零写库零事件** |
| `AC-4` | `一般` | `单测` | 商品 `stock=5, safetyStock=3` 预览 `qty=2` 与 `qty=3`；建品 `safetyStock=-1`；关单 `limit=0/201` | `qty=2` 放行；`qty=3` 抛 `409 INSUFFICIENT_STOCK`（不调风控/算价 RPC）；非法入参抛 `400 PARAM_INVALID`（零扫描） |
| `AC-5` | `核心` | `单测` | 用户近 24h 同时有已支付、未超时待支付、`NULL` 待支付与**已过期待支付**订单，触发风控聚合 | 仅统计前 3 类，自动排除已过期待支付单，额度即时释放 |
| `AC-6` | `核心` | `单测` | 下单已核销券 `SAVE20`，但扣减可售库存失败（并发抢空或触及安全库存） | 抛 `409 INSUFFICIENT_STOCK`，按同一 `orderNo` 幂等退券，**不插入订单** |
| `AC-7` | `核心` | `单测+verify` | 批量关单命中 2 笔超时单：第 1 笔成功，第 2 笔被并发支付抢先 | 返回关闭数 `1`；第 1 笔按「独立事务关单+补库 → 事务外退券 → 发 `ORDER_EXPIRED`」执行；第 2 笔**不补库/不退券/不发事件** |
| `AC-8` | `核心` | `单测` | 批量关单第 1 笔处理抛异常、第 2 笔正常；或退券/MQ 弱依赖失败 | 捕获第 1 笔异常并继续处理第 2 笔返回 `1`；弱依赖失败仅记告警日志，不回滚已关单事务 |

---

## 3. 存量代码影响面与调用点分析（可点击直达源码）

| 存量组件 / 表 / 方法 | 现有调用点（可点击） | 改动类型 | 对存量业务的真实影响与应对策略 | 风险 |
| :--- | :--- | :--- | :--- | :-: |
| `t_product` / `t_order` | [OrderMapper.xml](../../../../order-service/src/main/resources/mapper/OrderMapper.xml#L1)、[ProductMapper.xml](../../../../order-service/src/main/resources/mapper/ProductMapper.xml#L1) | 改表结构 | 新版读写新列，**必须先执行迁移脚本再发布**，新列可空/带默认值无需刷数 | 🔴 高 |
| `OrderService#payOrder` | [OrderController.java:L68](../../../../order-service/src/main/java/com/company/orderhub/controller/OrderController.java#L68) | 逻辑替换 | 超时待支付返 `409 ORDER_EXPIRED`（老单 `NULL` 仍可付）；需通知支付调用方适配 | 🔴 高 |
| `OrderMapper#sumRecentValidOrderAmountCents` | [OrderService.java:L449](../../../../order-service/src/main/java/com/company/orderhub/service/OrderService.java#L449) | 签名+口径 | 2 参改 3 参（加 `now`），全仓仅此 1 处生产调用点；过期单不再占风控额度 | 🟡 中 |
| `ProductMapper#restoreStock` | [OrderService.java:L309](../../../../order-service/src/main/java/com/company/orderhub/service/OrderService.java#L309)、[ProductService.java:L75](../../../../order-service/src/main/java/com/company/orderhub/service/ProductService.java#L75) | 新增调用方 | 批量关单与手动取消/支付并发竞争，由 CAS 关单影响行数=1 独占回补权防重加 | 🟡 中 |
| `ProductMapper#deductStock` | [ProductService.java:L77](../../../../order-service/src/main/java/com/company/orderhub/service/ProductService.java#L77) | 语义不变 | 下单改走新 SQL，旧方法原样留给人工调库，确保运营调库不受安全库存限制 | 🟢 低 |

---

## 4. 变更全景图与核心流程

```mermaid
flowchart LR
    PC["ProductController#createProduct"]:::mod --> PS["ProductService"]:::mod
    PS --> PDM["deductStock（人工调库不变）"]:::reuse
    OC["OrderController (+close-expired)"]:::mod --> OS["OrderService"]:::mod
    OS --> PDM2["deductStockAboveSafety"]:::new
    OS --> OM["OrderMapper (+expires_at SQL)"]:::mod
    OS --> EOC["ExpiredOrderCloser（逐单事务）"]:::new
    EOC --> OM
    EOC --> PRS["restoreStock"]:::reuse
    OS --> GW["releaseCouponSafely"]:::reuse
    OS --> MQ["OrderEventProducer"]:::reuse
    OM --> DB[("t_product.safety_stock / t_order.expires_at")]:::new
    classDef new fill:#dafbe1,stroke:#1a7f37,color:#116329
    classDef mod fill:#fff8c5,stroke:#9a6700,color:#6f4200
    classDef reuse fill:#f6f8fa,stroke:#57606a,color:#24292f
```

> 图例：🟢 新增 ｜ 🟡 修改 ｜ ⚪ 复用既有组件

```mermaid
sequenceDiagram
    participant Op as 调度/运营
    participant S as OrderService
    participant X as ExpiredOrderCloser
    participant DB as MySQL
    participant R as pricing-risk
    Op->>S: POST /close-expired?limit=50
    S->>DB: selectExpiredPendingOrders(now, limit)
    loop 每笔候选（单笔异常捕获隔离）
        S->>X: closeOne(order, now) 独立事务
        X->>DB: CAS CANCELLED + restoreStock
        alt CAS 命中（事务已提交）
            S->>R: releaseCouponSafely（事务外幂等）
            S->>S: 发布 ORDER_EXPIRED（失败仅日志）
        end
    end
    S-->>Op: Result<Integer>（关闭笔数）
```

---

## 5. 核心风险核对与 Out of Scope

| 风险维度 | 本次设计结论与保障机制 |
| :--- | :--- |
| **事务边界** | 仅 `ExpiredOrderCloser#closeOne` 新增写事务（CAS + 回补）；外层循环、退券 RPC、MQ 均在事务外。 |
| **并发与幂等** | 支付与关单均以 SQL 条件更新（CAS）作唯一闸门；退券按 `orderNo` 幂等；下单沿用幂等唯一键。 |
| **弱依赖容错** | `releaseCouponSafely` 与 `OrderEventProducer` 失败仅记告警日志，不回滚已提交关单事务。 |
| **性能与兼容** | 新增复合索引 `idx_order_status_expires(status, expires_at)` + `LIMIT <= 200`；先迁移再发布，代码回滚无害。 |

> **本次不涉及**：缓存一致性、MQ 消费端改造、分布式锁、`pricing-risk-service` 代码变更。
> **Out of Scope**：不内置定时任务（XXL-Job/`@Scheduled`）；不改人工调库语义；不校验 `safety_stock <= stock`；不回填历史订单 `expires_at`；不新增 Maven 依赖。

---

## 附录（折叠备查，按需展开）

<details>
<summary>展开查看：关键设计决策（D-1..D-6，已对齐/默认推荐技术选型）</summary>

- **`D-1` 下单与人工调库拆两条扣减 SQL**：新增 `deductStockAboveSafety` 专供下单，保留 `deductStock` 给人工调库（放弃布尔开关防误传）。
- **`D-2` `expires_at` 应用层写入、DB 可空**：取 `OrderHubProperties.rules.autoCancelMinutes` 写入（放弃 DB 默认表达式，便于读取配置与兼容历史单）。
- **`D-3` 支付以未超时条件更新为唯一闸门**：`WHERE status='PENDING_PAYMENT' AND (expires_at IS NULL OR expires_at > #{now})`，影响 0 行再区分 `ORDER_EXPIRED` 与 `INVALID_ORDER_STATUS`（防先查后更竞态）。
- **`D-4` 风控聚合在 SQL 内排除已超时单**：Mapper 增加 `now` 参数命中既有 `idx_order_user_status`（避免拉全量到内存过滤）。
- **`D-5` 批量关单逐单独立事务 + 事务外退券/发 MQ**：拆分 `ExpiredOrderCloser` 避免同类调用代理失效与大事务套 RPC。
- **`D-6` 关单入口契约**：`POST /api/v1/orders/close-expired`（`limit` 1..200 默认 50），返回关闭笔数，沿用 `AuthInterceptor`。

</details>
