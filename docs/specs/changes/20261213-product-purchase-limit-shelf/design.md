# 技术方案：商品限购与上下架管理

> **变更编号**：`20261213-product-purchase-limit-shelf` ｜ **涉及模块**：`order-common` / `order-service` / `sql` ｜ **评审状态**：`已确认`

---

## 0. 一屏结论与拍板清单（TL;DR）

- **一句话方案**：`t_product` 新增 `per_user_limit`（`0`/`NULL` 不限购），建品与查询透出该字段；新增幂等上下架接口 `PUT /api/v1/products/{sku}/status`（`ON_SALE <-> OFF_SALE`），下架禁止新下单/预览（含并发下架退券补偿）且不影响已下单的支付/取消/退款；`createOrder` 与 `previewOrder` 在调下游 RPC 前校验用户该 SKU 历史有效购买总件数 + 本次数量 ≤ `per_user_limit`，超限抛 `409 PURCHASE_LIMIT_EXCEEDED`。
- **快捷回复语法**：`OK`（全部按推荐执行）｜ `Q1=B` ｜ `Q2=B` ｜ `AC-4 调整为...` ｜ `并行补测` / `跳过单测`。
- **单测策略（前置拍板）**：本需求涉及核心下单/预览限购校验与并发下架补偿（中高风险），**默认推荐编码后与 review 并行执行 `/gen-tests`**（可回复 `跳过单测` 关闭）。

### 需要你拍板（3 条；其余 §1~§3 供核对）

| 编号 | 待拍板问题 | 推荐选项 A（默认，含理由） | 备选选项 B（含代价） | 不确认的后果 |
| :--- | :--- | :--- | :--- | :--- |
| `Q-1` | 已退款订单（`REFUNDED`）是否计入用户累计购买件数？ | **A：不计入**（仅统计 `PAID` + 未超时 `PENDING_PAYMENT`，与现有风控 24h 消费聚合口径一致，退款后释放名额） | B：仍计入（防下单支付后退款反复占额，但误退用户将永久丧失复购资格） | 直接影响限购汇总 SQL 与退款后能否复购 |
| `Q-2` | 同一用户毫秒级并发下单（不同幂等键）的防超购策略？ | **A：聚合查询前置校验（不加额外表/锁）**（与现有 24h 风控限额一致，依赖 `idx_order_user_sku_status` 与幂等键兜底，零死锁风险、改动最小） | B：新增 `t_user_sku_quota` 配额表并在下单/取消/关单/退款全链路维护（改表与锁竞争面成倍扩大） | 决定架构复杂度与并发极端窗口防超购强度 |
| `Q-3` | 编码后是否与 review 并行补单测？ | **A：并行执行 `/gen-tests`**（仅写 `src/test/**`，与只读 review 零冲突，自动回写 `cr-review.md` 与增量覆盖率） | B：跳过自动补测，CR 后按需再执行 `/gen-tests` | 决定 `cr-review.md` 中 AC 是 `🧪 单测通过` 还是 `🔎 审计符合` |

| 涉及模块 | 新增 / 修改文件 | 改表 / DDL | 改对外接口 | 改 RPC / MQ 契约 | 风险等级 |
| :--- | :--- | :--- | :--- | :--- | :-: |
| `sql` / `order-common` / `order-service` | 新 2 / 改 11 | `t_product.per_user_limit`；`t_order` 新增 1 索引 | 新增 `PUT /api/v1/products/{sku}/status`；建品/查询增 `perUserLimit`；新增 `409 PURCHASE_LIMIT_EXCEEDED` | 无 | 🟡 中高 |

---

## 1. 行为变化与对外契约清单

### 1.1 行为变化清单（Before → After）

