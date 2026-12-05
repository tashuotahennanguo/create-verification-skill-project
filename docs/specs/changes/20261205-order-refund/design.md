# 技术方案：已支付订单申请退款 + 订单事件时间线查询

- **变更编号**：`20261205-order-refund`
- **涉及模块**：`order-service`（`order-common` 仅复用，无改动）
- **关联需求**：给已支付订单增加「申请退款」能力（`POST /api/v1/orders/{orderNo}/refund`），并把 `t_order_event_log` 中的 JSON 事件解析成结构化时间线摘要返回前端
- **评审状态**：`待评审`

---

## 1. 背景、目标与范围边界

### 1.1 目标

1. 订单归属用户可对 **PAID** 状态订单提交退款原因与退款金额，成功后订单状态置为 `REFUNDED`。
2. 退款动作在 `t_order_event_log` 落一条带 JSON 详情的审计记录（事件类型 `ORDER_REFUNDED`，含退款原因与退款金额）。
3. 新增 `GET /api/v1/orders/{orderNo}/timeline`，把该订单的全部审计行 JSON 解析为结构化时间线摘要（事件类型、发生时间、摘要、金额、退款原因）。

### 1.2 明确不做什么（Out of Scope）

- **不做真实支付渠道退款**：本仓无支付网关，退款只体现为订单状态与审计，不调用任何第三方退款接口。
- **不恢复库存、不释放优惠券**：已与需求方确认本次不做；避免在无真实退款闭环时产生库存/券与资金不一致。
- **不发送 `ORDER_REFUNDED` RocketMQ 事件**：`order-events-topic` 当前唯一消费者就是 `OrderEventConsumer`，其职责是把事件写入 `t_order_event_log`。若退款既直插审计表又发 MQ，必然产生重复审计行（生产者内部随机 `eventId`，消费端去重无法命中）。退款审计改为**事务内强一致直插**。已知取舍：未来若新增退款下游订阅方，需另起事件发布（见 §6）。
- **不改造旧接口** `GET /{orderNo}/events`：保留原始审计行返回，避免破坏既有调用方。
- **不支持多次/累计部分退款**：一笔订单最多成功退款一次，状态一次性流转为 `REFUNDED`。
- 不做订单表结构变更、不做分页时间线、不做退款审批流。

---

## 2. 现有代码链路分析

- **核心入口**：
  - `order-service/.../controller/OrderController.java`（`/api/v1/orders`，`AuthInterceptor` 已覆盖 `/api/v1/orders/**`）
  - 既有状态流转：`OrderService.payOrder` / `cancelOrder`
- **现有调用链**：
  - 状态流转：`Controller → OrderService.getOrder(userId, orderNo)`（归属校验）`→ orderMapper.updateStatusIfMatch(orderNo, 期望状态, 目标状态)`（DB 条件更新防并发）`→ publishAfterCommit(order, EVENT)`（提交后发 MQ）`→ getOrder` 回查返回。
  - 审计链路：`OrderEventProducer.publish` → RocketMQ `order-events-topic` → `OrderEventConsumer` 按 `eventId` 去重后 insert `t_order_event_log`（`payload` 为 `OrderEventMessage` 的 JSON）。
  - 事件查询：`OrderService.listOrderEvents` 校验归属后按 `id` 升序返回原始 `OrderEventLog` 列表。
- **复用组件**：
  - `OrderService.getOrder(userId, orderNo)`：统一 ORDER_NOT_FOUND(404) / FORBIDDEN(403)。
  - `OrderMapper.updateStatusIfMatch`：原子条件更新，天然幂等 + 防并发重复退款。
  - `OrderEventLogMapper` + `t_order_event_log`（已有 `idx_event_order_no`）。
  - Jackson `ObjectMapper`（遵循 [RULE-JSON-01]）、`BizException` + `ErrorCode`、`Result<T>`。

---

## 3. 核心方案设计与调用链

### 3.1 方案概述与取舍

- **退款**：`refundOrder` 方法为唯一写入口。顺序为「归属校验 → 金额上限校验 → 原子状态更新 → 事务内插审计 → 回查返回」。
  - 状态更新复用 `updateStatusIfMatch(orderNo, "PAID", "REFUNDED")`，影响行数为 0（非 PAID / 已被并发退款）即抛 `INVALID_ORDER_STATUS`，**无需额外加锁或幂等表**。
  - 审计 `payload` 直接序列化扩展后的 `OrderEventMessage`：新增两个可空字段 `refundReason`、`refundAmountCents`，老事件 JSON 反序列化不受影响，时间线解析只需一个 payload 模型（拒绝为退款再造一套并行 DTO）。
  - 不引入 `RefundService` / 策略模式 / 退款单表，全部落在既有 `OrderService` + `t_order_event_log`。
