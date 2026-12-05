# 交付自述（impl-summary）：已支付订单退款 + 订单事件时间线

- 变更目录：`docs/specs/changes/20261205-order-refund/`
- 契约：`spec.md` / `tasks.md`（`design.md` 仅作只读参考）
- 执行人：`java-coder`（Spec 驱动编码子 Agent）

---

## 1. 任务完成情况

| 任务 | 状态 | 完成内容 |
| :--- | :--- | :--- |
| T1 DTO / payload 契约 | ✅ | 新增 `RefundOrderRequest`、`OrderTimelineItem`；`OrderEventMessage` 追加 `refundReason`、`refundAmountCents` |
| T2 Service + 单测 | ✅ | `OrderService` 注入 `ObjectMapper`，新增 `refundOrder` / `getOrderTimeline` 及 `toTimelineItem` / `parsePayload` / `summarize` 私有方法；`OrderServiceTest` 补 9 条用例 |
| T3 Controller | ✅ | 新增 `POST /{orderNo}/refund`、`GET /{orderNo}/timeline` |
| T4 门禁与自述 | ✅ | 全量 `mvn test` 通过；本文件 |

## 2. AC → 实现落点 → 测试方法

| AC | 实现落点 | 测试方法（`OrderServiceTest`） |
| :--- | :--- | :--- |
| AC-1 | `OrderService#refundOrder` | `refundOrder_whenPaidOrderOwnedByUser_transitsToRefundedAndWritesAudit` |
| AC-2 | `OrderService#refundOrder`（金额上限校验） | `refundOrder_whenAmountExceedsTotalAmount_throwsParamInvalidWithoutAnyWrite` |
| AC-3 | `OrderService#refundOrder`（条件更新 0 行） | `refundOrder_whenConditionalUpdateMatchesNothing_throwsInvalidOrderStatusWithoutAudit` |
| AC-4 | `OrderService#refundOrder` → `getOrder` 归属校验 | `refundOrder_whenOrderBelongsToOtherUser_throwsForbiddenWithoutAnyWrite` |
| AC-5 | `OrderService#refundOrder`（审计 payload + 无副作用） | `refundOrder_whenSucceeded_persistsTrimmedRefundPayloadWithoutInventoryCouponOrMqSideEffects` |
| AC-6 | `OrderService#getOrderTimeline` + `toTimelineItem` | `getOrderTimeline_whenEventsPresent_mapsStructuredItemsInIdOrder` |
| AC-7 | `OrderService#parsePayload` 降级 | `getOrderTimeline_whenPayloadMalformed_fallsBackToLogColumnsInsteadOfFailing` |
| AC-8 | `OrderService#getOrderTimeline` → `getOrder` | `getOrderTimeline_whenOrderBelongsToOtherUser_throwsForbiddenWithoutQueryingEvents` |
| AC-9 | `RefundOrderRequest` 上 `@NotBlank/@Size(max=120)/@NotNull/@Min(1)` + 既有 `GlobalExceptionHandler` | 无新增单测（仓库无 MockMvc 基建，按 spec 交由 `/verify` 端到端验收 + 注解静态检查） |
| §1.3 序列化失败 500（spec 错误码表，非 AC 列表项） | `OrderService#refundOrder` catch `JsonProcessingException` | `refundOrder_whenAuditSerializationFails_throwsInternalErrorWithoutInsertingAudit` |

既有 4 条测试（`cancelOrder` VIP 锁、`createOrder` 风控拒绝/库存不足/主路径）保持通过，`setUp` 已同步补 `new ObjectMapper()`。

## 3. 变更文件清单

| 模块 | 文件 | 说明 |
| :--- | :--- | :--- |
| order-service | `src/main/java/.../dto/RefundOrderRequest.java` (新增) | 退款原因 + 退款金额分，JSR-303 校验 |
| order-service | `src/main/java/.../dto/OrderTimelineItem.java` (新增) | 时间线摘要 DTO（`@Data @Builder @NoArgsConstructor @AllArgsConstructor`） |
| order-service | `src/main/java/.../dto/OrderEventMessage.java` | 追加 `refundReason`、`refundAmountCents` 两个可空字段 |
| order-service | `src/main/java/.../service/OrderService.java` | 注入 `ObjectMapper`；新增退款与时间线逻辑（+113 行） |
| order-service | `src/main/java/.../controller/OrderController.java` | 新增两个路由（+13 行） |
| order-service | `src/test/java/.../service/OrderServiceTest.java` | 构造器补 `ObjectMapper`，新增 9 条用例 |

未触碰：`order-common`、`pom.xml`、`OrderMapper` / `OrderMapper.xml`、`OrderEventLogMapper`、`sql/init.sql`、`OrderEventProducer`、`OrderEventConsumer`、`OrderEventLog` 实体、MQ 配置。

## 4. 确定性门禁实录

```text
# T1
> mvn test-compile
BUILD SUCCESS (order-hub-parent / order-common / pricing-risk-service / order-service 全 SUCCESS)

# T2（PowerShell 下 -D 参数需整体加引号，且 -am 会让 order-common 参与 -Dtest 过滤）
> mvn -pl order-service -am test "-Dtest=OrderServiceTest" "-Dsurefire.failIfNoSpecifiedTests=false"
Tests run: 13, Failures: 0, Errors: 0, Skipped: 0 -- OrderServiceTest
BUILD SUCCESS

# T3 + T4 全量
> mvn test
Tests run: 2, Failures: 0, Errors: 0, Skipped: 0  -- PricingRiskServiceTest
Tests run: 13, Failures: 0, Errors: 0, Skipped: 0 -- OrderServiceTest
BUILD SUCCESS
```

`git diff --stat`（新增文件为 untracked，故未计入下方统计）：

```text
 .../orderhub/controller/OrderController.java       |  13 ++
 .../company/orderhub/dto/OrderEventMessage.java    |   2 +
 .../com/company/orderhub/service/OrderService.java | 113 +++++++++++
 .../company/orderhub/service/OrderServiceTest.java | 224 ++++++++++++++++++++-
 4 files changed, 351 insertions(+), 1 deletion(-)
```

无 `pom.xml` 变更、无范围外文件改动。

## 5. 偏差与已知风险

1. **spec 文档内不一致（已按 AC 执行，建议人工确认）**：`spec.md` §1.2.2 摘要映射表写「`ORDER_PAID`→`订单已支付`」，而 AC-7 要求脏 payload 降级行 `summary = "ORDER_PAID"`（原始事件类型）。本实现按 `design.md` §3.1「降级行摘要=原始事件类型」+ AC-7 落地：`payload` 解析成功走中文映射，解析失败走原始 `eventType` 回显。若产品期望降级行也返回中文摘要，只需删掉 `toTimelineItem` 中 `payload == null ? eventType : summarize(eventType)` 的三元分支。
2. **未验证项**：真实 MySQL / RocketMQ 下的端到端链路（退款 200 + `t_order_event_log` 落 `ORDER_REFUNDED` 行、再次退款 409、buyer-2 403、AC-9 参数校验 400）留待 `/verify`；`ObjectMapper.writeValueAsString` 失败分支仅在单测中用 mock mapper 覆盖。
3. **退款不发 MQ / 不恢复库存 / 不释放优惠券**：按 design.md §1.2 的显式取舍实现，单测已用 `never()` 断言固化。