| 编号 | 场景 | 改造前 | 改造后 | 影响对象 | 状态 |
| :--- | :--- | :--- | :--- | :--- | :-: |
| `B-1` | 建品与商品查询响应 | 无单用户限购字段 | `CreateProductRequest` 可选传 `perUserLimit`（缺省落 `0`）；查询响应增量返回 `perUserLimit` | 商品调用方（向后兼容） | `供知情` |
| `B-2` | 商品上下架管理 | 无切换接口，仅能改库 | 新增 `PUT /api/v1/products/{sku}/status` 在 `ON_SALE` / `OFF_SALE` 间幂等切换；下架仅拦新下单/预览，已下单支付/取消/退款照常 | 运营端 / 新下单用户 | `⚠️ 需确认` |
| `B-3` | 下单与下单预览限购校验 | 仅校验单笔上限 `maxQuantityPerOrder` | 对 `perUserLimit > 0` 商品追加校验「历史有效购买件数 + 本次数量 ≤ `perUserLimit`」，超限抛 `409 PURCHASE_LIMIT_EXCEEDED`（零 RPC/写库） | 限购 SKU 下单/预览方 | `⚠️ 需确认` |
| `B-4` | 下单期间商品被并发下架 | `deductStockAboveSafety` 返回 0 统一报 `INSUFFICIENT_STOCK` | 退券补偿后复查商品状态：已下架精准报 `409 PRODUCT_OFF_SALE`，仍在售报 `409 INSUFFICIENT_STOCK` | 并发下单调用方 | `供知情` |

### 1.2 对外契约与数据结构变更清单（不可逆命名，编码前确认）

| 契约类型 | 精确标识 / 路径 / 表名 | 新增或变更项（名称、类型、约束摘要） | 兼容性说明 |
| :--- | :--- | :--- | :--- |
| `HTTP 接口` | `PUT /api/v1/products/{sku}/status` | 入参 `UpdateProductStatusRequest{status: String @NotBlank, ON_SALE\|OFF_SALE}` → 出参 `Result<Product>`（幂等） | 纯新增入口，沿用 `ProductController` 路径风格 |
| `请求/响应字段` | `CreateProductRequest` / `Product` | 新增 `perUserLimit`（`Integer`，建品 `@Min(0)`，空落 `0`；`0`/`NULL` 均视为不限购） | 纯增量字段，旧客户端可忽略 |
| `错误码` | `ErrorCode.PURCHASE_LIMIT_EXCEEDED` | HTTP `409`，文案「超过该商品单用户累计限购数量」（明细含限购值/已购数/本次数） | 新增错误码，需通知前端/调用方适配 |
| `DDL / 表列` | `t_product` / `t_order` | `t_product.per_user_limit INT NOT NULL DEFAULT 0`；`t_order` 增索引 `idx_order_user_sku_status(user_id, sku, status)` | 先执行迁移脚本再发布，老数据默认 0 无需回填 |

---

## 2. 核心验证用例与边界确认（8 条，分级前置拍板）

