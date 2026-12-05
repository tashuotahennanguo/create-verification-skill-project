# 执行契约（Spec）：已支付订单申请退款 + 订单事件时间线查询

- **对应技术方案**：`docs/specs/changes/20261205-order-refund/design.md`
- **适用仓库宪章**：`CONSTITUTION.md`

---

## 1. 精确代码契约

### 1.1 涉及模块与文件清单

| 模块 | 文件路径 | 操作 | 职责说明 |
| :--- | :--- | :--- | :--- |
| `order-service` | `order-service/src/main/java/com/company/orderhub/dto/RefundOrderRequest.java` | `新增` | 退款请求 DTO（退款原因 + 退款金额分） |
| `order-service` | `order-service/src/main/java/com/company/orderhub/dto/OrderTimelineItem.java` | `新增` | 时间线摘要响应 DTO |
| `order-service` | `order-service/src/main/java/com/company/orderhub/dto/OrderEventMessage.java` | `修改` | 新增两个可空字段 `refundReason`、`refundAmountCents`，供退款审计 payload 与时间线解析复用 |
| `order-service` | `order-service/src/main/java/com/company/orderhub/service/OrderService.java` | `修改` | 注入 `ObjectMapper`；新增 `refundOrder` 与 `getOrderTimeline` 及私有映射方法 |
| `order-service` | `order-service/src/main/java/com/company/orderhub/controller/OrderController.java` | `修改` | 新增退款与时间线两个路由 |
| `order-service` | `order-service/src/test/java/com/company/orderhub/service/OrderServiceTest.java` | `修改` | 构造器补 `ObjectMapper`；补齐退款与时间线全部 AC 单测 |

**明确不改**：`order-common`、`pom.xml`、`OrderMapper`/`OrderMapper.xml`、`OrderEventLogMapper`、`sql/init.sql`、`OrderEventProducer`、`OrderEventConsumer`、`OrderEventLog` 实体、MQ 配置。

### 1.2 接口 / 方法签名与 DTO 契约

#### 1.2.1 `POST /api/v1/orders/{orderNo}/refund`

- 鉴权：`AuthInterceptor` + `UserContext.getUserId()`（无需新增配置）。
- 请求 DTO：`com.company.orderhub.dto.RefundOrderRequest`（`@Data`）
  - `reason`：`String`，`@NotBlank(message = "退款原因不能为空")` + `@Size(max = 120, message = "退款原因不能超过 120 个字符")`；落审计前 `trim()`。
  - `refundAmountCents`：`Long`，`@NotNull(message = "退款金额不能为空")` + `@Min(value = 1, message = "退款金额必须大于 0")`。
- 响应：`Result<Order>`（HTTP 200），`data.status` 必须为 `REFUNDED`。

#### 1.2.2 `GET /api/v1/orders/{orderNo}/timeline`

- 鉴权：同上。
- 响应：`Result<List<OrderTimelineItem>>`。
- 响应 DTO：`com.company.orderhub.dto.OrderTimelineItem`（`@Data @Builder @NoArgsConstructor @AllArgsConstructor`）
  | 字段 | 类型 | 规则 |
  | :--- | :--- | :--- |
  | `eventType` | `String` | 优先取 payload 中非空的 `eventType`，否则回退审计行 `event_type` 列值 |
  | `occurredAt` | `String` | 优先取 payload 非空 `occurredAt`；否则 `consumedAt.atZone(ZoneId.systemDefault()).toInstant().toString()`；`consumedAt` 也为 `null` 时返回 `null` |
  | `summary` | `String` | payload 解析成功时：`ORDER_CREATED`→`订单已创建`；`ORDER_PAID`→`订单已支付`；`ORDER_CANCELLED`→`订单已取消`；`ORDER_REFUNDED`→`订单已退款`；未知类型→原始 `eventType`。payload 解析失败（含空 payload）时：不做中文映射，直接回退审计行 `event_type` 原值（见 AC-7） |
  | `amountCents` | `Long` | `ORDER_REFUNDED` 取 payload `refundAmountCents`，其他取 payload `totalAmountCents`；缺省为 `null` |
  | `reason` | `String` | 仅 `ORDER_REFUNDED` 取 payload `refundReason`，其他为 `null` |

#### 1.2.3 核心 Service 方法签名

```java
// com.company.orderhub.service.OrderService
@Transactional(rollbackFor = Exception.class)
Order refundOrder(String userId, String orderNo, RefundOrderRequest request);

List<OrderTimelineItem> getOrderTimeline(String userId, String orderNo);
```

- `OrderService` 构造器新增 `private final ObjectMapper objectMapper;`（字段声明置于 `properties` 之后，Lombok `@RequiredArgsConstructor` 自动生效）。
- **退款执行顺序（不可调换）**：
  1. `Order order = getOrder(userId, orderNo);`（404/403 统一由既有方法抛出）
  2. `refundAmountCents > order.getTotalAmountCents()` → 抛 `PARAM_INVALID`
  3. `int updated = orderMapper.updateStatusIfMatch(orderNo, "PAID", "REFUNDED");`，`updated == 0` → 抛 `INVALID_ORDER_STATUS`
  4. 组装 `OrderEventMessage`（见 §1.4）→ `objectMapper.writeValueAsString` → `orderEventLogMapper.insert(OrderEventLog)`
  5. `return getOrder(userId, orderNo);`
