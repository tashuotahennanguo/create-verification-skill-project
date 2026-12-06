# 执行契约（Spec）：商品安全库存 + 待支付订单超时失效 + 批量超时关单

- **对应技术方案**：`../design.md`（继承决策编号 `D-1..D-6` 与行为变化 `B-1..B-7`）
- **适用仓库宪章**：`CONSTITUTION.md`、`RULE.md`（`RULE-JSON-01` / `RULE-SEC-01` / `RULE-TX-01`）

---

## 1. 精确代码契约

### 1.1 涉及模块与文件清单

| 模块 | 文件路径 | 操作 | 关联决策 | 职责说明 |
| :--- | :--- | :--- | :--- | :--- |
| `sql` | `sql/init.sql` | 修改 | `D-1, D-2` | `t_product.safety_stock`、`t_order.expires_at` + 复合索引 |
| `sql` | `sql/migration_20261206_safety_stock_order_expiry.sql` | 新增 | `D-1, D-2` | 存量库增量迁移脚本 |
| `order-common` | `src/main/java/com/company/common/api/ErrorCode.java` | 修改 | `D-3` | 新增 `ORDER_EXPIRED`（409） |
| `order-service` | `src/main/java/com/company/orderhub/entity/Product.java` | 修改 | `D-1` | 新增 `safetyStock` |
| `order-service` | `src/main/java/com/company/orderhub/entity/Order.java` | 修改 | `D-2` | 新增 `expiresAt` |
| `order-service` | `src/main/java/com/company/orderhub/dto/CreateProductRequest.java` | 修改 | `D-1` | 新增可选 `safetyStock`（`@Min(0)`） |
| `order-service` | `src/main/java/com/company/orderhub/service/ProductService.java` | 修改 | `D-1` | `createProduct` 落库安全库存；`adjustStock` 保持不变 |
| `order-service` | `src/main/java/com/company/orderhub/mapper/ProductMapper.java` | 修改 | `D-1` | 新增 `deductStockAboveSafety` |
| `order-service` | `src/main/resources/mapper/ProductMapper.xml` | 修改 | `D-1` | 新增安全库存扣减 SQL |
| `order-service` | `src/main/java/com/company/orderhub/mapper/OrderMapper.java` | 修改 | `D-2, D-3, D-4, D-5` | 新增/调整 4 个方法签名 |
| `order-service` | `src/main/resources/mapper/OrderMapper.xml` | 修改 | `D-2, D-3, D-4, D-5` | 幂等查询补列、条件支付、聚合、扫描与 CAS 关单 |
| `order-service` | `src/main/java/com/company/orderhub/service/OrderService.java` | 修改 | `D-1..D-5` | 下单/预览/支付/聚合/关单编排/时间线摘要 |
| `order-service` | `src/main/java/com/company/orderhub/service/ExpiredOrderCloser.java` | 新增 | `D-5` | 单笔关单独立事务（CAS + 回补库存） |
| `order-service` | `src/main/java/com/company/orderhub/controller/OrderController.java` | 修改 | `D-5, D-6` | 新增 `POST /close-expired` |
| `order-service` | `src/test/java/com/company/orderhub/service/ProductServiceTest.java` | 新增 | `D-1` | 安全库存创建与调库语义单测 |
| `order-service` | `src/test/java/com/company/orderhub/service/OrderServiceTest.java` | 修改 | `D-1..D-6` | 补 AC 单测并适配新构造器/方法签名 |
| `order-service` | `src/test/java/com/company/orderhub/service/ExpiredOrderCloserTest.java` | 新增 | `D-5` | CAS 命中/未命中的回补语义单测 |

### 1.2 接口 / 方法签名与 DTO 契约

#### 1.2.1 新增对外接口

- **对外接口**：`POST /api/v1/orders/close-expired`（鉴权：`AuthInterceptor` 拦截 `/api/v1/orders/**`，需 `Authorization: Bearer demo-token-<userId>` 或 `X-User-Id`）
- **查询参数**：`limit`：`int`，`@RequestParam(defaultValue = "50")`，合法范围 `1..200`，越界抛 `BizException(ErrorCode.PARAM_INVALID, "limit 必须在 1..200 之间")`
- **业务动作**：扫描 `PENDING_PAYMENT` 且 `expires_at IS NOT NULL AND expires_at <= now` 的订单（按 `expires_at ASC, id ASC`，最多 `limit` 笔），逐笔关闭
- **响应结构**：`Result<Integer>`，`data` = 本次实际关闭笔数（CAS 成功笔数，失败/跳过不计）
- **Controller 签名**：
  - `Result<Integer> OrderController.closeExpiredOrders(@RequestParam(defaultValue = "50") int limit)`

