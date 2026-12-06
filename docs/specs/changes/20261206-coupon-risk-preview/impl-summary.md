# 实现摘要（impl-summary）：优惠券限次/有效期/防重退券 + 近24小时消费风控 + 下单试算预览

- **变更编号**：`20261206-coupon-risk-preview`
- **执行契约**：`spec.md` / `tasks.md`（T1~T6 全部完成）
- **执行结果**：`STATUS: DONE`，全量 `mvn test` 通过（40 个用例，0 失败 0 错误；含第 1 轮评审 P1 修复新增 3 例，见 §6）

---

## 1. 任务完成情况

| 任务 | 状态 | 摘要 |
| :--- | :--- | :--- |
| T1 共享 RPC 契约扩展 | ✅ | `RiskCheckRequest.recent24hAmountCents`（`@Min(0)`）、`PricingCalculateRequest.dryRun/orderNo`、`PricingCalculateResponse.couponValid/couponMessage`，均为可空包装类型 |
| T2 DDL、种子与数据访问层 | ✅ | `t_coupon` 新列 + `t_coupon_usage` 建表 + `EXPIRED20` 种子；迁移脚本；`Coupon`/`CouponUsage` 实体；`selectByCodeForUpdate`、`countConsumed`、`releaseByOrderNo`；近 24h 聚合 SQL |
| T3 风控、核销、退券与单测 | ✅ | 单日上限（`Math.addExact`）、有效期、单用户限次、核销流水、`dryRun` 只读、幂等退券；新增 `max-daily-order-cents` |
| T4 下单链路改造与单测 | ✅ | 近 24h 聚合下传、`orderNo` 前移、补偿退券使用真实 `orderNo`（删除 `COMPENSATE-NO-STOCK`） |
| T5 预览 DTO / Service / Controller | ✅ | `OrderPreviewResponse`、只读 `previewOrder`、`POST /api/v1/orders/preview` |
| T6 全量门禁与交付摘要 | ✅ | 本文档 + `mvn test` 全绿 |

## 2. 变更文件清单

### `sql`
- `sql/init.sql`（改）：`t_coupon` 增 `per_user_limit`/`expires_at`；新增 `t_coupon_usage`（`uk_usage_order_no`、`idx_usage_coupon_user_status`）；种子列扩展并新增 `EXPIRED20`（`ACTIVE` 且 `expires_at='2020-01-01 00:00:00'`）。
- `sql/migration_20261206_coupon_risk_preview.sql`（新）：存量库 `ALTER TABLE` + `CREATE TABLE` + `EXPIRED20` 幂等种子。

### `order-common`
- `.../rpc/RiskCheckRequest.java`（改）：新增 `recent24hAmountCents`。
- `.../rpc/PricingCalculateRequest.java`（改）：新增 `dryRun`、`orderNo`。
- `.../rpc/PricingCalculateResponse.java`（改）：新增 `couponValid`、`couponMessage`。

### `pricing-risk-service`
- `.../entity/Coupon.java`（改）：新增 `perUserLimit`、`expiresAt`。
- `.../entity/CouponUsage.java`（新）：核销流水实体。
- `.../mapper/CouponMapper.java`（改）：新增 `selectByCodeForUpdate`（`FOR UPDATE`）。
- `.../mapper/CouponUsageMapper.java`（新）：`countConsumed`、`releaseByOrderNo`（注解 SQL，全 `#{}`）。
- `.../service/PricingRiskService.java`（改）：`checkRisk` 单日上限；`calculateAndConsumeCoupon` 有效期/限次/流水/dryRun；`releaseCoupon` 按流水影响行数幂等回补。
- `src/main/resources/application.yml`（改）：新增 `pricing-risk.max-daily-order-cents: 1000000`。
- `.../service/PricingRiskServiceTest.java`（改）：16 个用例。

### `order-service`
- `.../mapper/OrderMapper.java`（改）+ `resources/mapper/OrderMapper.xml`（改）：`sumRecentValidOrderAmountCents`（`COALESCE`，`created_at >= #{since}`，`#{}` 参数化）。
- `.../dto/OrderPreviewResponse.java`（新）：预览响应 DTO（`@Data @Builder @NoArgsConstructor @AllArgsConstructor`）。
- `.../service/OrderService.java`（改）：`createOrder` 聚合下传 + `orderNo` 前移 + 真实订单号补偿；新增只读 `previewOrder`、私有 `recentValidAmount`。
- `.../controller/OrderController.java`（改）：新增 `POST /api/v1/orders/preview`（`@Valid` + `UserContext`）。
- `.../service/OrderServiceTest.java`（改）：24 个用例（含第 1 轮评审 P1 修复新增 3 例）。

