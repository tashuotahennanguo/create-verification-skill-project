# 编码交接单（impl-summary）：商品限购与上下架管理

- **变更目录**：`docs/specs/changes/20261213-product-purchase-limit-shelf/`
- **当前状态**：`DONE`（Phase 1 + Phase 2 全部 T1~T4 生产代码已落盘，最终 Maven 编译与存量单测回归全部通过）
- **确定性门禁实录（整批统一编译 + 定向存量测试）**：
  - `mvn test-compile` → **PASS**（4 模块全部编译成功）
  - `mvn -pl order-service -am test "-Dtest=ProductServiceTest,OrderServiceTest" "-Dsurefire.failIfNoSpecifiedTests=false"` → **PASS**（41 run: `OrderServiceTest` 38 + `ProductServiceTest` 3, 0 failures, 0 errors, 0 skipped；未新增测试文件）

---

## 0. AC 落地对照表（全量 `AC-1..AC-8`，强绑定 `design.md` §2）

| AC 编号 | 实现位置（文件:行号） | 一句话核对（已落地行为与无副作用保障） |
| :--- | :--- | :--- |
| `AC-1` | `CreateProductRequest.java:L27-L28`, `Product.java:L20`, `ProductService.java:L63-L64` | `CreateProductRequest.perUserLimit` 加 `@Min(0)`（负值由 Bean Validation 拦于入库前）；空值落库 `0`，非空原样落库并在商品查询响应透出 |
| `AC-2` | `UpdateProductStatusRequest.java:L7-L10`, `ProductController.java:L55-L59`, `ProductService.java:L87-L99`, `ProductMapper.xml:L28-L32` | `@Transactional(rollbackFor = Exception.class)` 先校验 `ON_SALE`/`OFF_SALE`（非法零查库抛 `PARAM_INVALID`）→ 查库判存在（抛 `PRODUCT_NOT_FOUND`）→ 同态幂等直返不 `UPDATE` → 异态更新后重查返回 |
| `AC-3` | `OrderService.java:L62-L70,L83-L85,L181-L183,L257-L372` | 下架商品新下单/预览于 RPC 与写库前抛 `409 PRODUCT_OFF_SALE`；同幂等键命中直接返回原单；存量单 `payOrder`/`cancelOrder`/`refundOrder` 不校验 `product.status` 照常完成 |
| `AC-4` | `OrderService.java:L86,L184,L452-L465`, `ErrorCode.java:L19` | `createOrder` 与 `previewOrder` 在 `ON_SALE` 后、RPC 与库存校验前共用 `validatePurchaseLimit`，以 `long remaining = (long) perUserLimit - validPurchased` 防溢出，超限抛 `409 PURCHASE_LIMIT_EXCEEDED` 零副作用 |
| `AC-5` | `OrderMapper.java:L19-L21`, `OrderMapper.xml:L27-L36` | `sumUserValidSkuQuantity` 按 `(user_id, sku)` 仅聚合 `PAID`、未超时 `PENDING_PAYMENT`、`expires_at IS NULL` 待支付，排除超时/`CANCELLED`/`REFUNDED`，跨用户与跨 SKU 隔离 |
| `AC-6` | `OrderService.java:L453-L456` | `perUserLimit == null || perUserLimit <= 0` 直接 `return`，不调用 `orderMapper.sumUserValidSkuQuantity`，存量不限购零额外开销 |
| `AC-7` | `OrderService.java:L132-L139`, `ProductMapper.java:L17`, `ProductMapper.xml:L34-L39` | `deductStockAboveSafety == 0` 先 `releaseCouponSafely` 按 `orderNo` 幂等退券，再 `selectStatusCurrentRead(sku)`（`FOR SHARE` 当前读）：非空且非 `ON_SALE` 抛 `PRODUCT_OFF_SALE`，否则抛 `INSUFFICIENT_STOCK` |
| `AC-8` | `sql/init.sql:L18,L80`, `sql/migration_20261213_product_purchase_limit.sql:L6-L11` | `t_product.per_user_limit INT NOT NULL DEFAULT 0` 与 `t_order` 索引 `idx_order_user_sku_status(user_id, sku, status)` 两脚本逐字一致，未改既有种子商品数据 |

---

## 1. 实现决策日志（Implicit Decisions，必选）

| 编号 | 位置（文件:行号） | 决定 | 理由 | 备选方案 |
| :--- | :--- | :--- | :--- | :--- |
| `ID-1` | `ProductService.java:L63-L64` | `createProduct` 对 `perUserLimit < 0` 依赖 `CreateProductRequest` 的 `@Min(0)` Bean Validation（对齐既有 `safetyStock` 做法），Service 内仅做 `null -> 0` 兜底 | 严格贴合同方法 `safetyStock` 原仓风格（`SLOP-01`/`SLOP-04`）及 `spec.md §1.3` | 在 `ProductService#createProduct` 重复写 `if (perUserLimit < 0)`（与同方法 `safetyStock` 不一致） |
| `ID-2` | `OrderService.java:L457-L458` | `validatePurchaseLimit` 对 `sumUserValidSkuQuantity` 返回值做 `purchased == null ? 0L : purchased` 防御，并以 `product.getSku()` 传参 | SQL 已用 `COALESCE(..., 0)`，Java 侧防御对齐既有 `recentValidAmount`（`OrderService.java:L471`），同时避免单测未 stub 时拆箱 NPE；`product.getSku()` 贴合 `spec.md §1.2` 三参签名 | 直接拆箱 `long` 或为 `validatePurchaseLimit` 增加第 4 个 `sku` 参数 |

---

## 2. 已知未验证项与偏差（1~3 条）

- 本次编码阶段按约束仅编写生产代码，未新增任何测试用例（`AC-1..AC-7` 行为单测将在阶段 4 由 `java-tester` 并行补齐，真实 MySQL 并发/DDL 行为可按需通过 `/verify` 验证）。

---

## 3. Phase 交接备忘（Phase 1 + Phase 2 全量汇总）

- **改动范围核对**：全量共改 11 / 新 2 = 13 个生产文件（Phase 2 仅改 `OrderMapper.java`、`OrderMapper.xml`、`OrderService.java` 3 个文件，未触碰 Phase 1 文件、`pom.xml`、任何测试文件及 `design.md`/`ai/spec.md`/`ai/base.txt`）。