#### 1.2.2 DTO / Entity 变更

- **`CreateProductRequest`** 新增字段：
  - `safetyStock`：`Integer`，可选（可空），`@Min(value = 0, message = "安全库存不能为负数")`；`null` 落库为 `0`
- **`Product`** 新增字段：`private Integer safetyStock;`（映射 `safety_stock`）
- **`Order`** 新增字段：`private LocalDateTime expiresAt;`（映射 `expires_at`）
- **响应体（纯增量）**：`GET /api/v1/products/**` 的 `Product` 多返回 `safetyStock`；`GET /api/v1/orders/**`、创建/支付/取消/退款返回的 `Order` 多返回 `expiresAt`。

#### 1.2.3 核心 Service / Mapper 方法签名

```java
// OrderService（新增依赖 ExpiredOrderCloser，构造器参数顺序：紧跟 pricingRiskRpcGateway 之后或末尾均可，全仓统一即可）
int OrderService.closeExpiredOrders(int limit);          // 无 @Transactional
Order OrderService.createOrder(String userId, String idempotencyKey, CreateOrderRequest request); // 修改
OrderPreviewResponse OrderService.previewOrder(String userId, CreateOrderRequest request);        // 修改
Order OrderService.payOrder(String userId, String orderNo);                                       // 修改

// ExpiredOrderCloser（新增 @Service）
@Transactional(rollbackFor = Exception.class)
boolean ExpiredOrderCloser.closeOne(Order order, LocalDateTime now);

// ProductMapper
int ProductMapper.deductStockAboveSafety(@Param("sku") String sku, @Param("quantity") int quantity);

// OrderMapper
Order selectByUserAndIdempotencyKey(...);                     // SQL 列清单补 expires_at
Long sumRecentValidOrderAmountCents(@Param("userId") String userId,
                                    @Param("since") LocalDateTime since,
                                    @Param("now") LocalDateTime now);
int updateStatusToPaidIfNotExpired(@Param("orderNo") String orderNo, @Param("now") LocalDateTime now);
List<Order> selectExpiredPendingOrders(@Param("now") LocalDateTime now, @Param("limit") int limit);
int cancelExpiredIfPending(@Param("orderNo") String orderNo, @Param("now") LocalDateTime now);
```

#### 1.2.4 `OrderService` 关键行为契约

1. `createOrder`：
   - 扣库存改为 `productMapper.deductStockAboveSafety(sku, quantity)`（`deductStock` 不得在本方法出现）；
   - 落库前 `order.setExpiresAt(LocalDateTime.now().plusMinutes(properties.getRules().getAutoCancelMinutes()))`；
   - `expires_at` 不参与幂等判断；幂等命中直接返回既有订单（可能已超时，由支付侧拦截）。
2. `previewOrder`：可售量 `long available = (long) stock - (safetyStock == null ? 0 : safetyStock);`，`available < quantity` 抛 `INSUFFICIENT_STOCK`（在 RPC 之前，无任何副作用）。
3. `payOrder`：
   - 先 `getOrder(userId, orderNo)`（保持归属校验与 404 语义）；
   - 以 `orderMapper.updateStatusToPaidIfNotExpired(orderNo, now)` 作为唯一成功闸门（`now = LocalDateTime.now()`）；
   - 影响行数 `0` 时：取**当前时刻** `LocalDateTime.now()` 与订单快照 `expiresAt` 比较，`expiresAt != null && !当前时刻.isBefore(expiresAt)` → 抛 `ORDER_EXPIRED`；否则抛 `INVALID_ORDER_STATUS`（保持原文案）；
   - 成功后才 `publishAfterCommit(order, "ORDER_PAID")`。