- **禁止**在 `refundOrder` 中调用 `publishAfterCommit` / `orderEventProducer.publish` / `productMapper.restoreStock` / `pricingRiskRpcGateway.releaseCouponSafely`。

### 1.3 错误码与异常契约

| 触发条件 | 抛出异常 / ErrorCode | HTTP 状态 | 错误文案要求 |
| :--- | :--- | :--- | :--- |
| 订单不存在 | `BizException(ErrorCode.ORDER_NOT_FOUND)`（复用 `getOrder`） | `404` | `订单不存在: <orderNo>` |
| 订单不属于当前用户 | `BizException(ErrorCode.FORBIDDEN)`（复用 `getOrder`） | `403` | `无权访问其他用户的订单` |
| 退款金额 > 实付金额 | `BizException(ErrorCode.PARAM_INVALID)` | `400` | `退款金额不能超过订单实付金额` |
| 订单当前非 PAID（含并发已退款） | `BizException(ErrorCode.INVALID_ORDER_STATUS)` | `409` | `只有 PAID 状态的订单可以退款，当前状态: <status>` |
| 审计 JSON 序列化失败 | `BizException(ErrorCode.INTERNAL_ERROR)` | `500` | `退款审计序列化失败` |
| `reason` 为空 / 超 120 字符，`refundAmountCents` 为空 / ≤0 | `MethodArgumentNotValidException` → `PARAM_INVALID`（既有 `GlobalExceptionHandler`） | `400` | `字段名: 注解 message` |

### 1.4 数据层 / SQL 契约

- **无 Mapper / XML / DDL 变更**。
- 状态更新复用既有：
  ```sql
  UPDATE t_order SET status = #{targetStatus}
   WHERE order_no = #{orderNo} AND status = #{expectedStatus}
  ```
  调用参数固定为 `("PAID", "REFUNDED")`，全部 `#{}` 参数化。
- 审计插入复用 `orderEventLogMapper.insert(OrderEventLog)`，写入字段：
  - `eventId` = `UUID.randomUUID().toString().replace("-", "")`
  - `orderNo` = 订单号；`eventType` = `"ORDER_REFUNDED"`
  - `payload` = 以下对象经 Jackson 序列化的 JSON（`OrderEventMessage` builder）：
    | 字段 | 取值 |
    | :--- | :--- |
    | `eventId` | 与审计行 `eventId` 一致 |
    | `orderNo` / `userId` / `sku` / `quantity` | 取自订单 |
    | `eventType` | `"ORDER_REFUNDED"` |
    | `totalAmountCents` | `order.getTotalAmountCents()` |
    | `refundReason` | `request.getReason().trim()` |
    | `refundAmountCents` | `request.getRefundAmountCents()` |
    | `occurredAt` | `Instant.now().toString()` |
  - `consumedAt` = `LocalDateTime.now()`
- 时间线查询复用 `orderEventLogMapper.selectList(new LambdaQueryWrapper<OrderEventLog>().eq(OrderEventLog::getOrderNo, orderNo).orderByAsc(OrderEventLog::getId))`。

---

## 2. 业务规则与不变量（Invariants）

1. 只有归属当前 `UserContext` 用户的订单可退款；任何人不得凭 `orderNo` 绕过归属校验。
2. 只有 `status = 'PAID'` 的订单可退款；状态流转只能 `PAID → REFUNDED`，不得反向或跳过。
3. 同一订单最多成功退款一次；并发重复请求只有 1 个成功，其余必须 `409 INVALID_ORDER_STATUS`。
4. 退款金额必须 `> 0` 且 `<= t_order.total_amount_cents`，单位分，不做乘除运算。
5. 状态更新与审计插入必须在同一事务；审计插入失败必须回滚状态更新。
6. 退款不得恢复库存、不得释放优惠券、不得发布 RocketMQ 事件。
7. 时间线接口只读，不修改任何数据；单条 payload 解析失败不得导致整个接口失败，必须降级返回该行。
8. 时间线必须按审计行 `id` 升序返回，与事件发生顺序一致。

---

## 3. 可验证验收标准（Acceptance Criteria）

### AC-1（退款正常主流程）
- **Given**：`buyer-1` 拥有订单 `ORD-PAID-001`，`status = "PAID"`，`totalAmountCents = 47900`；`orderMapper.updateStatusIfMatch` 返回 `1`。
- **When**：调用 `refundOrder("buyer-1", "ORD-PAID-001", request)`，`reason = "  商品破损  "`，`refundAmountCents = 47900`。
- **Then**：返回订单 `status = "REFUNDED"`；`updateStatusIfMatch("ORD-PAID-001", "PAID", "REFUNDED")` 被调用一次；`orderEventLogMapper.insert` 被调用一次。

