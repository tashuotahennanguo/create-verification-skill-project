# CR 导读卡：已支付订单申请退款 + 订单事件时间线查询

> **变更目录**：`docs/specs/changes/20261205-order-refund` ｜ **评审轮次**：第 `1` 轮 ｜ **评审结论**：`PASS_WITH_COMMENTS`

---

## 1. 一页摘要（TL;DR）

- **改动概要**：新增 `POST /api/v1/orders/{orderNo}/refund`（归属校验 → 金额上限 → `updateStatusIfMatch("PAID","REFUNDED")` 原子状态闸门 → 同事务写一条 `ORDER_REFUNDED` 审计行）与 `GET /api/v1/orders/{orderNo}/timeline`（把 `t_order_event_log.payload` 逐行解析成结构化摘要，单行解析失败降级回退列值）。全链路复用既有 `getOrder`、`OrderMapper`、`OrderEventLogMapper` 与注入的 Jackson `ObjectMapper`，未新增 SQL、DDL、依赖或抽象层。
- **门禁状态**：编译 `✅` ｜ 单元测试 `✅ 15/15（OrderServiceTest 13 + PricingRiskServiceTest 2，mvn -B -q test 退出码 0）` ｜ 静态检查 `未配置`
- **评审统计**：`P0: 0` ｜ `P1: 0` ｜ `P2: 3`（前序回环已自动修复 `0` 项，首轮即通过）
- **去 AI 味审计**：`通过`（无多余接口/策略/退款单表、无私加依赖、复用既有 `publishAfterCommit` 与 `updateStatusIfMatch` 风格；新增注释仅解释并发闸门与降级取舍，无翻译式废话）

---

## 2. Spec 验收标准达成矩阵

| AC 编号 | 验收标准摘要 | 实现落点（文件:方法） | 验证单测 | 达成状态 |
| :--- | :--- | :--- | :--- | :--- |
| `AC-1` | 退款成功：状态 REFUNDED + 条件更新 1 次 + 审计 insert 1 次 | `OrderService.java:refundOrder` | `OrderServiceTest#refundOrder_whenPaidOrderOwnedByUser_transitsToRefundedAndWritesAudit` | `✅` |
| `AC-2` | 金额 > 实付 → `PARAM_INVALID`，零写入 | `OrderService.java:refundOrder`（L214 上限校验） | `OrderServiceTest#refundOrder_whenAmountExceedsTotalAmount_throwsParamInvalidWithoutAnyWrite` | `✅` |
| `AC-3` | 条件更新 0 行 → `INVALID_ORDER_STATUS`，不写审计 | `OrderService.java:refundOrder`（L218-L222） | `OrderServiceTest#refundOrder_whenConditionalUpdateMatchesNothing_throwsInvalidOrderStatusWithoutAudit` | `✅` |
| `AC-4` | 跨用户退款 → `FORBIDDEN`，零写入 | `OrderService.java:refundOrder` → `getOrder` | `OrderServiceTest#refundOrder_whenOrderBelongsToOtherUser_throwsForbiddenWithoutAnyWrite` | `✅` |
| `AC-5` | 审计 payload 字段齐全、reason 已 trim，且不恢复库存/不释放券/不发 MQ | `OrderService.java:refundOrder`（L224-L251） | `OrderServiceTest#refundOrder_whenSucceeded_persistsTrimmedRefundPayloadWithoutInventoryCouponOrMqSideEffects` | `✅` |
| `AC-6` | 时间线按 id 升序结构化映射（中文摘要、金额来源区分、退款行带 reason） | `OrderService.java:getOrderTimeline` / `toTimelineItem` / `summarize` | `OrderServiceTest#getOrderTimeline_whenEventsPresent_mapsStructuredItemsInIdOrder` | `✅` |
| `AC-7` | 脏 payload 单行降级（不抛异常，回退列值 + consumed_at） | `OrderService.java:parsePayload` + `toTimelineItem` | `OrderServiceTest#getOrderTimeline_whenPayloadMalformed_fallsBackToLogColumnsInsteadOfFailing` | `✅` |
| `AC-8` | 时间线越权 → `FORBIDDEN` 且不查事件 | `OrderService.java:getOrderTimeline` → `getOrder` | `OrderServiceTest#getOrderTimeline_whenOrderBelongsToOtherUser_throwsForbiddenWithoutQueryingEvents` | `✅` |
| `AC-9` | 参数校验 400 + `PARAM_INVALID` 且提示含字段名 | `RefundOrderRequest.java` 注解 + `OrderController.java:@Valid` + 既有 `GlobalExceptionHandler` | 无 MockMvc 基建（spec 约定不新增 Controller 测试） | `⏳ 待 /verify` |

> 附：spec §1.3 非 AC 契约「审计 JSON 序列化失败 → 500 `INTERNAL_ERROR`」由 `OrderServiceTest#refundOrder_whenAuditSerializationFails_throwsInternalErrorWithoutInsertingAudit` 覆盖。