- **时间线**：`getOrderTimeline` 只读，归属校验后一次 `selectList`（按 `id` 升序），逐行把 `payload` 反序列化为 `OrderEventMessage` 并映射为 `OrderTimelineItem`。
  - **单行解析失败不拖垮整条时间线**：该行降级为「事件类型取列值 / 时间取 `consumed_at` / 摘要=原始事件类型」，避免历史脏 payload 导致接口 500。
  - 未知事件类型同样降级为原始 `eventType` 作为摘要，不做枚举穷举。

### 3.2 退款核心时序

```mermaid
sequenceDiagram
    participant Client
    participant C as OrderController
    participant S as OrderService
    participant DB as MySQL
    Client->>C: POST /api/v1/orders/{orderNo}/refund {reason, refundAmountCents}
    C->>S: refundOrder(UserContext.getUserId(), orderNo, request)
    S->>DB: getOrder：order_no 查订单 + 校验 user_id
    alt 订单不存在 / 非本人
        S-->>Client: 404 ORDER_NOT_FOUND / 403 FORBIDDEN
    end
    alt refundAmountCents > total_amount_cents
        S-->>Client: 400 PARAM_INVALID
    end
    S->>DB: UPDATE t_order SET status='REFUNDED' WHERE order_no=? AND status='PAID'
    alt 影响行数 = 0
        S-->>Client: 409 INVALID_ORDER_STATUS（事务回滚）
    end
    S->>DB: INSERT t_order_event_log(event_type='ORDER_REFUNDED', payload=JSON)
    S->>DB: 回查订单
    S-->>Client: Result<Order>（status=REFUNDED）
```

### 3.3 时间线查询时序

```mermaid
sequenceDiagram
    participant Client
    participant C as OrderController
    participant S as OrderService
    participant DB as MySQL
    Client->>C: GET /api/v1/orders/{orderNo}/timeline
    C->>S: getOrderTimeline(userId, orderNo)
    S->>DB: getOrder 校验存在性与归属
    S->>DB: SELECT * FROM t_order_event_log WHERE order_no=? ORDER BY id ASC
    S->>S: 逐行 JSON → OrderTimelineItem（失败行降级）
    S-->>Client: Result<List<OrderTimelineItem>>
```

---

## 4. 数据模型与 SQL / DDL 变更

- **DDL 变更**：**无表结构变更**。`t_order_event_log` 已有 `event_type`、`payload(TEXT)`、`consumed_at` 与 `idx_event_order_no`，足以承载退款审计。
- **状态取值扩展**：`t_order.status` 新增取值 `REFUNDED`（`VARCHAR(32)`，无需 DDL）；`t_order_event_log.event_type` 新增取值 `ORDER_REFUNDED`（`VARCHAR(32)`，无需 DDL）。
- **索引与慢 SQL 评估**：退款按 `uk_order_no` 定位；时间线按 `idx_event_order_no` 回表，单订单事件量级小，无 N+1、无全表扫描。
- **存量数据兼容与回滚**：
  - 老审计行 `payload` 无 `refundReason/refundAmountCents`，反序列化为 `null`，时间线正常返回。
  - `updateStatusIfMatch` 是普通条件 UPDATE，回滚无需额外脚本；已退款订单不会被重复退款（状态已非 PAID）。
  - 历史 `REFUNDED` 不存在，前端如做状态枚举需同步补值（接口契约变更，见 §5）。

---

## 5. 接口契约与上下游影响

- **新增接口 1**：`POST /api/v1/orders/{orderNo}/refund`
  - 请求体 `RefundOrderRequest`：
    - `reason`：`String`，`@NotBlank(message = "退款原因不能为空") @Size(max = 120, message = "退款原因不能超过 120 个字符")`，服务端 `trim` 后落审计。
    - `refundAmountCents`：`Long`，`@NotNull @Min(value = 1, message = "退款金额必须大于 0")`，单位分。
  - 响应：`Result<Order>`（HTTP 200），`Order.status = "REFUNDED"`。
  - 金额上限：`refundAmountCents > order.totalAmountCents` → `400 PARAM_INVALID`（提示「退款金额不能超过订单实付金额」）。
