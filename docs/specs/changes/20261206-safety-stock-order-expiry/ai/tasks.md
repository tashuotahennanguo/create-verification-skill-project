# 原子任务清单（Tasks）：商品安全库存 + 待支付订单超时失效 + 批量超时关单

> 按 Java 依赖顺序自底向上执行。`java-coder` 每完成一个任务立即运行对应验证命令，通过后将 `[ ]` 更新为 `[x]`。
>
> **分批派发**：总任务数 `8 > 5`，按 `Phase 1`（契约与数据层）/ `Phase 2`（编排、接口与回归）两批派发独立 `java-coder` 子会话；Phase 1 结束须在 `ai/impl-summary.md` §3 写入《Phase 交接备忘》。

## 任务列表

### Phase 1：契约、DDL 与数据层

- [x] **T1：DDL 与存量迁移脚本**
  - **对应决策 / AC**：`D-1, D-2` ｜ `AC-20`（列清单一致性静态核对）
  - **涉及文件**：
    - `sql/init.sql`
    - `sql/migration_20261206_safety_stock_order_expiry.sql`（新增）
  - **改动要点**：`t_product` 增 `safety_stock INT NOT NULL DEFAULT 0`；`t_order` 增 `expires_at DATETIME NULL` 与 `KEY idx_order_status_expires(status, expires_at)`；迁移脚本严格按 `spec.md §1.4.2`；**不得改动任何种子数据**。
  - **验证命令**：`git diff sql/`（人工核对 DDL 与 `spec.md §1.4` 逐字一致）

- [x] **T2：共享错误码、Entity 与请求 DTO**
  - **对应决策 / AC**：`D-1, D-2, D-3` ｜ `AC-5, AC-18`（编译基础）
  - **涉及文件**：
    - `order-common/src/main/java/com/company/common/api/ErrorCode.java`
    - `order-service/src/main/java/com/company/orderhub/entity/Product.java`
    - `order-service/src/main/java/com/company/orderhub/entity/Order.java`
    - `order-service/src/main/java/com/company/orderhub/dto/CreateProductRequest.java`
  - **改动要点**：`ErrorCode` 增 `ORDER_EXPIRED("ORDER_EXPIRED", 409, "订单已超时")`；`Product` 增 `Integer safetyStock`；`Order` 增 `LocalDateTime expiresAt`；`CreateProductRequest` 增可选 `Integer safetyStock` + `@Min(value = 0, message = "安全库存不能为负数")`。
  - **验证命令**：`mvn test-compile`

- [x] **T3：商品安全库存扣减与创建逻辑（先测后写）**
  - **对应决策 / AC**：`D-1` ｜ `AC-3, AC-4, AC-18, AC-19`
  - **涉及文件**：
    - `order-service/src/main/java/com/company/orderhub/mapper/ProductMapper.java`
    - `order-service/src/main/resources/mapper/ProductMapper.xml`
    - `order-service/src/main/java/com/company/orderhub/service/ProductService.java`
    - `order-service/src/test/java/com/company/orderhub/service/ProductServiceTest.java`（新增）
  - **改动要点**：新增 `deductStockAboveSafety`（`AND stock - safety_stock >= #{quantity}`）；`createProduct` 落库 `safetyStock = request.getSafetyStock() == null ? 0 : ...`；**`adjustStock` 与 `deductStock` 保持原样**。先写 `ProductServiceTest`（覆盖 AC-18/AC-19），再实现。
  - **验证命令**：`mvn -pl order-service -am test "-Dtest=ProductServiceTest" "-Dsurefire.failIfNoSpecifiedTests=false"`

- [x] **T4：订单数据访问层（Mapper 接口 + XML）**
  - **对应决策 / AC**：`D-2, D-3, D-4, D-5` ｜ `AC-9, AC-10, AC-15, AC-16, AC-20`
  - **涉及文件**：
    - `order-service/src/main/java/com/company/orderhub/mapper/OrderMapper.java`
    - `order-service/src/main/resources/mapper/OrderMapper.xml`
  - **改动要点**：`selectByUserAndIdempotencyKey` 列清单补 `expires_at`；`sumRecentValidOrderAmountCents` 增 `now` 参数并加过期排除条件；新增 `updateStatusToPaidIfNotExpired`、`selectExpiredPendingOrders`、`cancelExpiredIfPending`（SQL 严格按 `spec.md §1.4.3`，全部 `#{}`）。
  - **验证命令**：`mvn test-compile` + `git diff order-service/src/main/resources/mapper/`

### Phase 2：核心编排、接口与回归测试

