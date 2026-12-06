# 执行契约（Spec）：优惠券限次/有效期/防重退券 + 近24小时消费风控 + 下单试算预览

- **对应技术方案**：`docs/specs/changes/20261206-coupon-risk-preview/design.md`
- **适用仓库宪章**：`CONSTITUTION.md`
- **团队红线**：`RULE.md`（`RULE-JSON-01` / `RULE-SEC-01` / `RULE-TX-01`）

---

## 1. 精确代码契约

### 1.1 涉及模块与文件清单

| 模块 | 文件路径 | 操作 | 职责说明 |
| :--- | :--- | :--- | :--- |
| `sql` | `sql/init.sql` | `修改` | `t_coupon` 新列 + 新种子；新增 `t_coupon_usage` 建表 |
| `sql` | `sql/migration_20261206_coupon_risk_preview.sql` | `新增` | 存量库一次性迁移脚本（ALTER + CREATE TABLE） |
| `order-common` | `order-common/src/main/java/com/company/common/rpc/RiskCheckRequest.java` | `修改` | 新增 `recent24hAmountCents` |
| `order-common` | `order-common/src/main/java/com/company/common/rpc/PricingCalculateRequest.java` | `修改` | 新增 `dryRun`、`orderNo` |
| `order-common` | `order-common/src/main/java/com/company/common/rpc/PricingCalculateResponse.java` | `修改` | 新增 `couponValid`、`couponMessage` |
| `pricing-risk-service` | `.../pricing/entity/Coupon.java` | `修改` | 新增 `perUserLimit`、`expiresAt` |
| `pricing-risk-service` | `.../pricing/entity/CouponUsage.java` | `新增` | 核销流水实体 |
| `pricing-risk-service` | `.../pricing/mapper/CouponMapper.java` | `修改` | 新增 `selectByCodeForUpdate` |
| `pricing-risk-service` | `.../pricing/mapper/CouponUsageMapper.java` | `新增` | 计数消费、按订单幂等退券 |
| `pricing-risk-service` | `.../pricing/service/PricingRiskService.java` | `修改` | 单日风控、核销有效期/限次/流水、dryRun、幂等退券 |
| `pricing-risk-service` | `pricing-risk-service/src/main/resources/application.yml` | `修改` | 新增 `max-daily-order-cents` |
| `pricing-risk-service` | `.../pricing/service/PricingRiskServiceTest.java` | `修改` | 覆盖 AC-2~AC-11、AC-16 |
| `order-service` | `.../orderhub/mapper/OrderMapper.java` | `修改` | 新增近 24h 聚合方法 |
| `order-service` | `order-service/src/main/resources/mapper/OrderMapper.xml` | `修改` | 新增聚合 SQL |
| `order-service` | `.../orderhub/dto/OrderPreviewResponse.java` | `新增` | 预览响应 DTO |
| `order-service` | `.../orderhub/service/OrderService.java` | `修改` | `createOrder` 改造 + `previewOrder` |
| `order-service` | `.../orderhub/controller/OrderController.java` | `修改` | 新增 `POST /preview` |
| `order-service` | `.../orderhub/service/OrderServiceTest.java` | `修改` | 覆盖 AC-1、AC-12~AC-15 |

**明确不改**：`ErrorCode` 枚举、`Result<T>`、`BizException`、`ProductMapper`/`ProductMapper.xml`、`OrderEventProducer`、`OrderEventConsumer`、`OrderEventLog`、`OrderHubProperties`、`WebMvcConfig`、`AuthInterceptor`、各 `pom.xml`。

### 1.2 RPC 契约（`order-common`）

#### 1.2.1 `RiskCheckRequest`

新增字段（可空，放在 `originalAmountCents` 之后）：

```java
@Min(0)
private Long recent24hAmountCents;
```

- 含义：调用方统计的当前用户近 24 小时有效订单实付累计（分）；`null` 视为 `0`。

#### 1.2.2 `PricingCalculateRequest`

新增字段：

```java
private Boolean dryRun;   // null/false = 真实核销；true = 只读试算
private String orderNo;   // 真实核销必填；试算可为空
```