| 编号 | 重要度 | 验证方式 | 场景与触发动作（Given / When） | 期望结果与无副作用约束（Then） |
| :--- | :-: | :-: | :--- | :--- |
| `AC-1` | `核心` | `单测+verify` | 建品分别传 `perUserLimit=null`、`2`、`-1`；随后查询商品列表与详情 | `null` 落 `0`、`2` 落 `2`，查询均返回 `perUserLimit`；`-1` 抛 `400 PARAM_INVALID` 且零落库 |
| `AC-2` | `核心` | `单测+verify` | `PUT /api/v1/products/{sku}/status` 切换 `ON_SALE → OFF_SALE → ON_SALE`、重复设同态、传不存在 SKU 或非法状态 `DELETED` | 正常与重复设同态均返回最新 `Product`；不存在抛 `404 PRODUCT_NOT_FOUND`、非法值抛 `400 PARAM_INVALID`（零写库） |
| `AC-3` | `核心` | `单测+verify` | 商品切为 `OFF_SALE` 后，发起新下单/预览、同幂等键重试，以及对下架前已建订单执行支付/取消/退款 | 新下单与预览抛 `409 PRODUCT_OFF_SALE`（零 RPC/写库）；幂等重试返回原单；存量订单支付/取消（含补库）/退款均正常完成 |
| `AC-4` | `核心` | `单测+verify` | 商品 `perUserLimit=3`，用户有效已购 `1` 件，分别以 `qty=2` 与 `qty=3` 调用 `createOrder` 与 `previewOrder` | `qty=2`（`1+2=3`）均放行；`qty=3`（`1+3=4`）均抛 `409 PURCHASE_LIMIT_EXCEEDED`，**零 RPC、零扣库存、零写库、零发 MQ** |
| `AC-5` | `核心` | `单测+verify` | 用户同 SKU 含 `PAID`、未超时 `PENDING_PAYMENT`、`expiresAt=NULL` 待支付、已超时 `PENDING_PAYMENT`、`CANCELLED`、`REFUNDED` | 仅统计前 3 类（按 Q-1）；取消/超时/退款后释放额度；不同用户或不同 SKU 购买量互不干扰 |
| `AC-6` | `一般` | `单测` | 商品 `perUserLimit` 为 `0` 或 `NULL`，执行 `createOrder` 与 `previewOrder` | 跳过历史购买聚合查询（不调 `sumUserValidSkuQuantity`），存量逻辑零额外开销 |
| `AC-7` | `核心` | `单测` | 下单前置校验 `ON_SALE` 并已核销优惠券，但 `deductStockAboveSafety` 返回 `0`（商品期间被并发下架 vs 库存被抢空） | 按同一 `orderNo` 幂等退券且不插订单；复查已下架抛 `409 PRODUCT_OFF_SALE`，仍在售抛 `409 INSUFFICIENT_STOCK` |
| `AC-8` | `一般` | `审计+verify` | 核对 `sql/migration_20261213_product_purchase_limit.sql` 与 `sql/init.sql` | 表列定义与索引完全一致；种子商品默认 `per_user_limit=0`，不破坏既有验证剧本 |

---

## 3. 存量代码影响面与调用点分析（源码实查 + 可点击链接）