---

## 3. 团队规范合规核对表

> **已加载规范源**：`CONSTITUTION.md` · `RULE.md` · `AGENTS.md`（仓库内不存在 `.opencode/rules/**/*.md`，无更局部的模块级规范）

| 规则编号 / 条款摘要 | 来源文件 | 级别 | 核验状态 | 证据或违规位置（文件:行号） |
| :--- | :--- | :--- | :--- | :--- |
| `RULE-JSON-01` 严禁 Fastjson，统一注入 Jackson `ObjectMapper` | `RULE.md` | `P0` | `✅ 合规` | `OrderService.java:L240`（`writeValueAsString`）/ `L296`（`readValue`）；全仓无 fastjson 引用、`pom.xml` 未变更 |
| `RULE-SEC-01` 用户态订单读写必须先校验归属 | `RULE.md` | `P0` | `✅ 合规` | `OrderService.java:L213`、`L257`（两条入口均首行 `getOrder(userId, orderNo)`，`userId` 取自 `UserContext`） |
| `RULE-TX-01` 写事务必须 `rollbackFor`，禁止提交前发 MQ | `RULE.md` | `P1` | `✅ 合规` | `OrderService.java:L211`；退款路径按 spec 完全不发 MQ、无 RPC/长耗时 |
| CONSTITUTION §2 统一 `Result<T>` + `BizException(ErrorCode, 中文)`，禁止吞异常 | `CONSTITUTION.md` | `P1` | `✅ 合规` | `OrderController.java:L73`；异常统一由 `GlobalExceptionHandler` 映射 400/403/404/409/500 |
| CONSTITUTION §2 条件原子更新写 Mapper XML，禁用 `${}` | `CONSTITUTION.md` | `P0` | `✅ 合规` | `OrderService.java:L218`；复用既有 `updateStatusIfMatch`，XML 内全部 `#{}` 参数化，未新增 SQL |
| CONSTITUTION §2 金额统一 `Long` 单位分（`Cents` 后缀） | `CONSTITUTION.md` | `P2` | `✅ 合规` | `RefundOrderRequest.java:L18`；退款链路无数值乘除，无溢出风险 |
| CONSTITUTION §1/§2 三层结构、无额外 Service 接口层、无私加依赖 | `CONSTITUTION.md` | `P2` | `✅ 合规` | `OrderService.java:L212`；直接写在具体 `@Service`，无 `RefundService`/策略/退款单表，`git status` 无 `pom.xml` 变更 |

---

## 4. 推荐阅读顺序与逻辑变更地图

> 按“数据结构 → 核心业务 → 接口暴露 → 测试验证”顺序 Review（共 6 文件 / 14 Hunk，全部已归组）。

### 第 1 组：契约与数据层（风险：`低`）— Hunk #3、#13、#14
- `order-service/.../dto/RefundOrderRequest.java`（新增）：`reason` 带 `@NotBlank/@Size(max=120)`、`refundAmountCents` 带 `@NotNull/@Min(1)`，与 spec §1.2.1 完全一致。
- `order-service/.../dto/OrderTimelineItem.java`（新增）：`eventType/occurredAt/summary/amountCents/reason` 五字段，`@Data @Builder @NoArgsConstructor @AllArgsConstructor`。
- `order-service/.../dto/OrderEventMessage.java`（修改）：仅追加 `refundReason`、`refundAmountCents` 两个可空字段，MQ 生产/消费与审计三处共用同一 payload 模型，旧数据反序列化安全。

### 第 2 组：核心业务逻辑（风险：`高` — 建议重点阅读）— Hunk #4~#8
- `order-service/.../service/OrderService.java`（修改，+113 行）：新增 `ObjectMapper` 字段；`refundOrder` 严格按 spec 五步顺序（`getOrder` → 金额上限 → 条件更新 → 同事务审计 → 回查返回），审计 payload 的 `refundReason` 已 `trim()`；`getOrderTimeline` 只读、先归属校验再按 `id` 升序查，`toTimelineItem`/`parsePayload`/`summarize` 完成逐行解析与单行降级，解析失败仅 `log.warn` 不抛。

### 第 3 组：接口与外部集成（风险：`中`）— Hunk #1、#2
- `order-service/.../controller/OrderController.java`（修改）：新增 `POST /{orderNo}/refund`（`@Valid @RequestBody`，默认 200）与 `GET /{orderNo}/timeline`（`Result<List<OrderTimelineItem>>`），未触碰既有路由；鉴权沿用 `AuthInterceptor` + `UserContext.getUserId()`。

### 第 4 组：单元测试（风险：`低`）— Hunk #9~#12
- `order-service/.../service/OrderServiceTest.java`（修改，+224/-1）：`setUp` 补 `new ObjectMapper()`；新增 9 条用例覆盖 AC-1~AC-8 + 序列化失败分支，含 `ArgumentCaptor` 捕获审计行并反序列化 payload 逐字段断言、以及 `verify(..., never())` 的库存/优惠券/MQ 无副作用断言。