- [x] **T5：`ExpiredOrderCloser` 逐单事务组件（先测后写）**
  - **对应决策 / AC**：`D-5` ｜ `AC-15, AC-16`
  - **涉及文件**：
    - `order-service/src/main/java/com/company/orderhub/service/ExpiredOrderCloser.java`（新增）
    - `order-service/src/test/java/com/company/orderhub/service/ExpiredOrderCloserTest.java`（新增）
  - **改动要点**：`@Service` + `@Transactional(rollbackFor = Exception.class) boolean closeOne(Order order, LocalDateTime now)`：CAS 未命中返回 `false` 且不回补库存；命中后 `restoreStock(sku, quantity)` 并返回 `true`。先写两条 AC 单测再实现。
  - **验证命令**：`mvn -pl order-service -am test "-Dtest=ExpiredOrderCloserTest" "-Dsurefire.failIfNoSpecifiedTests=false"`

- [x] **T6：`OrderService` 下单/预览/支付/风控聚合/时间线（先测后写）**
  - **对应决策 / AC**：`D-1, D-2, D-3, D-4` ｜ `AC-1, AC-2, AC-5, AC-6, AC-7, AC-8, AC-9, AC-10, AC-17`
  - **涉及文件**：
    - `order-service/src/main/java/com/company/orderhub/service/OrderService.java`
    - `order-service/src/test/java/com/company/orderhub/service/OrderServiceTest.java`
  - **改动要点**：注入 `ExpiredOrderCloser`（同步修正测试构造器）；`createOrder` 改用 `deductStockAboveSafety` 并写入 `expiresAt`；`previewOrder` 用 `stock - safety_stock` 判断；`payOrder` 改用 `updateStatusToPaidIfNotExpired` 并按 `spec.md §1.2.4` 区分 `ORDER_EXPIRED` / `INVALID_ORDER_STATUS`；`recentValidAmount` 传三分量；`summarize` 增 `ORDER_EXPIRED → 订单超时关闭`。**本任务不实现 `closeExpiredOrders`**。
  - **验证命令**：`mvn -pl order-service -am test "-Dtest=OrderServiceTest" "-Dsurefire.failIfNoSpecifiedTests=false"`

- [x] **T7：`OrderService#closeExpiredOrders` 批量关闭编排（先测后写）**
  - **对应决策 / AC**：`D-5, D-6` ｜ `AC-11, AC-12, AC-13, AC-14`
  - **涉及文件**：
    - `order-service/src/main/java/com/company/orderhub/service/OrderService.java`
    - `order-service/src/test/java/com/company/orderhub/service/OrderServiceTest.java`
  - **改动要点**：按 `spec.md §1.2.4` 第 4 条实现：`limit` 校验、扫描、逐笔 `closeOne` + `try/catch` 隔离、事务提交后 `releaseCouponSafely` 与 `ORDER_EXPIRED` 发布、返回关闭笔数；**禁止**在方法上加 `@Transactional`。单测用 `InOrder` 验证调用顺序。
  - **验证命令**：`mvn -pl order-service -am test "-Dtest=OrderServiceTest" "-Dsurefire.failIfNoSpecifiedTests=false"`

- [x] **T8：Controller 暴露 `POST /api/v1/orders/close-expired`**
  - **对应决策 / AC**：`D-5, D-6` ｜ `AC-14`
  - **涉及文件**：
    - `order-service/src/main/java/com/company/orderhub/controller/OrderController.java`
  - **改动要点**：`@PostMapping("/close-expired")` + `@RequestParam(defaultValue = "50") int limit` → `Result.ok(orderService.closeExpiredOrders(limit))`；不新增 DTO、不改鉴权配置。
  - **验证命令**：`mvn test`

## 最终交付门禁（所有任务完成后必跑）

- [x] 对照 `java-backend-pitfalls` 完成交付前自检（事务/SQL/并发/安全/溢出；核对 `Entity / Mapper 接口 / Mapper XML / sql/init.sql / migration` 五方一致）
- [x] 全量编译与单元测试通过（`mvn test`，0 失败 0 错误 0 跳过，保留新鲜 `target/surefire-reports/TEST-*.xml` 供 CR 审阅台实证核验）
- [x] 检查 `git status --short` 与 `git diff --stat`（含新增 untracked 文件），确认无范围外改动、无多余依赖、未修改 `design.md` / `ai/spec.md` / `ai/base.txt`
- [x] 按 `impl-summary-template.md` 写入精简 `ai/impl-summary.md`（门禁实录、《实现决策日志》、未验证项与 Phase 交接备忘）