4. `closeExpiredOrders(int limit)`：
   - 校验 `limit` 范围 → 取 `now` 一次 → `selectExpiredPendingOrders(now, limit)`；
   - 逐笔 `try { if (!expiredOrderCloser.closeOne(order, now)) continue; } catch (Exception ex) { log.error(...) ; continue; }`；
   - 仅在 `closeOne` 返回 `true`（其事务已提交）后，按顺序执行：`order.setStatus("CANCELLED")` → `pricingRiskRpcGateway.releaseCouponSafely(order.getCouponCode(), order.getOrderNo())` → `publishAfterCommit(order, "ORDER_EXPIRED")` → `closed++`；
   - 方法本身**不得**标注 `@Transactional`。
5. `ExpiredOrderCloser#closeOne`：先 `orderMapper.cancelExpiredIfPending(orderNo, now)`；返回 `0` 直接 `return false`（不改库存）；返回 `1` 后 `productMapper.restoreStock(order.getSku(), order.getQuantity())` 并 `return true`。
6. `summarize` 新增：`case "ORDER_EXPIRED" -> "订单超时关闭";`

### 1.3 错误码与异常契约

| 触发条件 | 抛出异常 / ErrorCode | HTTP 状态 | 错误文案要求 |
| :--- | :--- | :--- | :--- |
| 支付已超时订单（`expires_at != null && now >= expires_at`） | `BizException(ErrorCode.ORDER_EXPIRED)` | `409` | `订单已超时，无法支付: <orderNo>` |
| 支付时条件更新未命中且订单未超时（非 `PENDING_PAYMENT` 等） | `BizException(ErrorCode.INVALID_ORDER_STATUS)` | `409` | 保持既有文案 |
| `close-expired` 的 `limit` 不在 `1..200` | `BizException(ErrorCode.PARAM_INVALID)` | `400` | `limit 必须在 1..200 之间` |
| 下单可售量不足（`stock - safety_stock < quantity`） | `BizException(ErrorCode.INSUFFICIENT_STOCK)` | `409` | 保持既有文案 |
| `safetyStock < 0` | Bean Validation → `PARAM_INVALID` | `400` | `safetyStock: 安全库存不能为负数` |

`ErrorCode` 新增（位置：`INVALID_ORDER_STATUS` 之后）：

```java
ORDER_EXPIRED("ORDER_EXPIRED", 409, "订单已超时"),
```

### 1.4 数据层 / DDL / SQL 契约

#### 1.4.1 DDL（`sql/init.sql` 同步修改）

```sql
-- t_product：stock 之后
`safety_stock` INT NOT NULL DEFAULT 0 COMMENT '安全库存（下单可售量 = stock - safety_stock）',

-- t_order：status 之后
`expires_at` DATETIME DEFAULT NULL COMMENT '待支付超时时间，NULL 表示永久有效（历史订单兼容）',

-- t_order 索引追加
KEY `idx_order_status_expires` (`status`, `expires_at`)
```

#### 1.4.2 增量迁移脚本 `sql/migration_20261206_safety_stock_order_expiry.sql`（完整内容）

```sql
-- 存量库一次性迁移脚本：商品安全库存 + 待支付订单超时时间
-- 执行示例: mysql -u root -p < sql/migration_20261206_safety_stock_order_expiry.sql

USE `order_hub`;

ALTER TABLE `t_product`
  ADD COLUMN `safety_stock` INT NOT NULL DEFAULT 0
    COMMENT '安全库存（下单可售量 = stock - safety_stock）' AFTER `stock`;

ALTER TABLE `t_order`
  ADD COLUMN `expires_at` DATETIME DEFAULT NULL
    COMMENT '待支付超时时间，NULL 表示永久有效（历史订单兼容）' AFTER `status`,
  ADD KEY `idx_order_status_expires` (`status`, `expires_at`);
```

#### 1.4.3 Mapper XML（关键 SQL）