#### 1.2.3 `PricingCalculateResponse`

新增字段：

```java
private Boolean couponValid;   // 券校验结论；未用券或有效为 true，不可用为 false
private String couponMessage;  // 券不可用原因；有效时为 null
```

所有新增字段均为包装类型/可空，保证旧 JSON 反序列化兼容。

### 1.3 数据层契约

#### 1.3.1 DDL（`sql/init.sql` 与迁移脚本）

`t_coupon` 新列：

```sql
`per_user_limit` INT NOT NULL DEFAULT 1 COMMENT '单用户限用次数'
`expires_at` DATETIME DEFAULT NULL COMMENT '过期时间，NULL 表示永久有效'
```

`t_coupon_usage` 建表（精确字段与索引）：

```sql
CREATE TABLE IF NOT EXISTS `t_coupon_usage` (
  `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `coupon_code` VARCHAR(64) NOT NULL COMMENT '优惠券编码',
  `user_id` VARCHAR(64) NOT NULL COMMENT '使用用户ID',
  `order_no` VARCHAR(64) NOT NULL COMMENT '关联订单号（退券幂等键）',
  `status` VARCHAR(32) NOT NULL DEFAULT 'CONSUMED' COMMENT '状态: CONSUMED, RELEASED',
  `consumed_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '核销时间',
  `released_at` DATETIME DEFAULT NULL COMMENT '退券时间',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_usage_order_no` (`order_no`),
  KEY `idx_usage_coupon_user_status` (`coupon_code`, `user_id`, `status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='优惠券核销流水表';
```

迁移脚本 `sql/migration_20261206_coupon_risk_preview.sql`：

```sql
USE `order_hub`;
ALTER TABLE `t_coupon`
  ADD COLUMN `per_user_limit` INT NOT NULL DEFAULT 1 COMMENT '单用户限用次数' AFTER `remaining_count`,
  ADD COLUMN `expires_at` DATETIME DEFAULT NULL COMMENT '过期时间，NULL 表示永久有效' AFTER `status`;
-- 再执行上面的 CREATE TABLE t_coupon_usage
```

#### 1.3.2 种子数据

`t_coupon` 种子列扩展为 `(code, name, min_order_cents, discount_cents, remaining_count, per_user_limit, status, expires_at)`：

| code | per_user_limit | status | expires_at |
| :--- | :--- | :--- | :--- |
| `SAVE20` | `1` | `ACTIVE` | `NULL` |
| `VIP50` | `1` | `ACTIVE` | `NULL` |
| `EXPIRED10` | `1` | `DISABLED` | `NULL` |
| `EXPIRED20`（新增） | `1` | `ACTIVE` | `'2020-01-01 00:00:00'` |

`ON DUPLICATE KEY UPDATE` 需同步更新 `per_user_limit`、`expires_at`。

#### 1.3.3 Mapper 方法契约

| 方法 | SQL / 说明 |
| :--- | :--- |
| `CouponMapper.selectByCodeForUpdate(String code)` | `SELECT id, code, name, min_order_cents, discount_cents, remaining_count, per_user_limit, status, expires_at, created_at, updated_at FROM t_coupon WHERE code = #{code} FOR UPDATE` |
| `CouponUsageMapper.countConsumed(String couponCode, String userId)` | `SELECT COUNT(*) FROM t_coupon_usage WHERE coupon_code = #{couponCode} AND user_id = #{userId} AND status = 'CONSUMED'` |
| `CouponUsageMapper.releaseByOrderNo(String couponCode, String orderNo)` | `UPDATE t_coupon_usage SET status='RELEASED', released_at=NOW() WHERE order_no=#{orderNo} AND coupon_code=#{couponCode} AND status='CONSUMED'` |
| `OrderMapper.sumRecentValidOrderAmountCents(String userId, LocalDateTime since)` | 见下方 XML |

`OrderMapper.xml` 新增：

```xml
<select id="sumRecentValidOrderAmountCents" resultType="java.lang.Long">
    SELECT COALESCE(SUM(total_amount_cents), 0)
    FROM t_order
    WHERE user_id = #{userId}
      AND status IN ('PENDING_PAYMENT', 'PAID')
      AND created_at &gt;= #{since}
</select>
```

所有参数使用 `#{}`，禁止 `${}`。

### 1.4 核心 Service 方法签名与执行顺序

#### 1.4.1 `PricingRiskService`

```java
public RiskCheckResponse checkRisk(RiskCheckRequest request);

@Transactional(rollbackFor = Exception.class)
public PricingCalculateResponse calculateAndConsumeCoupon(PricingCalculateRequest request);

@Transactional(rollbackFor = Exception.class)
public void releaseCoupon(ReleaseCouponRequest request);
```

构造器新增 `private final CouponUsageMapper couponUsageMapper;`（`@RequiredArgsConstructor` 自动生成）。

**`checkRisk` 顺序（不可调换）**：
1. 黑名单：`blockedUsers.contains(userId)` → `allowed=false, decisionCode="USER_BLACKLISTED"`。
2. 单笔上限：`originalAmountCents > maxSingleOrderCents` → `allowed=false, decisionCode="AMOUNT_LIMIT_EXCEEDED"`。
3. 单日上限：`recent = recent24hAmountCents == null ? 0 : recent24hAmountCents`；`dailyTotal = Math.addExact(recent, originalAmountCents)`；`dailyTotal > maxDailyOrderCents` → `allowed=false, decisionCode="DAILY_AMOUNT_LIMIT_EXCEEDED"`，`reason` 包含上限值。
4. 否则 `allowed=true, decisionCode="PASS"`。

**`calculateAndConsumeCoupon` 顺序**：
1. `originalAmount = Math.multiplyExact(unitPriceCents, quantity.longValue())`。
2. 无券 → 返回 `originalAmount / discount=0 / payable=originalAmount / appliedCouponCode=null / couponValid=true / couponMessage=null`。
3. `code = couponCode.trim()`；`dryRun = Boolean.TRUE.equals(request.getDryRun())`。
4. 取券：`dryRun ? couponMapper.selectOne(eq(code)) : couponMapper.selectByCodeForUpdate(code)`。
5. 券校验（返回第一条失败原因）：
   - `coupon == null || !"ACTIVE".equals(status)` → `优惠券不可用: <code>`；
   - `expiresAt != null && !expiresAt.isAfter(LocalDateTime.now())` → `优惠券已过期: <code>`；
   - `originalAmount < minOrderCents` → `订单金额未达到优惠券使用门槛(<minOrderCents> 分)`。
6. 单用户次数：`limit = perUserLimit == null ? 1 : perUserLimit`；`used = couponUsageMapper.countConsumed(code, userId)`；`used >= limit`：
   - `dryRun` → 返回 `discount=0 / payable=original / applied=null / couponValid=false / couponMessage="优惠券单用户使用次数已达上限: <code>"`；
   - 否则抛 `BizException(COUPON_EXHAUSTED, 同上 message)`。
7. `dryRun` 分支：
   - `remainingCount == null || remainingCount <= 0` → 返回 `couponValid=false, couponMessage="优惠券已核销完毕: <code>"`；
   - 否则返回正常金额 + `appliedCouponCode=code / couponValid=true / couponMessage=null`；**禁止调用 `consumeCoupon` / `couponUsageMapper.insert`**。
8. 真实核销分支：
   - `orderNo` 空白 → `BizException(PARAM_INVALID, "核销优惠券缺少订单号")`；
   - `couponMapper.consumeCoupon(code)` 返回 0 → `BizException(COUPON_EXHAUSTED, "优惠券已核销完毕: <code>")`；
   - 插入 `CouponUsage`：`couponCode=code, userId, orderNo=trim, status="CONSUMED", consumedAt=LocalDateTime.now()`；
   - 返回正常金额 + `couponValid=true`。

**`releaseCoupon` 顺序**：
1. `couponCode = request.getCouponCode().trim()`，`orderNo = request.getOrderNo().trim()`。
2. `int released = couponUsageMapper.releaseByOrderNo(couponCode, orderNo);`
3. `released == 0` → 记录 info 日志后直接返回（**不调用** `couponMapper.releaseCoupon`）。
4. `released == 1` → 调用 `couponMapper.releaseCoupon(couponCode)` 回补一次，记录日志。

#### 1.4.2 `OrderService`

```java
@Transactional(rollbackFor = Exception.class)
public Order createOrder(String userId, String idempotencyKey, CreateOrderRequest request);

public OrderPreviewResponse previewOrder(String userId, CreateOrderRequest request);
```

**`createOrder` 改造点（相对现状）**：
- 幂等、数量、商品、上架校验保持不变。
- `originalAmount` 计算后：
  ```java
  long recent24hAmountCents = recentValidAmount(userId); // orderMapper 聚合，null→0
  String orderNo = generateOrderNo();                    // 前移生成
  ```
- `RiskCheckRequest.builder()` 增加 `.recent24hAmountCents(recent24hAmountCents)`。
- `PricingCalculateRequest.builder()` 增加 `.orderNo(orderNo)`（`dryRun` 不设置，等价 false）。
- 库存扣减失败补偿：`releaseCouponSafely(pricing.getAppliedCouponCode(), orderNo)`（使用真实订单号，**禁止再用常量 `"COMPENSATE-NO-STOCK"`**）。
- 订单插入失败补偿：同样使用 `orderNo`。
- 最终落库的 `order.setOrderNo(orderNo)` 必须与算价 / 补偿使用同一个 `orderNo`。
- 私有方法：`private long recentValidAmount(String userId)`，内部调用 `orderMapper.sumRecentValidOrderAmountCents(userId, LocalDateTime.now().minusHours(24))`，返回 `null ? 0L : value`。

**`previewOrder` 顺序（只读，禁止 `@Transactional`）**：
1. 数量超过 `properties.getRules().getMaxQuantityPerOrder()` → `QUANTITY_LIMIT_EXCEEDED`。
2. `sku = request.getSku().trim()`；查商品：不存在 → `PRODUCT_NOT_FOUND`；非 `ON_SALE` → `PRODUCT_OFF_SALE`；`stock == null || stock < quantity` → `INSUFFICIENT_STOCK`。
3. `originalAmount = Math.multiplyExact(priceCents, quantity.longValue())`。
4. `recent24hAmountCents = recentValidAmount(userId)`。
5. `checkRisk`（携带 `recent24hAmountCents`）。
6. `calculatePrice`（`.dryRun(true)`，`.orderNo` 不设置）。
7. 组装 `OrderPreviewResponse` 并返回；**禁止调用** `deductStock`、`orderMapper.insert`、`releaseCouponSafely`、`publishAfterCommit`。

### 1.5 DTO 契约

`com.company.orderhub.dto.OrderPreviewResponse`（`@Data @Builder @NoArgsConstructor @AllArgsConstructor`）：

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `sku` | `String` | 商品编码 |
| `quantity` | `Integer` | 数量 |
| `originalAmountCents` | `Long` | 预估原价（取算价响应） |
| `discountAmountCents` | `Long` | 预估优惠 |
| `payableAmountCents` | `Long` | 预估实付 |
| `appliedCouponCode` | `String` | 券有效时为券码，否则 `null` |
| `riskAllowed` | `boolean` | 风控是否通过 |
| `riskDecisionCode` | `String` | 风控决策码 |
| `riskReason` | `String` | 风控原因 |
| `couponValid` | `boolean` | 未用券/券有效为 `true` |
| `couponMessage` | `String` | 券不可用原因，有效为 `null` |

### 1.6 接口契约

#### 1.6.1 新增 `POST /api/v1/orders/preview`

- 鉴权：`AuthInterceptor` + `UserContext.getUserId()`（既有 `/api/v1/orders/**` 覆盖）。
- 请求：`@Valid @RequestBody CreateOrderRequest`。
- 响应：`Result<OrderPreviewResponse>`，HTTP 200。
- 业务失败语义：
  - 风控拒绝：HTTP 200，`riskAllowed=false` + `riskDecisionCode`/`riskReason`，仍返回金额；
  - 券不可用：HTTP 200，`couponValid=false` + `couponMessage`，`discountAmountCents=0`、`payableAmountCents=originalAmountCents`、`appliedCouponCode=null`；
  - 商品/库存/数量/参数错误：抛既有 `BizException`（404/409/400）。

### 1.7 配置契约

`pricing-risk-service/src/main/resources/application.yml`：

```yaml
pricing-risk:
  max-single-order-cents: 500000
  max-daily-order-cents: 1000000
```

`PricingRiskService` 新增字段 `@Value("${pricing-risk.max-daily-order-cents:1000000}") private long maxDailyOrderCents;`。

### 1.8 错误码契约（不新增枚举）

| 触发条件 | 异常 / 决策 | HTTP | 文案要求 |
| :--- | :--- | :--- | :--- |
| 券不存在/停用/过期/未达门槛 | `BizException(COUPON_INVALID)`（真实核销） | 400 | 含 `不可用` / `已过期` / `门槛` |
| 单用户次数达上限 | `BizException(COUPON_EXHAUSTED)`（真实核销） | 409 | `优惠券单用户使用次数已达上限: <code>` |
| 券余量为 0 | `BizException(COUPON_EXHAUSTED)` | 409 | `优惠券已核销完毕: <code>` |
| 真实核销缺 `orderNo` | `BizException(PARAM_INVALID)` | 400 | `核销优惠券缺少订单号` |
| 单日累计超限 | `RiskCheckResponse(allowed=false, decisionCode="DAILY_AMOUNT_LIMIT_EXCEEDED")` | 业务响应 200；下单链路转 `RISK_REJECTED` 403 | 含单日上限值 |
| 预览商品不存在/下架/库存不足/数量超限 | 既有 `PRODUCT_NOT_FOUND` / `PRODUCT_OFF_SALE` / `INSUFFICIENT_STOCK` / `QUANTITY_LIMIT_EXCEEDED` | 404/409/409/400 | 沿用既有文案 |

---

## 2. 业务规则与不变量（Invariants）

1. 同一订单号在 `t_coupon_usage` 最多一条记录（`uk_usage_order_no`）；真实核销必须写入一条 `status=CONSUMED` 流水。
2. 退券只有在 `t_coupon_usage` 中 `order_no + coupon_code + status='CONSUMED'` 成功更新为 `RELEASED` 且影响行数为 1 时，才允许 `remaining_count + 1`；重复退券不得再次回补。
3. `per_user_limit` 统计口径为「该 `coupon_code` + `user_id` 下 `status='CONSUMED'` 的流水数」；`RELEASED` 不占用额度。
4. `expires_at IS NULL` 表示永久有效；`expires_at <= 当前时间` 视为过期。
5. `dryRun=true` 的算价必须零写副作用：不更新 `t_coupon`、不写 `t_coupon_usage`。
6. 预览接口必须零写副作用：不改库存、不写券/流水、不落订单、不发 MQ。
7. 近 24 小时聚合只统计当前 `user_id` 下 `status IN ('PENDING_PAYMENT','PAID')` 且 `created_at >= now-24h` 的订单，金额取 `total_amount_cents`。
8. 单日风控比较口径：`近24h累计 + 本次原价 > maxDailyOrderCents` 即拒绝；等于上限通过。
9. 真实核销与退券必须在 `@Transactional(rollbackFor = Exception.class)` 内完成券与流水的原子变更。
10. 下单的库存补偿与落库补偿必须使用本次生成的同一个真实 `orderNo`。
11. 预览只能读取商品、聚合金额并调用两次只读 RPC；不得调用任何写 Mapper / MQ。

---

## 3. 可验证验收标准（Acceptance Criteria）

> 每条 AC 必须映射到至少一个单元测试或验证步骤。

### AC-1（下单：近 24h 聚合下传 + orderNo 前移）
- **Given**：商品 `SKU-1001` 单价 `49900`、库存充足；`orderMapper.sumRecentValidOrderAmountCents(userId, any())` 返回 `400000`；风控与算价均通过。
- **When**：`createOrder("buyer-1", "idem-1", {sku:SKU-1001, quantity:2})`。
- **Then**：捕获 `RiskCheckRequest`，其 `recent24hAmountCents == 400000`、`originalAmountCents == 99800`；捕获 `PricingCalculateRequest`，其 `orderNo` 非空且以下划线/大写订单号格式、`dryRun` 不为 `true`；订单落库使用的 `orderNo` 与算价请求一致。

### AC-2（单日风控上限）
- **Given**：`maxDailyOrderCents = 1000000`。
- **When**：`recent24hAmountCents = 950000`、`originalAmountCents = 100000`（合计 `1050000`）。
- **Then**：`allowed=false`、`decisionCode="DAILY_AMOUNT_LIMIT_EXCEEDED"`、`reason` 含 `1000000`。
- **When2**：`recent24hAmountCents = 900000`、`originalAmountCents = 100000`（合计等于上限）。
- **Then2**：`allowed=true`、`decisionCode="PASS"`。
- **When3**：`recent24hAmountCents = null`。
- **Then3**：按 `0` 处理，不抛异常。

### AC-3（黑名单/单笔上限回归）
- **Given**：`blockedUsers = ["blocked-user"]`、`maxSingleOrderCents = 500000`。
- **When**：`blocked-user` 调用；或普通用户 `originalAmountCents = 500001`。
- **Then**：分别返回 `USER_BLACKLISTED`、`AMOUNT_LIMIT_EXCEEDED`，且不进入单日判断。

### AC-4（真实核销：有效期校验）
- **Given**：券 `ACTIVE`、`expiresAt = now-1h`、`perUserLimit=1`、`remainingCount=10`。
- **When**：`dryRun=false` 调用 `calculateAndConsumeCoupon`。
- **Then**：抛 `BizException` 且 `errorCode == COUPON_INVALID`；`verify(couponMapper, never()).consumeCoupon(any())`、`verify(couponUsageMapper, never()).insert(any())`。

### AC-5（真实核销：单用户限次）
- **Given**：券有效、`perUserLimit=1`，`countConsumed(code,userId)=1`。
- **When**：`dryRun=false` 调用。
- **Then**：抛 `BizException` 且 `errorCode == COUPON_EXHAUSTED`，message 含 `单用户使用次数已达上限`；不扣减、不写流水。

### AC-6（真实核销：成功扣减 + 写流水）
- **Given**：券有效、`perUserLimit=1`、`countConsumed=0`、`consumeCoupon` 返回 `1`，请求 `orderNo="ORD-1"`。
- **When**：`dryRun=false` 调用。
- **Then**：返回 `discount=min(discountCents, original)`、`payable=original-discount`、`appliedCouponCode=code`、`couponValid=true`；捕获 `CouponUsage` 断言 `couponCode/userId/orderNo/status=CONSUMED` 且 `consumedAt` 非空。

### AC-7（真实核销：缺 orderNo）
- **Given**：有券、`dryRun=false`、`orderNo` 为空白。
- **When**：调用。
- **Then**：抛 `BizException` 且 `errorCode == PARAM_INVALID`；不扣减、不写流水。

### AC-8（dryRun：有效券只读试算）
- **Given**：券有效、`dryRun=true`。
- **When**：调用。
- **Then**：返回正确 `discount/payable/appliedCouponCode`、`couponValid=true`；`verify(couponMapper, never()).consumeCoupon(any())`、`verify(couponUsageMapper, never()).insert(any())`。

### AC-9（dryRun：券不可用返回结论且零副作用）
- **Given**：券已过期（或达单用户上限、或余量为 0）、`dryRun=true`。
- **When**：调用。
- **Then**：不抛异常；返回 `couponValid=false`、`couponMessage` 非空、`discountAmountCents=0`、`payableAmountCents=originalAmountCents`、`appliedCouponCode=null`；无任何写调用。

### AC-10（退券：首次成功回补）
- **Given**：`releaseByOrderNo(code, orderNo)` 返回 `1`。
- **When**：调用 `releaseCoupon`。
- **Then**：`verify(couponMapper).releaseCoupon(code)` 调用一次。

### AC-11（退券：重复调用 / 券码不匹配不重复回补）
- **Given**：`releaseByOrderNo(code, orderNo)` 返回 `0`（重复退券或 `coupon_code` 不匹配）。
- **When**：调用 `releaseCoupon`。
- **Then**：`verify(couponMapper, never()).releaseCoupon(any())`。

### AC-12（预览：正常返回金额与结论且零副作用）
- **Given**：商品 `SKU-1001` 库存 `50`；聚合返回 `0`；风控 `allowed=true, PASS`；算价 `dryRun` 返回 `original=49900, discount=2000, payable=47900, applied=SAVE20, couponValid=true`。
- **When**：`previewOrder("buyer-1", {sku, quantity:1, couponCode:SAVE20})`。
- **Then**：响应字段与算价一致，`riskAllowed=true`、`couponValid=true`；捕获算价请求 `dryRun == true`；`verify(productMapper, never()).deductStock(...)`、`verify(orderMapper, never()).insert(...)`、`verify(orderEventProducer, never()).publish(...)`、`verify(pricingRiskRpcGateway, never()).releaseCouponSafely(...)`。

### AC-13（预览：风控拒绝返回 200 结论）
- **Given**：风控返回 `allowed=false, decisionCode=DAILY_AMOUNT_LIMIT_EXCEEDED, reason=...`；算价 dryRun 正常返回金额。
- **When**：调用 `previewOrder`。
- **Then**：不抛异常；响应 `riskAllowed=false`、`riskDecisionCode` 正确、金额字段存在；无任何写副作用。

### AC-14（预览：券不可用返回 200 结论）
- **Given**：风控通过；算价 dryRun 返回 `couponValid=false, couponMessage="优惠券已过期: EXPIRED20", discount=0, payable=original, applied=null`。
- **When**：调用 `previewOrder`，`couponCode=EXPIRED20`。
- **Then**：不抛异常；响应 `couponValid=false`、`couponMessage` 非空、`discountAmountCents=0`、`appliedCouponCode=null`；无任何写副作用。

### AC-15（预览：商品/库存/数量边界）
- **Given/When/Then**：
  - 商品不存在 → `PRODUCT_NOT_FOUND`；
  - 商品下架 → `PRODUCT_OFF_SALE`；
  - `stock < quantity` → `INSUFFICIENT_STOCK`；
  - `quantity > maxQuantityPerOrder` → `QUANTITY_LIMIT_EXCEEDED`；
  - 以上均不调用风控/算价 RPC（数量与商品校验在 RPC 之前），且无写副作用。

### AC-16（无券算价回归）
- **Given**：`couponCode` 为空。
- **When**：`calculateAndConsumeCoupon`。
- **Then**：返回 `discount=0、payable=original、applied=null、couponValid=true、couponMessage=null`；不查券、不写流水。

### AC-17（DDL 与种子可执行）
- **Given**：空库执行更新后的 `sql/init.sql`。
- **When**：建表与插入种子完成。
- **Then**：`t_coupon` 含 `per_user_limit`、`expires_at`；`t_coupon_usage` 存在且含 `uk_usage_order_no`；`EXPIRED20` 为 `ACTIVE` 且已过期。此 AC 由 `/verify` 的建库步骤或人工 `mysql` 执行验收。

---

## 4. 编码红线（来自 CONSTITUTION、RULE 与 Ponytail）

- 严格遵守 `CONSTITUTION.md`、`RULE.md`、`java-anti-slop`：不新增抽象接口/策略类/新 Maven 依赖，不改任务范围外文件。
- 写事务必须 `@Transactional(rollbackFor = Exception.class)`；MQ 仍只在 `afterCommit` 发布（[RULE-TX-01]）。
- 用户态订单/预览必须从 `UserContext` 取用户，聚合 SQL 只统计本人订单（[RULE-SEC-01]）。
- JSON 统一 Jackson `ObjectMapper`，严禁 Fastjson（[RULE-JSON-01]）。
- XML 与注解 SQL 全部使用 `#{}` 参数绑定，禁止 `${}`。
- 金额运算使用 `Math.multiplyExact` / `Math.addExact`，`SUM` 使用 `COALESCE`。
- 预览方法与 dryRun 分支禁止调用任何写操作。