### AC-2（退款金额上限）
- **Given**：订单 `totalAmountCents = 47900`，`status = "PAID"`。
- **When**：`refundAmountCents = 47901`。
- **Then**：抛 `BizException` 且 `errorCode == PARAM_INVALID`；`verify(orderMapper, never()).updateStatusIfMatch(...)`、`verify(orderEventLogMapper, never()).insert(...)`。

### AC-3（状态边界与并发幂等）
- **Given**：订单 `status = "PENDING_PAYMENT"`（或并发场景下条件更新返回 `0`）。
- **When**：调用 `refundOrder`。
- **Then**：抛 `BizException` 且 `errorCode == INVALID_ORDER_STATUS`；`verify(orderEventLogMapper, never()).insert(...)`。

### AC-4（越权退款）
- **Given**：订单属于 `buyer-1`，当前用户为 `buyer-2`。
- **When**：`buyer-2` 调用 `refundOrder`。
- **Then**：抛 `BizException` 且 `errorCode == FORBIDDEN`；`verify(orderMapper, never()).updateStatusIfMatch(...)`、`verify(orderEventLogMapper, never()).insert(...)`。

### AC-5（退款审计内容与无副作用）
- **Given**：同 AC-1。
- **When**：退款成功。
- **Then**：捕获 `insert` 的 `OrderEventLog` 断言：`eventType = "ORDER_REFUNDED"`、`eventId` 非空、`payload` 可被 `ObjectMapper` 反序列化且 `eventType = "ORDER_REFUNDED"`、`refundReason = "商品破损"`（已 trim）、`refundAmountCents = 47900`、`totalAmountCents = 47900`、`occurredAt` 非空；并 `verify(productMapper, never()).restoreStock(anyString(), anyInt())`、`verify(pricingRiskRpcGateway, never()).releaseCouponSafely(any(), any())`、`verify(orderEventProducer, never()).publish(any(), any())`。

### AC-6（时间线结构化解析）
- **Given**：`t_order_event_log` 中订单有 3 行（`ORDER_CREATED`、`ORDER_PAID`、`ORDER_REFUNDED`），payload 为合法 `OrderEventMessage` JSON（退款行含 `refundReason`/`refundAmountCents`）。
- **When**：调用 `getOrderTimeline("buyer-1", orderNo)`。
- **Then**：返回 3 项且顺序不变；第 1 项 `summary = "订单已创建"` 且 `amountCents` 取 `totalAmountCents`；第 3 项 `summary = "订单已退款"`、`reason = "商品破损"`、`amountCents = refundAmountCents`、`eventType = "ORDER_REFUNDED"`、`occurredAt` 取 payload `occurredAt`。

### AC-7（时间线脏数据降级）
- **Given**：某审计行 `payload` 为非法 JSON（如 `"{not-json"`），列值 `event_type = "ORDER_PAID"`、`consumed_at` 非空。
- **When**：调用 `getOrderTimeline`。
- **Then**：不抛异常；该行返回 `eventType = "ORDER_PAID"`、`summary = "ORDER_PAID"`、`occurredAt` 由 `consumed_at` 转换而来、`amountCents = null`、`reason = null`。

### AC-8（时间线越权）
- **Given**：订单属于 `buyer-1`，当前用户为 `buyer-2`。
- **When**：调用 `getOrderTimeline`。
- **Then**：抛 `BizException` 且 `errorCode == FORBIDDEN`；`verify(orderEventLogMapper, never()).selectList(any())`。

### AC-9（请求参数校验）
- **Given**：`reason` 为空白（或超过 120 字符）、`refundAmountCents` 为空或 `0`。
- **When**：`POST /api/v1/orders/{orderNo}/refund` 带 `@Valid` 请求体。
- **Then**：`GlobalExceptionHandler` 返回 `400` + `PARAM_INVALID`，提示包含字段名。（仓库无 MockMvc 测试基建，本 AC 由 `/verify` 端到端步骤与注解静态检查验收，不新增 Controller 层测试框架。）

---

## 4. 编码红线（来自 CONSTITUTION 与 Ponytail）

- 严格遵守 `CONSTITUTION.md` 与 `java-anti-slop`：不新增抽象接口、策略模式、退款单表，不引入新 Maven 依赖，不改动任务范围外文件。
- 一个 `@Transactional(rollbackFor = Exception.class)` 覆盖退款状态更新 + 审计插入；退款路径无 MQ、无 RPC、无缓存。
- JSON 统一使用注入的 Jackson `ObjectMapper`，严禁 Fastjson（[RULE-JSON-01]）。
- 用户态退款/时间线必须经 `getOrder` 校验归属（[RULE-SEC-01]）。
- 不改 `OrderEventProducer` / `OrderEventConsumer`，避免扩大 MQ 契约面。