- **新增接口 2**：`GET /api/v1/orders/{orderNo}/timeline`
  - 响应：`Result<List<OrderTimelineItem>>`，按事件发生顺序（`id` 升序）返回：
    | 字段 | 类型 | 说明 |
    | :--- | :--- | :--- |
    | `eventType` | `String` | `ORDER_CREATED` / `ORDER_PAID` / `ORDER_CANCELLED` / `ORDER_REFUNDED`，未知值原样返回 |
    | `occurredAt` | `String` | 优先取 payload `occurredAt`（ISO-8601）；缺失/解析失败回退 `consumed_at` |
    | `summary` | `String` | 中文摘要：订单已创建 / 订单已支付 / 订单已取消 / 订单已退款；未知类型回退原始 `eventType` |
    | `amountCents` | `Long` | 退款事件为 `refundAmountCents`，其他事件为 `totalAmountCents`，缺失为 `null` |
    | `reason` | `String` | 仅退款事件有值（退款原因），其他为 `null` |
- **向后兼容性**：旧 `/events` 接口保持原样；`Order` 实体无字段变化；`OrderEventMessage` 仅**新增可空字段**，MQ 老消息反序列化兼容。
- **鉴权与数据权限**：两接口均由 `AuthInterceptor` 注入 `UserContext`，Service 内先 `getOrder(userId, orderNo)` 校验归属，跨用户一律 `403 FORBIDDEN`（满足 [RULE-SEC-01]）。

---

## 6. Java 核心质量风险核对

| 检查维度 | 本次设计结论（不涉及则写“不涉及”并说明原因） |
| :--- | :--- |
| **事务边界** | `refundOrder` 标注 `@Transactional(rollbackFor = Exception.class)`；方法内只有两次本地 MySQL 写（条件更新 + 审计插入），无 RPC、无 MQ、无长耗时调用。`getOrderTimeline` 纯读，不加事务。 |
| **并发与幂等** | 依赖 `UPDATE ... WHERE order_no=? AND status='PAID'` 原子条件更新：并发重复退款只有一个请求影响行数为 1，其余得到 409；天然幂等，不新增锁/幂等表。 |
| **缓存与一致性** | 不涉及缓存；审计与状态更新同事务，强一致。 |
| **RPC / MQ 容错** | 退款**不发送 MQ**（理由见 §1.2），因此无 MQ 失败补偿问题；`RULE-TX-01` 约束的“MQ 只能在事务提交后发送”仍然满足（本来就不发）。时间线读取 `t_order_event_log`，MQ 开启时历史事件照常由消费者异步落库。 |
| **边界与异常** | 退款原因空白/超长 → `400`（Bean Validation）；金额 ≤0 → `400`；金额 > 实付 → `400 PARAM_INVALID`；非 PAID / 并发已退 → `409 INVALID_ORDER_STATUS`；订单不存在 → `404`；越权 → `403`；审计 JSON 序列化失败 → `BizException(INTERNAL_ERROR)` 并整体回滚；时间线单行 JSON 脏数据 → 降级不报错。金额无乘法运算，无溢出风险。 |
| **已知取舍** | 退款事件不进入 MQ：若后续新增退款下游订阅，需在退款事务提交后补发事件（届时需扩展 Producer 支持外部 `eventId` 并与审计行共用同一 id，避免消费端重复落库）。 |

---

## 7. 测试策略与上线 Checklist

- **单元测试重点**（`OrderServiceTest`，构造器注入真实 `ObjectMapper`）：
  1. 退款成功：`updateStatusIfMatch(orderNo, "PAID", "REFUNDED")` 返回 1 → 审计插入 1 条、payload 含 `ORDER_REFUNDED`/原因/金额、返回状态 REFUNDED；**断言不恢复库存、不释放券、不发 MQ**。
  2. 金额超过实付 → `PARAM_INVALID`，且无 UPDATE / 无 INSERT。
  3. 非 PAID（条件更新返回 0）→ `INVALID_ORDER_STATUS`，且无审计插入。
  4. 越权退款 → `FORBIDDEN`，且无 UPDATE / 无 INSERT。
  5. 时间线：多事件正常解析（创建/支付/退款），退款项 `reason` 与 `amountCents` 正确；单行脏 JSON 降级不抛异常；越权 → `FORBIDDEN`。
- **端到端验证点**（`/verify`）：
  - 对种子订单 `ORD-SEED-0001`（buyer-1，PAID）调用退款接口 → 200 且状态 REFUNDED；
  - 查 `t_order_event_log` 存在 `ORDER_REFUNDED` 行且 `payload` 含原因/金额；
  - `timeline` 返回结构化事件列表；再次退款返回 409；buyer-2 访问返回 403。
- **上线与回滚注意**：无 DDL、无配置项、无新依赖；先发布 `order-service` 即可。回滚只需回退代码；已产生的 `REFUNDED` 订单与审计行保留（属正常业务数据，不影响旧版本读取）。