---

## 5. 重点人工复核清单（Focus Points）

> 以下点最值得人类 Reviewer 投入精力核对，其余常规胶水代码可快速略过：

1. **`OrderService.java:L218` — 并发状态机唯一闸门与补偿边界**：退款幂等完全依赖 `updateStatusIfMatch` 的影响行数；请确认「0 行一律 409，且**不**恢复库存、**不**释放优惠券」符合业务预期（与 `cancelOrder` 的补偿行为刻意相反）。
2. **`OrderService.java:L214` — 校验顺序导致 400 优先于 409**：非 PAID 订单若同时金额超限，返回的是 400 而非 409；请确认前端/客服按此优先级处理。
3. **`OrderService.java:L285` — 脏 payload 摘要降级语义**：解析失败行 `summary` 回显原始 `event_type`（如 `ORDER_PAID`）而非中文摘要，spec.md §1.2.2 已按此修正，建议产品侧最终确认一次视觉一致性。
4. **`OrderController.java:L70` — 新路由鉴权与状态码**：退款路由未加 `@ResponseStatus`（默认 200，与 spec 一致、与 `createOrder` 的 201 不同）；请确认拦截器覆盖范围与网关/前端预期一致。

---

## 6. 评审发现详情（Judge 验真后）

### 6.1 阻断与高风险项（P0 / P1）

无未决 P0/P1 问题。

> 已实证排除的候选（避免误报）：① `request.getRefundAmountCents() > order.getTotalAmountCents()` 的 `Long` 拆箱与 `reason.trim()` 潜在 NPE —— Controller 已标注 `@Valid`，`@NotNull/@Min(1)/@NotBlank` 前置保证，且 `t_order.total_amount_cents` 非空；② 退款不恢复库存/不发 MQ —— spec §2 不变量 6 与 design.md §1.2 显式取舍，`never()` 断言已固化；③ `refundOrder` 缺幂等键 —— AC-3 由条件更新覆盖，重复请求第二笔必 409；④ 时间线 `orderByAsc(id)` = 事件顺序 —— 与 `listOrderEvents` 既有约定一致。

### 6.2 可选改进草稿（P2，供人工采纳或忽略）

- **[P2] `order-service/.../service/OrderService.java:L242`**（`java-backend-pitfalls` #1 异常可观测性）：`catch (JsonProcessingException ex)` 抛出的 `BizException` 既不带 cause 也不打日志，而 `GlobalExceptionHandler` 的 `BizException` 分支同样不记日志 → 线上出现「退款审计序列化失败」时无任何定位线索。建议 `log.error(..., ex)` 后抛，或把 `ex.getOriginalMessage()` 拼进文案。
- **[P2] `order-service/.../service/OrderService.java:L221`**（并发错误文案准确性）：`order.getStatus()` 取自条件更新**前**的查询，并发重复退款时第二笔会报「当前状态: PAID」，与 409 语义自相矛盾。既有 `payOrder`/`cancelOrder` 同样写法，属风格延续，可按需统一优化。
- **[P2] `order-service/.../test/.../OrderServiceTest.java:L306`**（`CONSTITUTION.md` §4 异常/边界覆盖）：结构化用例 3 行 payload 均带 `occurredAt` 且 `auditRow` 未设 `consumedAt`，因此「payload 合法但 `occurredAt` 为空 → 回退 `consumed_at`」「`payload.eventType` 为空 → 回退列值」两条分支无断言（AC-7 只覆盖解析失败）。建议补一条合法 JSON + 空字段的回退用例。

---

## 7. 自动回环修复记录 & 后续建议

- **回环记录**：无打回，首轮即通过（P0=0 / P1=0 / P2=3）。上一轮同代码结论一致；上一轮 P2-3（spec 文档「`ORDER_PAID`→订单已支付」与 AC-7「降级行 summary=ORDER_PAID」自相矛盾）已在 `spec.md` §1.2.2 修正为「解析失败不做中文映射、回退列值」，原实现无需改动，故不计入代码 finding。
- **端到端验证建议**：`AC-9` 及真实落库效应尚未实测，建议在真实 MySQL / Nacos / RocketMQ 环境执行 `/verify 订单退款与时间线`，重点取证：退款 200 且 `t_order.status=REFUNDED` 与 `t_order_event_log` 新增 `ORDER_REFUNDED` 行同事务生效；重复退款 409；`buyer-2` 退款/查时间线 403；空白 `reason` 或 `refundAmountCents=0` 返回 400 且提示含字段名；`GET /timeline` 顺序与摘要正确。
- **收尾建议**：PR 合并后可将 `docs/specs/changes/20261205-order-refund/` 移至 `docs/specs/archive/`；后续若引入退款单/部分退款，需重新评估 `t_order_event_log` 单行退款语义与 MQ 契约面。