## 3. 设计决策落地映射（`D-1..D-5` / `B-1..B-4`）

| 决策 / 行为 | 实现落点（文件:方法） | 对应单测 |
| :--- | :--- | :--- |
| `D-1` / `B-2` 流水幂等退券 | `CouponUsageMapper#releaseByOrderNo`、`PricingRiskService#releaseCoupon` | `releaseCoupon_whenUsageReleased_restoresRemainingCountOnce`、`releaseCoupon_whenUsageAlreadyReleasedOrCodeMismatch_neverRestoresRemainingCount` |
| `D-2` / `B-1` 锁券行 + 单用户限次 | `CouponMapper#selectByCodeForUpdate`、`PricingRiskService#calculateAndConsumeCoupon` | `calculateAndConsumeCoupon_whenPerUserLimitReached_...`、`calculateAndConsumeCoupon_whenCouponUsable_...` |
| `D-3` `orderNo` 前移与全路径补偿 | `OrderService#createOrder`（L89 / L116-L133 / L153） | `createOrder_passesRecent24hAggregateAndRealOrderNoToRiskAndPricing` + 3 条补偿回归单测 |
| `D-4` / `B-4` 近 24h 消费聚合风控 | `OrderMapper.xml#sumRecentValidOrderAmountCents`、`OrderService#recentValidAmount`、`PricingRiskService#checkRisk` | `checkRisk_whenDailyTotalExceedsLimit_...` / `_whenDailyTotalEqualsLimit_...` / `_whenRecent24hAmountNull_...` |
| `D-5` 只读试算预览 | `OrderController#previewOrder`、`OrderService#previewOrder`、`PricingRiskService#calculateAndConsumeCoupon(dryRun=true)` | `previewOrder_*` 7 例 + `calculateAndConsumeCoupon_whenDryRun*` 4 例 |

## 4. 实现决策日志（Implicit Decisions — Spec 未写死、编码期拍板）

| 编号 | 位置（文件:行号） | 决定 | 理由 | 备选方案 |
| :--- | :--- | :--- | :--- | :--- |
| `ID-1` | `OrderService.java:119` | `calculatePrice` 抛 `BizException` 时仅 `ErrorCode.RPC_CALL_FAILED` 触发退券补偿，`COUPON_INVALID`/`COUPON_EXHAUSTED` 等业务拒绝不补偿 | 确定性业务拒绝在下游事务内已回滚，再发退券无意义且增 RPC 负担；只有读超时/响应丢失才可能下游已提交 | 所有异常一律无条件调用幂等 `releaseCouponSafely`（更保守，但每次券不可用多发一次无效 RPC） |
| `ID-2` | `OrderService.java:209` | `previewOrder` 中用 `!Boolean.FALSE.equals(pricing.getCouponValid())` 判定券有效（`null` 视作 `true`） | 兼容旧版 `pricing-risk-service` 未返回 `couponValid` 字段的响应，避免无券订单误判为券不可用 | 严格要求 `Boolean.TRUE.equals(...)`（灰度期间若旧 pricing 响应为 null 会把可用订单误报为券无效） |
| `ID-3` | `PricingRiskService.java:101` | 有效期临界点采用 `!expiresAt.isAfter(now)`（即 `now >= expiresAt` 即判定过期） | 与常见左闭右开有效期语义对齐，消除恰好等于过期秒数时的歧义 | 使用 `expiresAt.isBefore(now)`（恰好等于过期时刻仍放行 1 秒） |
| `ID-4` | `OrderService.java:162` | `previewOrder` 内联复写商品/数量/上架校验，暂未抽公共私有方法 | 保持对 `createOrder` 既有校验行零改动（最小 Diff）；仅两处重复，尚未触达 Rule of Three | 抽 `private Product loadOnSaleProduct(String sku, int quantity)` 供两处共用（见 Reviewer P2 `F-4`） |

## 5. AC 映射

