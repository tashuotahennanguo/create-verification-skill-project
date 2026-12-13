# 原子任务清单（Tasks）：商品限购与上下架管理

> 本需求预计改动生产文件 13 个（`> 8`），按完整业务子域拆分为 `Phase 1`（契约、DDL 与商品限购/上下架管理）与 `Phase 2`（下单/预览限购校验与并发下架精准拦截）两批派发独立 `java-coder`。
>
> `java-coder` 按 `ai/spec.md` §1.1 的方法签名与参考行号直达修改（**同一文件多处修改时从下往上改**防行号漂移），连续完成本 Phase 全部任务并勾选 `[x]`；**不在每个 Task 中途重复跑 `mvn test-compile`**，本 Phase 全部写完后在下方门禁**统一编译 1 次**；**不新增任何测试用例**。

## Phase 1：契约、DDL 与商品限购/上下架管理

- [x] **T1**：DDL、迁移脚本与共享错误码
  - **对应决策 / AC**：`D-1, D-3` ｜ `AC-1, AC-8`
  - **涉及文件与方法签名锚点**：
    - `sql/init.sql`（`≈L17-L18`, `≈L77-L79`）
    - `sql/migration_20261213_product_purchase_limit.sql`（新增，参考 `sql/migration_20261206_safety_stock_order_expiry.sql`）
    - `order-common/src/main/java/com/company/common/api/ErrorCode.java` :: `ErrorCode`（`≈L18`）
  - **改动要点**：`t_product` 增 `per_user_limit INT NOT NULL DEFAULT 0`；`t_order` 增索引 `idx_order_user_sku_status(user_id, sku, status)`；迁移脚本与 `init.sql` 逐字一致且不改种子数据；`ErrorCode` 新增 `PURCHASE_LIMIT_EXCEEDED("PURCHASE_LIMIT_EXCEEDED", 409, "超过该商品单用户累计限购数量")`。

- [x] **T2**：商品 Entity、DTO、Mapper 与上下架/建品业务逻辑
  - **对应决策 / AC**：`D-1, D-2, D-5, B-1, B-2` ｜ `AC-1, AC-2`
  - **涉及文件与方法签名锚点**：
    - `order-service/src/main/java/com/company/orderhub/entity/Product.java` :: `Product`（`≈L19`）
    - `order-service/src/main/java/com/company/orderhub/dto/CreateProductRequest.java` :: `CreateProductRequest`（`≈L25`）
    - `order-service/src/main/java/com/company/orderhub/dto/UpdateProductStatusRequest.java`（新增，参考同包 `AdjustStockRequest.java`）
    - `order-service/src/main/java/com/company/orderhub/mapper/ProductMapper.java` :: `ProductMapper`（`≈L13`）
    - `order-service/src/main/resources/mapper/ProductMapper.xml` :: `<mapper>`（`≈L26`）
    - `order-service/src/main/java/com/company/orderhub/service/ProductService.java` :: `createProduct`（`≈L50`）& 新增 `updateStatus`（`≈L83`）
    - `order-service/src/main/java/com/company/orderhub/controller/ProductController.java` :: `ProductController`（`≈L52`）
  - **改动要点**：`Product` 与 `CreateProductRequest` 增 `perUserLimit`（`@Min(0)`，建品空落 `0`）；`ProductMapper` + XML 新增 `updateStatus` 与 `selectStatusCurrentRead`（`FOR SHARE`）；`ProductService` 新增 `@Transactional(rollbackFor = Exception.class) Product updateStatus(String sku, String status)`（先验 `ON_SALE`/`OFF_SALE`、查库判存在、同态幂等直返、否则更新并重查返回）；`ProductController` 新增 `PUT /{sku}/status`。
  - **Phase 1 门禁**：统一执行 1 次 `mvn test-compile` + 定向存量回归 `mvn -pl order-service -am test "-Dtest=ProductServiceTest" "-Dsurefire.failIfNoSpecifiedTests=false"`；将 Phase 1 进度与交接备忘写入 `ai/impl-summary.md`（含 §3 交接备忘）。

## Phase 2：下单/预览限购校验与并发下架精准拦截

- [x] **T3**：订单历史有效购买量汇总 Mapper（接口 + XML）
  - **对应决策 / AC**：`D-4, Q-1` ｜ `AC-4, AC-5`
  - **涉及文件与方法签名锚点**：
    - `order-service/src/main/java/com/company/orderhub/mapper/OrderMapper.java` :: `OrderMapper`（`≈L17`）
    - `order-service/src/main/resources/mapper/OrderMapper.xml` :: `<mapper>`（`≈L25`）
  - **改动要点**：新增 `Long sumUserValidSkuQuantity(@Param("userId") String userId, @Param("sku") String sku, @Param("now") LocalDateTime now)`，SQL 按 `ai/spec.md §1.4.3` 仅统计 `PAID` 与未超时 `PENDING_PAYMENT`（严格 `#{}` 参数化）。

- [x] **T4**：`OrderService` 下单/预览限购校验与并发下架精准判错
  - **对应决策 / AC**：`D-4, D-5, B-3, B-4` ｜ `AC-3, AC-4, AC-5, AC-6, AC-7`
  - **涉及文件与方法签名锚点**：
    - `order-service/src/main/java/com/company/orderhub/service/OrderService.java` :: `validatePurchaseLimit`（新增 `≈L445`）、`previewOrder`（`≈L176`）、`createOrder`（`≈L131`, `≈L83`）（**同一文件从下往上修改**）
  - **改动要点**：抽取 `validatePurchaseLimit(userId, product, quantity)`（`perUserLimit == null || perUserLimit <= 0` 直接跳过；用 `long remaining = (long) perUserLimit - validPurchased` 防溢出；超限抛 `PURCHASE_LIMIT_EXCEEDED`），在 `createOrder` 与 `previewOrder` 的 `ON_SALE` 检查之后、所有 RPC 与库存校验之前调用；`createOrder` 中 `deductStockAboveSafety == 0` 退券后通过 `productMapper.selectStatusCurrentRead(sku)` 判别非空且非 `ON_SALE` 时抛 `PRODUCT_OFF_SALE`，否则抛 `INSUFFICIENT_STOCK`；不改 `payOrder`/`cancelOrder`/`refundOrder`。

## 最终交付门禁（Phase 2 全部写完后统一执行 1 次）

- [x] 对照 `design.md` §2 `AC-1..AC-8`、`ai/spec.md` §2-§3 与 `java-backend-pitfalls` 完成生产代码自检（事务/SQL/并发/安全/溢出；核对 `Product / ProductMapper / OrderMapper / init.sql / migration` 五方一致）
- [x] **统一编译 1 次与存量回归**：执行 `mvn test-compile` 与定向存量单测 `mvn -pl order-service -am test "-Dtest=ProductServiceTest,OrderServiceTest" "-Dsurefire.failIfNoSpecifiedTests=false"`（不跑全量 `mvn test`、不新增测试文件）
- [x] 检查 `git status --short`（含 untracked）与 `git diff --stat`，确认无范围外改动、无多余依赖、未新增测试文件、未修改 `design.md`/`ai/spec.md`/`ai/base.txt`
- [x] 按 `impl-summary-template.md` 补全精简 `docs/specs/changes/20261213-product-purchase-limit-shelf/ai/impl-summary.md`（必填 **§0《AC 落地对照表》**、门禁实录、§1《实现决策日志》、§2 未验证项）