```xml
<!-- ProductMapper.xml 新增 -->
<update id="deductStockAboveSafety">
    UPDATE t_product
    SET stock = stock - #{quantity}
    WHERE sku = #{sku}
      AND status = 'ON_SALE'
      AND stock - safety_stock &gt;= #{quantity}
</update>

<!-- OrderMapper.xml：selectByUserAndIdempotencyKey 列清单补 expires_at（status 之后） -->

<!-- OrderMapper.xml 修改 -->
<select id="sumRecentValidOrderAmountCents" resultType="java.lang.Long">
    SELECT COALESCE(SUM(total_amount_cents), 0)
    FROM t_order
    WHERE user_id = #{userId}
      AND created_at &gt;= #{since}
      AND (
        status = 'PAID'
        OR (status = 'PENDING_PAYMENT' AND (expires_at IS NULL OR expires_at &gt; #{now}))
      )
</select>

<!-- OrderMapper.xml 新增 -->
<update id="updateStatusToPaidIfNotExpired">
    UPDATE t_order
    SET status = 'PAID'
    WHERE order_no = #{orderNo}
      AND status = 'PENDING_PAYMENT'
      AND (expires_at IS NULL OR expires_at &gt; #{now})
</update>

<select id="selectExpiredPendingOrders" resultType="com.company.orderhub.entity.Order">
    SELECT id, order_no, idempotency_key, user_id, sku, product_name,
           quantity, unit_price_cents, original_amount_cents, discount_amount_cents,
           total_amount_cents, coupon_code, status, expires_at, remark, created_at, updated_at
    FROM t_order
    WHERE status = 'PENDING_PAYMENT'
      AND expires_at IS NOT NULL
      AND expires_at &lt;= #{now}
    ORDER BY expires_at ASC, id ASC
    LIMIT #{limit}
</select>

<update id="cancelExpiredIfPending">
    UPDATE t_order
    SET status = 'CANCELLED'
    WHERE order_no = #{orderNo}
      AND status = 'PENDING_PAYMENT'
      AND expires_at IS NOT NULL
      AND expires_at &lt;= #{now}
</update>
```

#### 1.4.4 配置

- 复用既有 `order-hub.rules.auto-cancel-minutes`（默认 `30`，`OrderHubProperties.Rules` 已存在），**不新增配置项**。
- 种子数据（商品/订单/优惠券）**不得修改**，避免破坏现有 `/verify` 基线断言。

---

## 2. 业务规则与不变量（Invariants）

1. 下单可售量口径唯一：`stock - safety_stock >= quantity`，且只能由 `deductStockAboveSafety` 原子执行；`createOrder` 中不得出现 `deductStock`（`D-1 / B-1`）。
2. 人工调库语义不变：`ProductService#adjustStock` 的扣减只允许 `deductStock`（条件 `stock >= delta`），不得引入 `safety_stock`；`stock` 可被调至低于 `safety_stock`，只要 `stock >= 0`（`D-1 / B-2`）。
3. 支付成功条件唯一：`status = 'PENDING_PAYMENT' AND (expires_at IS NULL OR expires_at > now)`，由单条 SQL 条件更新保证；失败路径不得产生任何写操作或事件（`D-3 / B-4`）。
4. 近 24h 风控聚合：`PAID` 全额计入；`PENDING_PAYMENT` 仅当 `expires_at IS NULL` 或 `expires_at > now` 计入；其余状态不计入（`D-4 / B-5`）。
5. 关单仅针对 `PENDING_PAYMENT AND expires_at IS NOT NULL AND expires_at <= now`；`expires_at IS NULL` 的历史待支付单永不被扫描、永不被自动关闭，且仍可支付（`D-2 / B-3`）。
6. 每笔关单必须由 CAS 影响行数 `= 1` 证明独占成功，之后才回补库存；同一订单不得回补两次（`D-5`）。
7. 批量关单的退券 RPC 与 MQ 发布必须发生在 `closeOne` 事务提交之后、且在 `closeExpiredOrders`（无事务）方法体内；任何单笔异常必须捕获并继续，不得中断整批（`D-5 / B-6`）。
8. 关单成功后时间线摘要必须为中文「订单超时关闭」（`B-6 / B-7`）。
9. 所有新增 SQL 一律 `#{}` 绑定、禁止 `${}`；金额使用 `Long` 分，时间使用 `LocalDateTime`。
10. `Entity / Mapper 接口 / Mapper XML / sql/init.sql / migration` 五处字段与列必须一致（`safety_stock`、`expires_at`）。

---

## 3. 可验证验收标准（Acceptance Criteria）