| AC | 覆盖方式 | 落点 |
| :--- | :--- | :--- |
| AC-1 | 单测断言 RPC 请求字段与落库订单号一致 | `OrderServiceTest#createOrder_passesRecent24hAggregateAndRealOrderNoToRiskAndPricing`；`OrderService#createOrder` |
| AC-2 | 超限/等于上限/`null` 按 0 三例 | `PricingRiskServiceTest#checkRisk_whenDailyTotalExceedsLimit_rejectsWithDailyDecision` 等 3 例；`PricingRiskService#checkRisk` |
| AC-3 | 黑名单与单笔上限优先于单日判断 | `checkRisk_whenBlockedUser_hitsBlacklistBeforeDailyLimit`、`checkRisk_whenSingleAmountExceedsLimit_hitsSingleLimitBeforeDailyLimit` |
| AC-4 | 过期券真实核销抛 `COUPON_INVALID` + 零写 | `calculateAndConsumeCoupon_whenCouponExpired_throwsCouponInvalidWithoutConsumingOrWritingUsage` |
| AC-5 | 单用户限次抛 `COUPON_EXHAUSTED` + 零写 | `..._whenPerUserLimitReached_throwsCouponExhaustedWithoutConsumingOrWritingUsage` |
| AC-6 | 扣减 + 流水（`ArgumentCaptor<CouponUsage>`） | `..._whenCouponUsable_consumesCouponAndWritesConsumedUsage` |
| AC-7 | 缺 `orderNo` 抛 `PARAM_INVALID` + 零写 | `..._whenRealConsumptionMissingOrderNo_throwsParamInvalidWithoutConsumingOrWritingUsage` |
| AC-8 | dryRun 有效券金额正确、无写入 | `..._whenDryRunWithUsableCoupon_returnsAmountsWithoutAnyWrite` |
| AC-9 | dryRun 过期/限次/余量 0 三例返回结论且零副作用 | `..._whenDryRunWithExpiredCoupon...`、`..._whenDryRunWithPerUserLimitReached...`、`..._whenDryRunWithNoRemainingCount...` |
| AC-10 | 首次退券回补一次 | `releaseCoupon_whenUsageReleased_restoresRemainingCountOnce` |
| AC-11 | 重复退券不回补 | `releaseCoupon_whenUsageAlreadyReleasedOrCodeMismatch_neverRestoresRemainingCount` |
| AC-12 | 预览正常路径 + `verify(never())` 四类写操作 | `previewOrder_whenEverythingPasses_returnsAmountsAndConclusionsWithoutSideEffects` |
| AC-13 | 风控拒绝返回 200 结论 | `previewOrder_whenRiskRejected_returnsDecisionWithAmountsWithoutSideEffects` |
| AC-14 | 券不可用返回 200 结论 | `previewOrder_whenCouponInvalid_returnsZeroDiscountConclusionWithoutSideEffects` |
| AC-15 | 数量/商品不存在/下架/库存不足四例，均无 RPC 与写副作用 | `previewOrder_whenQuantityExceedsLimit...`、`..._whenProductMissing...`、`..._whenProductOffSale...`、`..._whenStockInsufficient...` |
| AC-16 | 无券回归 | `calculateAndConsumeCoupon_whenNoCouponCode_returnsOriginalAmountWithoutTouchingCouponTables` |
| AC-17 | DDL 静态核对（未连真实 MySQL） | `sql/init.sql` + 迁移脚本；交由 `/verify` 建库步骤验收 |

## 4. 确定性门禁实录

| 命令 | 结果 |
| :--- | :--- |
| `mvn -pl order-common -am test-compile` | EXIT=0 |
| `mvn test-compile`（T2 编译门禁） | EXIT=0 |
| `mvn -pl pricing-risk-service -am test -Dtest=PricingRiskServiceTest -Dsurefire.failIfNoSpecifiedTests=false` | `Tests run: 16, Failures: 0, Errors: 0, Skipped: 0` |
| `mvn -pl order-service -am test -Dtest=OrderServiceTest -Dsurefire.failIfNoSpecifiedTests=false` | `Tests run: 24, Failures: 0, Errors: 0, Skipped: 0`（P1 修复后复测） |
| `mvn test` | `Tests run: 16`（pricing-risk）+ `Tests run: 24`（order-service），`BUILD SUCCESS`，EXIT=0 |
| `git diff --stat` | 仅 14 个既有文件改动 + 4 个新增文件，`pom.xml` 无变更，无范围外文件 |