| 存量组件 / 表 / 方法 | 现有调用点（可点击直达源码） | 改动类型 | 对存量业务的真实影响与应对策略 | 风险 |
| :--- | :--- | :--- | :--- | :-: |
| `t_product` / `t_order` | [ProductMapper.xml:L1](../../../../order-service/src/main/resources/mapper/ProductMapper.xml#L1)、[OrderMapper.xml:L1](../../../../order-service/src/main/resources/mapper/OrderMapper.xml#L1) | 改表+增索引 | 新版读写 `per_user_limit`，**必须先执行迁移脚本再发布**；新列 `DEFAULT 0` 无需刷数 | 🟡 中 |
| `ProductService#createProduct` | [ProductController.java:L45](../../../../order-service/src/main/java/com/company/orderhub/controller/ProductController.java#L45) | 增量字段 | 补写 `perUserLimit`（空默认 `0`），不改变原有入参必填项与返回值结构 | 🟢 低 |
| `OrderService#createOrder` / `#previewOrder` | [OrderController.java:L40](../../../../order-service/src/main/java/com/company/orderhub/controller/OrderController.java#L40)、[OrderController.java:L45](../../../../order-service/src/main/java/com/company/orderhub/controller/OrderController.java#L45) | 逻辑增强 | `ON_SALE` 校验后追加限购校验（不限购直接跳过）；扣库存返回 0 时复查下架状态精准报错；幂等命中在最前不受影响 | 🟡 中 |
| `OrderService#payOrder` / `#cancelOrder` / `#refundOrder` | [OrderController.java:L68](../../../../order-service/src/main/java/com/company/orderhub/controller/OrderController.java#L68)、[L73](../../../../order-service/src/main/java/com/company/orderhub/controller/OrderController.java#L73)、[L84](../../../../order-service/src/main/java/com/company/orderhub/controller/OrderController.java#L84) | 验证不受影响 | 实查均不校验 `product.status`（`restoreStock` 仅按 `sku` 回补），无需改动即可满足下架后存量单不受影响 | 🟢 低 |
| `ProductMapper#deductStock` | [ProductService.java:L77](../../../../order-service/src/main/java/com/company/orderhub/service/ProductService.java#L77) | 不改动 | 保持人工调库原有语义（不涉及本次改动） | 🟢 低 |

---

## 4. 变更全景图与核心流程

```mermaid
flowchart LR
    PC["ProductController (+PUT /status)"]:::mod --> PS["ProductService (+updateStatus)"]:::mod
    PS --> PM["ProductMapper (+updateStatus)"]:::mod
    OC["OrderController"]:::reuse --> OS["OrderService (+validatePurchaseLimit)"]:::mod
    OS --> OM["OrderMapper (+sumUserValidSkuQuantity)"]:::mod
    OS --> PM2["deductStockAboveSafety"]:::reuse
    OS --> GW["PricingRiskRpcGateway"]:::reuse
    PM --> DB[("t_product.per_user_limit")]:::new
    OM --> DB2[("t_order + idx_order_user_sku_status")]:::new

    classDef new fill:#dafbe1,stroke:#1a7f37,color:#116329
    classDef mod fill:#fff8c5,stroke:#9a6700,color:#6f4200
    classDef reuse fill:#f6f8fa,stroke:#57606a,color:#24292f
```

> 图例：🟢 新增 ｜ 🟡 修改 ｜ ⚪ 复用既有组件

```mermaid
sequenceDiagram
    participant Client
    participant OS as OrderService
    participant DB as MySQL
    participant RPC as pricing-risk
    Client->>OS: createOrder(userId, idemKey, req)
    OS->>DB: 查幂等单(命中直接返回) -> 查商品 & ON_SALE
    alt product.perUserLimit > 0
        OS->>DB: sumUserValidSkuQuantity(userId, sku, now)
        alt purchased + qty > perUserLimit
            OS-->>Client: 409 PURCHASE_LIMIT_EXCEEDED（零 RPC/写库）
        end
    end
    OS->>RPC: checkRisk -> calculatePrice(核销券)
    OS->>DB: deductStockAboveSafety(sku, qty) [WHERE status='ON_SALE']
    alt updated == 0
        OS->>RPC: releaseCouponSafely(couponCode, orderNo)
        OS->>DB: 复查商品状态 -> OFF_SALE 抛 409 PRODUCT_OFF_SALE / 否则 INSUFFICIENT_STOCK
    else updated == 1
        OS->>DB: insert(order) & afterCommit 发 ORDER_CREATED
        OS-->>Client: 201 Order
    end
```

---

## 5. 核心风险核对与 Out of Scope

| 风险维度 | 本次设计结论与保障机制 |
| :--- | :--- |
| **事务边界** | `ProductService#updateStatus` 标注 `@Transactional(rollbackFor = Exception.class)`；`createOrder` 沿用既有事务边界与 `afterCommit` 发 MQ，限购聚合为只读前置校验，不延长锁持有时间。 |
| **并发与幂等** | 切换上下架接口为目标态幂等更新；并发下架由 `deductStockAboveSafety` 的 `AND status = 'ON_SALE'` 原子拦截并补偿退券；同幂等键重试由 `uk_user_idempotency` 兜底（不同幂等键毫秒级并发说明见 Q-2）。 |
| **性能与兼容** | `t_order` 新增复合索引 `idx_order_user_sku_status(user_id, sku, status)` 覆盖限购聚合；不限购商品跳过聚合 SQL；先执行迁移脚本再发布应用，代码回滚无害。 |

> **本次不涉及**：缓存一致性、MQ 事件结构变更、`pricing-risk-service` 改动、新增 Maven 依赖。
> **Out of Scope**：不新增运营 RBAC/权限拦截器改造（沿用 `ProductController` 现状）；不新增单独修改既有商品 `perUserLimit` 的接口；不改动人工调库 `adjustStock` 对下架商品的既有行为；不新增用户限购独立配额表（除非 Q-2 选 B）。

---

## 附录（折叠备查，按需展开）

<details>
<summary>展开查看：关键设计决策（D-1..D-5，已对齐/默认推荐技术选型，供备案与追溯）</summary>

### `D-1` 限购列命名为 `t_product.per_user_limit`（`INT NOT NULL DEFAULT 0`）
- **选择**：列名与 `t_coupon.per_user_limit` 保持同仓命名一致，建品缺省落 `0`，业务判读兼容 `null || <= 0` 均为不限购。
- **备选（放弃原因）**：允许列存 `NULL` 区分不限购 — 易出现 `0` 与 `NULL` 双语义混用；`NOT NULL DEFAULT 0` 与既有 `safety_stock` 风格完全一致。
- **代价与关联**：关联 `B-1`，所有老数据迁移自动取 `0` 不限购。

### `D-2` 上下架采用目标态幂等接口 `PUT /api/v1/products/{sku}/status`
- **选择**：显式传入目标状态 `{ "status": "ON_SALE" | "OFF_SALE" }`，重复提交幂等返回 200 及最新 `Product`。
- **备选（放弃原因）**：无参 `POST /toggle` 翻转接口 — 网络超时重试会导致状态翻转两次，非幂等风险高。
- **代价与关联**：关联 `B-2`，与现有 `PUT /api/v1/products/{sku}/stock` 风格完全统一。

### `D-3` 独立业务错误码 `PURCHASE_LIMIT_EXCEEDED`（HTTP 409）
- **选择**：新增 `ErrorCode.PURCHASE_LIMIT_EXCEEDED("PURCHASE_LIMIT_EXCEEDED", 409, ...)`，与单笔上限 `400 QUANTITY_LIMIT_EXCEEDED` 语义清晰隔离。
- **备选（放弃原因）**：复用 `QUANTITY_LIMIT_EXCEEDED` — 前端无法区分「超过系统单笔 20 件上限」与「超过该商品单用户累计限购」。
- **代价与关联**：关联 `B-3`，`order-common` 需与 `order-service` 同批构建发布。

### `D-4` `createOrder` 与 `previewOrder` 共享前置限购校验，位于 `ON_SALE` 后、RPC/库存校验前
- **选择**：抽取 `OrderService#validatePurchaseLimit`，用 `long` 累加防整型溢出，超限立即拒绝且零下游 RPC/写库副作用。
- **备选（放弃原因）**：在 `previewOrder` 返回 200 + 提示字段 — 需求明确要求 `previewOrder` 超限时返回明确业务错误码，且与 `PRODUCT_OFF_SALE`/`INSUFFICIENT_STOCK` 保持同一抛错契约。
- **代价与关联**：关联 `B-3`，`perUserLimit <= 0` 时零查询开销。

### `D-5` `deductStockAboveSafety` 返回 0 时复查商品下架状态
- **选择**：退券补偿后复查 `productMapper.selectOne`，若已被并发下架则抛 `409 PRODUCT_OFF_SALE`，否则抛 `409 INSUFFICIENT_STOCK`。
- **备选（放弃原因）**：统一抛 `INSUFFICIENT_STOCK` — 并发下架场景误导用户与排查人员。
- **代价与关联**：关联 `B-4`，仅在扣减失败异常分支多 1 次主键/唯一键点查，正常路径零开销。

</details>

<details>
<summary>展开查看：数据表 / 接口 / 上线顺序速览（完整契约见 `ai/spec.md`）</summary>

- **数据变更摘要**：`t_product` 增列 `per_user_limit INT NOT NULL DEFAULT 0`；`t_order` 增索引 `idx_order_user_sku_status(user_id, sku, status)`；同步更新 `sql/init.sql` 与 `sql/migration_20261213_product_purchase_limit.sql`。
- **接口与契约摘要**：`PUT /api/v1/products/{sku}/status`（切换上下架）；`POST /api/v1/products` 与 `GET /api/v1/products[/{sku}]` 增量支持 `perUserLimit`；`createOrder` / `previewOrder` 超限返回 `409 PURCHASE_LIMIT_EXCEEDED`。
- **发布与验证要点**：先在 MySQL 执行迁移脚本，再重启 `order-service`（`order-common` 随同打包）；可按需执行 `/verify` 端到端验证建品限购、上下架与存量单支付/取消/退款闭环。

</details>
