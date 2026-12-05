# 原子任务清单（Tasks）：已支付订单申请退款 + 订单事件时间线查询

> 按 Java 依赖顺序自底向上执行。`java-coder` 每完成一个任务立即运行对应验证命令，通过后将 `[ ]` 更新为 `[x]`。
> 变更目录：`docs/specs/changes/20261205-order-refund/`；契约见同目录 `spec.md`。

## 任务列表

- [x] **T1：DTO / 事件 payload 契约准备**
  - **对应 AC**：`AC-1, AC-5, AC-6`
  - **涉及文件**：
    - `order-service/src/main/java/com/company/orderhub/dto/RefundOrderRequest.java`（新增）
    - `order-service/src/main/java/com/company/orderhub/dto/OrderTimelineItem.java`（新增）
    - `order-service/src/main/java/com/company/orderhub/dto/OrderEventMessage.java`（修改：新增 `refundReason`、`refundAmountCents` 两个可空字段）
  - **改动要点**：`RefundOrderRequest` 按 spec §1.2.1 添加 `@NotBlank/@Size(max=120)/@NotNull/@Min(1)`；`OrderTimelineItem` 使用 `@Data @Builder @NoArgsConstructor @AllArgsConstructor` 且字段为 `eventType/occurredAt/summary/amountCents/reason`；`OrderEventMessage` 只追加两个可空字段，不改既有字段与 builder 用法。
  - **验证命令**：`mvn test-compile`

- [x] **T2：核心 Service 业务逻辑与单元测试**
  - **对应 AC**：`AC-1, AC-2, AC-3, AC-4, AC-5, AC-6, AC-7, AC-8`
  - **涉及文件**：
    - `order-service/src/main/java/com/company/orderhub/service/OrderService.java`（修改）
    - `order-service/src/test/java/com/company/orderhub/service/OrderServiceTest.java`（修改）
  - **改动要点**：
    - 构造器新增 `ObjectMapper` 字段（置于 `properties` 之后）；
    - 新增 `refundOrder`：严格按 spec §1.2.3 五步顺序，`@Transactional(rollbackFor = Exception.class)`，复用 `getOrder` 与 `updateStatusIfMatch`，同事务直插 `ORDER_REFUNDED` 审计行；**禁止**调用库存/优惠券/MQ；
    - 新增 `getOrderTimeline`：复用 `getOrder` 做归属校验，按 `id` 升序查询，逐行解析 payload 并映射为 `OrderTimelineItem`，单行解析失败按 spec §1.2.2 降级；
    - 补齐 `OrderServiceTest`：构造器补 `new ObjectMapper()`；为 AC-1~AC-8 写断言（含 `never()` 无副作用校验与 payload JSON 反序列化断言），测试命名沿用 `method_whenCondition_expectedOutcome`。
  - **验证命令**：`mvn -pl order-service -am test -Dtest=OrderServiceTest`

- [x] **T3：Controller 接口层适配**
  - **对应 AC**：`AC-1, AC-6, AC-9`
  - **涉及文件**：
    - `order-service/src/main/java/com/company/orderhub/controller/OrderController.java`（修改）
  - **改动要点**：新增 `POST /{orderNo}/refund`（`@Valid @RequestBody RefundOrderRequest`，透传 `UserContext.getUserId()`，返回 `Result<Order>`）与 `GET /{orderNo}/timeline`（返回 `Result<List<OrderTimelineItem>>`）；不得改动既有路由与返回结构。
  - **验证命令**：`mvn test`

- [x] **T4：全量门禁与交付自述**
  - **对应 AC**：全部
  - **涉及文件**：
    - `docs/specs/changes/20261205-order-refund/impl-summary.md`（新增）
  - **改动要点**：跑全量 `mvn test`；检查 `git diff --stat` 确认仅变更本清单文件、无依赖变更；记录每个 AC 的对应测试方法名、门禁结果与任何偏差。
  - **验证命令**：`mvn test` + `git diff --stat`

## 最终交付门禁（所有任务完成后必跑）

- [x] 全量编译与单元测试通过（`mvn test`）
- [x] 检查 `git diff --stat`，确认无任务范围外改动与多余依赖变更
- [x] 生成 `docs/specs/changes/20261205-order-refund/impl-summary.md`