> 每条 AC 必须有对应 `@DisplayName("AC-x: ...")` 单测（或明确标注的静态/实测核对点）。

- **AC-1（下单走安全库存扣减）**｜来源：`D-1, B-1`
  - **Given**：商品 `SKU-1001` 在售，风控通过，算价成功
  - **When**：`createOrder(userId, key, {sku, quantity=1})`
  - **Then**：调用 `productMapper.deductStockAboveSafety("SKU-1001", 1)`；`verify(productMapper, never()).deductStock(any(), anyInt())`；订单落库成功
- **AC-2（可售量不足补偿）**｜来源：`D-1, B-1`
  - **Given**：`deductStockAboveSafety` 返回 `0`，算价已核销券 `SAVE20`
  - **When**：`createOrder(...)`
  - **Then**：抛 `INSUFFICIENT_STOCK`；以同一 `orderNo` 调用 `releaseCouponSafely("SAVE20", orderNo)`；`orderMapper.insert` 从未调用
- **AC-3（预览可售量不足）**｜来源：`D-1, B-1`
  - **Given**：商品 `stock=5, safetyStock=3`
  - **When**：`previewOrder(..., quantity=3)`
  - **Then**：抛 `INSUFFICIENT_STOCK`，且 `checkRisk` / `calculatePrice` / 任何写操作均未被调用
- **AC-4（预览可售量边界通过）**｜来源：`D-1, B-1`
  - **Given**：商品 `stock=5, safetyStock=3`，`safetyStock=null` 的商品 `stock=5`
  - **When**：分别 `previewOrder(..., quantity=2)` / `quantity=5`
  - **Then**：两次均进入 RPC 编排（`checkRisk` 被调用），无写操作
- **AC-5（创建订单写入过期时间）**｜来源：`D-2, B-3`
  - **Given**：`OrderHubProperties.rules.autoCancelMinutes = 30`（默认）
  - **When**：`createOrder` 成功
  - **Then**：`orderMapper.insert` 捕获的 `Order.expiresAt` 非空，且与调用时刻相差 `30` 分钟（容差 ±60 秒）
- **AC-6（超时支付被拒绝）**｜来源：`D-3, B-4`
  - **Given**：订单 `PENDING_PAYMENT`，`expiresAt = now - 1min`，`updateStatusToPaidIfNotExpired` 返回 `0`
  - **When**：`payOrder`
  - **Then**：抛 `ORDER_EXPIRED`；`orderEventProducer.publish` 从未调用；无其它写操作
- **AC-7（未超时/NULL 订单可支付）**｜来源：`D-3, B-4`
  - **Given**：`PENDING_PAYMENT` 订单 `expiresAt = now + 10min`，以及 `expiresAt = null` 的历史订单；条件更新返回 `1`
  - **When**：`payOrder`
  - **Then**：返回 `PAID` 并发布 `ORDER_PAID`
- **AC-8（非待支付状态支付）**｜来源：`D-3`
  - **Given**：订单 `status=PAID`（`expiresAt` 为 null 或未来），条件更新返回 `0`
  - **When**：`payOrder`
  - **Then**：抛 `INVALID_ORDER_STATUS`（不是 `ORDER_EXPIRED`），无事件
- **AC-9（支付并发闸门参数）**｜来源：`D-3`
  - **Given**：任意待支付订单
  - **When**：`payOrder` 成功
  - **Then**：`updateStatusToPaidIfNotExpired(eq(orderNo), any(LocalDateTime.class))` 被调用恰好一次，且不再调用旧 `updateStatusIfMatch(orderNo, "PENDING_PAYMENT", "PAID")`
- **AC-10（风控聚合口径）**｜来源：`D-4, B-5`
  - **Given**：`sumRecentValidOrderAmountCents` 三分量签名返回 `400000`
  - **When**：`createOrder` / `previewOrder`
  - **Then**：调用参数为 `(userId, since≈now-24h, now≈now)` 且聚合值原样进入 `RiskCheckRequest.recent24hAmountCents`；XML 聚合 SQL 含 `expires_at IS NULL OR expires_at > #{now}` 条件（静态核对，评审确认）