> 定向命令说明：`-am` 会一并构建 `order-common`，该模块无同名测试类，需附加 `-Dsurefire.failIfNoSpecifiedTests=false` 才能通过；这是 Maven 参数适配，非代码问题。

## 5. 已知取舍 / 未验证项

1. **AC-17 未实跑 MySQL**：仅静态核对 DDL、索引与种子；`sql/init.sql` 与迁移脚本的建库可执行性留待 `/verify` 或人工 `mysql` 验收。
2. **历史无流水订单退券不回补**：退券只按 `t_coupon_usage` 影响行数回补，改造前已核销的存量订单取消/补偿时不回补（design §4.5 已确认的取舍）。
3. **预览库存为快照判断**：不预占库存，下单瞬间仍可能不足，属约定范围。
4. **单日风控按原价累计**：券抵扣不释放当日额度，与 design 确认口径一致。
5. 端到端链路（真实 MySQL/Nacos/RocketMQ、`remaining_count` 只回补一次、`EXPIRED20` 下单 400、预览零副作用取证）留待 `/verify order-hub` 完成。

---

## 6. 第 1 轮评审 P1 修复记录

- **问题编号**：Reviewer `F-1`（P1）——券核销后下游异常路径缺少回补，`per_user_limit=1` 用户额度被永久占用。
- **根因**：`createOrder` 只在 `deductStock` 返回 `0` 与 `orderMapper.insert` 抛异常时回补优惠券；`calculatePrice` 读超时/响应丢失（本地降级为 `BizException(RPC_CALL_FAILED)`）或 `deductStock` 抛运行时异常时，pricing 侧已提交 `CONSUMED` 流水与 `remaining_count-1`，本地事务回滚且无订单可取消，用户再用同券固定 409。
- **修改点**（`OrderService#createOrder`，`order-service/.../service/OrderService.java` L103~L133）：
  - `calculatePrice` 与 `deductStock` 合并进同一 `try` 段，两处异常统一补偿。
  - `catch (BizException ex)`：仅 `ex.getErrorCode() == ErrorCode.RPC_CALL_FAILED` 时调用 `releaseCouponSafely(request.getCouponCode(), orderNo)`；`COUPON_INVALID` / `COUPON_EXHAUSTED` / `PARAM_INVALID` 等确定性业务拒绝在下游已回滚，**不回补**（避免重复回补额度）。
  - `catch (RuntimeException ex)`：扣库存 SQL 等运行时异常路径同样回补后原样抛出（保留原始堆栈）。
  - 补偿一律使用本次前移生成的真实 `orderNo` 与 `request.getCouponCode()`（可空，网关对 null/blank 已短路）。
  - `deductStock == 0` 分支的原有补偿（`pricing.getAppliedCouponCode()`）保持原样，位于 `try` 之外，单路径仅回补一次。
- **新增回归用例**（`OrderServiceTest`，21 → 24 例）：
  1. `createOrder_whenPricingRpcFails_compensatesCouponWithRealOrderNoAndRethrows`：算价抛 `RPC_CALL_FAILED` → 断言 `releaseCouponSafely("SAVE20", <算价请求 orderNo>)`、`never().insert`、`never().deductStock`、异常码原样抛出；订单号用 `ArgumentCaptor` 与算价请求比对。
  2. `createOrder_whenDeductStockThrows_compensatesCouponWithRealOrderNoAndRethrows`：`deductStock` 抛 `RuntimeException` → 同上补偿与订单号一致性断言，异常原样抛出。
  3. `createOrder_whenCouponInvalid_rejectsWithoutCompensationRpc`：算价抛 `COUPON_INVALID` → 异常码原样抛出，`verify(pricingRiskRpcGateway, never()).releaseCouponSafely(any(), any())` 且无库存/落库副作用。
- **Maven 实测**：
  - `mvn -pl order-service -am test -Dtest=OrderServiceTest -Dsurefire.failIfNoSpecifiedTests=false` → `Tests run: 24, Failures: 0, Errors: 0, Skipped: 0`，`BUILD SUCCESS`，EXIT=0。
  - `mvn test` → `pricing-risk-service 16` + `order-service 24`，`Failures: 0, Errors: 0`，`BUILD SUCCESS`，EXIT=0。
- **未覆盖**：本修复仅为单测层面的补偿路径验证；`t_coupon_usage` 幂等回补与 `remaining_count` 只加一次的端到端取证仍留待 `/verify order-hub`。
