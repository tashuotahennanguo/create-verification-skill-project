# 原子任务清单（Tasks）：优惠券限次/有效期/防重退券 + 近24小时消费风控 + 下单试算预览

> 按 Java 依赖顺序自底向上执行。`java-coder` 每完成一个任务立即运行对应验证命令，通过后将 `[ ]` 更新为 `[x]`。

## 任务列表

- [x] **T1：共享 RPC 契约扩展（`order-common`）**
  - **对应 AC**：`AC-1, AC-2, AC-6, AC-8, AC-9, AC-12, AC-16`
  - **涉及文件**：
    - `order-common/src/main/java/com/company/common/rpc/RiskCheckRequest.java`
    - `order-common/src/main/java/com/company/common/rpc/PricingCalculateRequest.java`
    - `order-common/src/main/java/com/company/common/rpc/PricingCalculateResponse.java`
  - **改动要点**：
    - `RiskCheckRequest` 增 `@Min(0) Long recent24hAmountCents`；
    - `PricingCalculateRequest` 增 `Boolean dryRun`、`String orderNo`；
    - `PricingCalculateResponse` 增 `Boolean couponValid`、`String couponMessage`；
    - 保持 `@Data @Builder @NoArgsConstructor @AllArgsConstructor`，新字段可空。
  - **验证命令**：`mvn -pl order-common -am test-compile`

- [x] **T2：数据库 DDL、种子与数据访问层**
  - **对应 AC**：`AC-2, AC-4~AC-11, AC-17`
  - **涉及文件**：
    - `sql/init.sql`
    - `sql/migration_20261206_coupon_risk_preview.sql`（新增）
    - `pricing-risk-service/src/main/java/com/company/pricing/entity/Coupon.java`
    - `pricing-risk-service/src/main/java/com/company/pricing/entity/CouponUsage.java`（新增）
    - `pricing-risk-service/src/main/java/com/company/pricing/mapper/CouponMapper.java`
    - `pricing-risk-service/src/main/java/com/company/pricing/mapper/CouponUsageMapper.java`（新增）
    - `order-service/src/main/java/com/company/orderhub/mapper/OrderMapper.java`
    - `order-service/src/main/resources/mapper/OrderMapper.xml`
  - **改动要点**：
    - `t_coupon` 增 `per_user_limit`、`expires_at`；新建 `t_coupon_usage`（`uk_usage_order_no` + `idx_usage_coupon_user_status`）；更新种子并新增 `EXPIRED20`；
    - `Coupon` 增 `perUserLimit`、`expiresAt`；`CouponUsage` 映射新表；
    - `CouponMapper.selectByCodeForUpdate`（`FOR UPDATE`）；
    - `CouponUsageMapper.countConsumed`、`releaseByOrderNo`（注解 SQL，全部 `#{}`）；
    - `OrderMapper.sumRecentValidOrderAmountCents` + XML 聚合（`COALESCE`、`created_at &gt;= #{since}`）。
  - **验证命令**：`mvn test-compile`

- [x] **T3：`pricing-risk-service` 风控、核销、退券与单测**
  - **对应 AC**：`AC-2~AC-11, AC-16`
  - **涉及文件**：
    - `pricing-risk-service/src/main/java/com/company/pricing/service/PricingRiskService.java`
    - `pricing-risk-service/src/main/resources/application.yml`
    - `pricing-risk-service/src/test/java/com/company/pricing/service/PricingRiskServiceTest.java`
  - **改动要点**：
    - `checkRisk` 增单日上限判断（`Math.addExact`，`DAILY_AMOUNT_LIMIT_EXCEEDED`）；
    - `calculateAndConsumeCoupon` 增有效期、单用户次数、流水写入、`dryRun` 只读分支与券结论字段；
    - `releaseCoupon` 改为按流水幂等回补；
    - 注入 `CouponUsageMapper`，新增 `maxDailyOrderCents` 配置；
    - 单测覆盖 AC-2~AC-11、AC-16，构造器改为 `new PricingRiskService(couponMapper, couponUsageMapper)` 并 `ReflectionTestUtils` 设置上限。
  - **验证命令**：`mvn -pl pricing-risk-service -am test -Dtest=PricingRiskServiceTest`

- [x] **T4：`order-service` 下单链路改造与单测**
  - **对应 AC**：`AC-1`
  - **涉及文件**：
    - `order-service/src/main/java/com/company/orderhub/service/OrderService.java`
    - `order-service/src/test/java/com/company/orderhub/service/OrderServiceTest.java`
  - **改动要点**：
    - `createOrder` 计算近 24h 聚合并传入 `RiskCheckRequest`；
    - `orderNo` 前移生成，传入算价请求，库存/落库补偿统一使用真实 `orderNo`（删除常量 `COMPENSATE-NO-STOCK`）；
    - 单测断言捕获的 RPC 请求字段，并更新原库存不足用例对 `releaseCouponSafely` 的断言。
  - **验证命令**：`mvn -pl order-service -am test -Dtest=OrderServiceTest`

- [x] **T5：预览 DTO、`previewOrder` 与 Controller 路由**
  - **对应 AC**：`AC-12~AC-15`
  - **涉及文件**：
    - `order-service/src/main/java/com/company/orderhub/dto/OrderPreviewResponse.java`（新增）
    - `order-service/src/main/java/com/company/orderhub/service/OrderService.java`
    - `order-service/src/main/java/com/company/orderhub/controller/OrderController.java`
    - `order-service/src/test/java/com/company/orderhub/service/OrderServiceTest.java`
  - **改动要点**：
    - 新增 `OrderPreviewResponse`（字段见 spec §1.5）；
    - `previewOrder` 只读编排：数量→商品/库存→聚合→风控→算价 `dryRun=true`→组装结论；
    - `OrderController` 新增 `POST /preview`（`@Valid` + `UserContext`）；
    - 单测覆盖 AC-12~AC-15，断言无扣库存/无落库/无 MQ/无退券。
  - **验证命令**：`mvn -pl order-service -am test -Dtest=OrderServiceTest`

- [x] **T6：全量门禁与交付摘要**
  - **对应 AC**：全部
  - **涉及文件**：
    - `docs/specs/changes/20261206-coupon-risk-preview/impl-summary.md`（新增）
  - **改动要点**：
    - 跑通全量 `mvn test`；
    - 检查 `git diff --stat` 无任务范围外改动、无新依赖；
    - 编写 `impl-summary.md`（改动清单、AC 映射、门禁结果、已知取舍）。
  - **验证命令**：`mvn test`

## 最终交付门禁（所有任务完成后必跑）

- [x] 全量编译与单元测试通过（`mvn test`）
- [x] 检查 `git diff --stat`，确认无任务范围外改动与多余依赖变更
- [x] 生成 `docs/specs/changes/20261206-coupon-risk-preview/impl-summary.md`