- **AC-11（批量关单逐笔关闭与计数）**｜来源：`D-5, D-6, B-6`
  - **Given**：扫描返回 2 笔候选；`closeOne` 依次返回 `true`、`false`
  - **When**：`closeExpiredOrders(50)`
  - **Then**：返回 `1`；对第 1 笔调用 `releaseCouponSafely` 与 `publish(..., "ORDER_EXPIRED")`，第 2 笔均未调用
- **AC-12（单笔失败隔离）**｜来源：`D-5, B-6`
  - **Given**：扫描返回 2 笔候选；第 1 笔 `closeOne` 抛 `RuntimeException`，第 2 笔返回 `true`
  - **When**：`closeExpiredOrders(50)`
  - **Then**：不抛出异常，返回 `1`；第 2 笔正常退券与发布事件
- **AC-13（退券/事件在关单事务之后）**｜来源：`D-5`
  - **Given**：单笔候选，`closeOne` 返回 `true`
  - **When**：`closeExpiredOrders`
  - **Then**：`InOrder` 校验顺序为 `closeOne → releaseCouponSafely → orderEventProducer.publish`（`ORDER_EXPIRED`）；`OrderService#closeExpiredOrders` 无 `@Transactional` 注解（静态核对）
- **AC-14（limit 边界）**｜来源：`D-6`
  - **Given**：`limit = 0` / `limit = 201`
  - **When**：`closeExpiredOrders(limit)`
  - **Then**：抛 `PARAM_INVALID`；`selectExpiredPendingOrders` 从未调用
- **AC-15（CAS 未命中不回补库存）**｜来源：`D-5`
  - **Given**：`cancelExpiredIfPending` 返回 `0`
  - **When**：`ExpiredOrderCloser.closeOne(order, now)`
  - **Then**：返回 `false`，`restoreStock` 从未调用
- **AC-16（CAS 命中回补库存）**｜来源：`D-5`
  - **Given**：`cancelExpiredIfPending` 返回 `1`，订单 `quantity=2`
  - **When**：`ExpiredOrderCloser.closeOne(order, now)`
  - **Then**：返回 `true`，`restoreStock(sku, 2)` 调用一次
- **AC-17（时间线中文摘要）**｜来源：`B-6, B-7`
  - **Given**：事件日志含 `eventType=ORDER_EXPIRED` 的合法 payload
  - **When**：`getOrderTimeline`
  - **Then**：对应条目 `summary` 为 `订单超时关闭`
- **AC-18（创建商品安全库存）**｜来源：`D-1, B-7`
  - **Given**：`CreateProductRequest.safetyStock` 分别为 `null` 与 `5`
  - **When**：`ProductService.createProduct`
  - **Then**：落库 `Product.safetyStock` 分别为 `0` 与 `5`，`status=ON_SALE`
- **AC-19（调库不受安全库存限制）**｜来源：`D-1, B-2`
  - **Given**：商品 `stock=5, safetyStock=5`
  - **When**：`ProductService.adjustStock(sku, -5)`
  - **Then**：调用 `deductStock(sku, 5)` 而**不是** `deductStockAboveSafety`；`deductStock` 返回 `1` 时正常返回最新商品
- **AC-20（幂等查询带回过期时间）**｜来源：`D-3`
  - **Given**：静态核对（评审确认）
  - **When**：检查 `OrderMapper.xml#selectByUserAndIdempotencyKey`
  - **Then**：显式列清单包含 `expires_at`，避免幂等命中返回的订单丢失过期时间

---

## 4. 编码红线（来自 CONSTITUTION、Ponytail 与 Pitfalls）

- 严格遵守 `CONSTITUTION.md`、`RULE.md`、`java-anti-slop`（`SLOP-01..06`）与 `java-backend-pitfalls`：不新增抽象接口/策略模式、不引入新 Maven 依赖、不改任务范围外文件。
- 写事务一律 `@Transactional(rollbackFor = Exception.class)`；MQ 必须在 `afterCommit` 或事务提交后发送（`RULE-TX-01`）。
- 用户态接口继续通过 `UserContext.getUserId()` + `getOrder` 做归属校验（`RULE-SEC-01`）。
- JSON 一律使用 Jackson `ObjectMapper`（`RULE-JSON-01`）。
- 若实现中遇到本 Spec 未写死的细节需要取舍，必须记录到 `ai/impl-summary.md`《实现决策日志》。
