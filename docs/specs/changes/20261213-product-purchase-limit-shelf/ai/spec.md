# 执行契约（Spec）：商品限购与上下架管理

- **对应技术方案**：`design.md`（已确认；默认选项 `Q-1=A`、`Q-2=A`、`Q-3=A`；继承决策 `D-1..D-5`、行为变化 `B-1..B-4` 与验收标准 `AC-1..AC-8`）
- **适用仓库宪章**：`CONSTITUTION.md`、`RULE.md`

---

## 1. 精确代码契约

### 1.1 涉及模块、方法签名锚点与已盘点调用方

> **快速定位约定**：`java-coder` 按方法签名 + 参考行号直达修改，**同一文件多处修改时从下往上改**防行号漂移。

| 模块 | 文件路径与方法签名锚点 | 操作 | 关联决策 | 改动要点与已盘点调用方 |
| :--- | :--- | :--- | :--- | :--- |
| `sql` | `sql/init.sql`（`≈L17-L18`, `≈L77-L79`） | 修改 | `D-1` | `t_product` 增列 `per_user_limit`；`t_order` 增索引 `idx_order_user_sku_status`；**不改动既有种子数据** |
| `sql` | `sql/migration_20261213_product_purchase_limit.sql`（参考 `sql/migration_20261206_safety_stock_order_expiry.sql`） | 新增 | `D-1` | 存量库一次性迁移脚本，与 `sql/init.sql` 定义逐字一致 |
| `order-common` | `order-common/src/main/java/com/company/common/api/ErrorCode.java` :: `ErrorCode`（`≈L18`） | 修改 | `D-3` | 新增 `PURCHASE_LIMIT_EXCEEDED("PURCHASE_LIMIT_EXCEEDED", 409, "超过该商品单用户累计限购数量")` |
| `order-service` | `order-service/src/main/java/com/company/orderhub/entity/Product.java` :: `Product`（`≈L19`） | 修改 | `D-1` | 新增字段 `private Integer perUserLimit;`（位于 `safetyStock` 之后） |
| `order-service` | `order-service/src/main/java/com/company/orderhub/dto/CreateProductRequest.java` :: `CreateProductRequest`（`≈L25`） | 修改 | `D-1` | 新增可选字段 `@Min(value = 0, message = "单用户限购件数不能为负数") private Integer perUserLimit;` |
| `order-service` | `order-service/src/main/java/com/company/orderhub/dto/UpdateProductStatusRequest.java`（参考同包 `AdjustStockRequest.java`） | 新增 | `D-2` | 新增上下架请求 DTO，含 `@NotBlank(message = "商品状态不能为空") private String status;` |
| `order-service` | `order-service/src/main/java/com/company/orderhub/mapper/ProductMapper.java` :: `ProductMapper`（`≈L13`） | 修改 | `D-2, D-5` | 新增 `updateStatus(@Param("sku") String sku, @Param("status") String status)` 与 `selectStatusCurrentRead(@Param("sku") String sku)` |
| `order-service` | `order-service/src/main/resources/mapper/ProductMapper.xml` :: `<mapper>`（`≈L26`） | 修改 | `D-2, D-5` | 实现 `updateStatus` 与 `selectStatusCurrentRead`（MySQL 8 `FOR SHARE` 当前读，避免 `REPEATABLE READ` 快照误判） |
| `order-service` | `order-service/src/main/java/com/company/orderhub/service/ProductService.java` :: `createProduct`（`≈L50`）& 新增 `updateStatus`（`≈L83`） | 修改 | `D-1, D-2` | `createProduct` 写入 `perUserLimit`（null 落 0）；新增 `@Transactional(rollbackFor = Exception.class) Product updateStatus(String sku, String status)`；调用方：`ProductController.java:L45` |
| `order-service` | `order-service/src/main/java/com/company/orderhub/controller/ProductController.java` :: `ProductController`（`≈L52`） | 修改 | `D-2` | 新增 `@PutMapping("/{sku}/status")` 调用 `productService.updateStatus(sku, request.getStatus())` |
| `order-service` | `order-service/src/main/java/com/company/orderhub/mapper/OrderMapper.java` :: `OrderMapper`（`≈L17`） | 修改 | `D-4` | 新增 `Long sumUserValidSkuQuantity(@Param("userId") String userId, @Param("sku") String sku, @Param("now") LocalDateTime now)` |
| `order-service` | `order-service/src/main/resources/mapper/OrderMapper.xml` :: `<mapper>`（`≈L25`） | 修改 | `D-4` | 实现 `sumUserValidSkuQuantity`（仅统计 `PAID` + 未超时 `PENDING_PAYMENT`，严格 `#{}` 绑定） |
| `order-service` | `order-service/src/main/java/com/company/orderhub/service/OrderService.java` :: `createOrder`（`≈L83, L131`）、`previewOrder`（`≈L176`）、新增 `validatePurchaseLimit`（`≈L445`） | 修改 | `D-4, D-5` | 两方法在 `ON_SALE` 后调用 `validatePurchaseLimit`；`createOrder` 扣库存返回 0 退券后通过 `selectStatusCurrentRead` 区分 `PRODUCT_OFF_SALE` 与 `INSUFFICIENT_STOCK`；调用方：`OrderController.java:L40, L45` |

### 1.2 接口 / 方法签名与 DTO 契约

- **新增对外接口**：`PUT /api/v1/products/{sku}/status`
  - 鉴权：沿用 `ProductController` 现状（不在 `AuthInterceptor` 的 `/api/v1/orders/**` 路径下）。
  - 请求 DTO：`com.company.orderhub.dto.UpdateProductStatusRequest`
    - `status`：`String`，`@NotBlank(message = "商品状态不能为空")`，Service 层执行 `trim()` 并校验仅允许 `"ON_SALE"` 或 `"OFF_SALE"`。
  - 响应结构：`Result<Product>`（HTTP 200，返回更新后的完整商品对象，含 `perUserLimit` 与最新 `status`）。
- **增量建品请求 DTO**：`com.company.orderhub.dto.CreateProductRequest`
  - 新增 `perUserLimit`：`Integer`，`@Min(value = 0, message = "单用户限购件数不能为负数")`，可空；缺省落库 `0`。
- **增量商品实体 / 响应**：`com.company.orderhub.entity.Product`
  - 新增 `perUserLimit`：`Integer`（`GET /api/v1/products` 与 `GET /api/v1/products/{sku}` 自动透出）。
- **核心 Service 方法签名**：
  - `Product ProductService.updateStatus(String sku, String status)`
  - `private void OrderService.validatePurchaseLimit(String userId, Product product, int quantity)`

### 1.3 错误码与异常契约

| 触发条件 | 抛出异常 / ErrorCode | HTTP 状态 | 错误文案要求 |
| :--- | :--- | :-: | :--- |
| 建品 `perUserLimit < 0`（Bean Validation） | `MethodArgumentNotValidException` → `ErrorCode.PARAM_INVALID` | `400` | `perUserLimit: 单用户限购件数不能为负数` |
| 上下架 `status` 为空（Bean Validation） | `MethodArgumentNotValidException` → `ErrorCode.PARAM_INVALID` | `400` | `status: 商品状态不能为空` |
| 上下架 `status` 非 `ON_SALE`/`OFF_SALE` | `BizException(ErrorCode.PARAM_INVALID)` | `400` | `商品状态仅支持 ON_SALE 或 OFF_SALE` |
| 上下架目标 SKU 不存在 | `BizException(ErrorCode.PRODUCT_NOT_FOUND)` | `404` | `商品不存在: <sku>` |
| 下架商品新下单、预览或并发扣减时已下架 | `BizException(ErrorCode.PRODUCT_OFF_SALE)` | `409` | `商品已下架: <sku>` |
| 用户同 SKU 有效已购 + 本次数量 > `perUserLimit` | `BizException(ErrorCode.PURCHASE_LIMIT_EXCEEDED)` | `409` | `商品 <sku> 单用户累计限购 <limit> 件，已有效购买 <purchased> 件，本次无法再购买 <qty> 件` |

### 1.4 数据层 / DDL / SQL 契约

#### 1.4.1 `sql/init.sql` 增量
- `t_product` 表在 `safety_stock` 列后新增：
  ```sql
    `per_user_limit` INT NOT NULL DEFAULT 0 COMMENT '单用户累计限购件数，0 表示不限购',
  ```
- `t_order` 表索引区新增：
  ```sql
    KEY `idx_order_user_sku_status` (`user_id`, `sku`, `status`)
  ```
- 种子数据 `INSERT INTO t_product` 保持不变（`per_user_limit` 走列默认值 `0`）。

#### 1.4.2 新增迁移脚本 `sql/migration_20261213_product_purchase_limit.sql`
```sql
-- 存量库一次性迁移脚本：商品单用户累计限购 + 订单用户SKU限购索引
-- 执行示例: mysql -u root -p < sql/migration_20261213_product_purchase_limit.sql

USE `order_hub`;

ALTER TABLE `t_product`
  ADD COLUMN `per_user_limit` INT NOT NULL DEFAULT 0
    COMMENT '单用户累计限购件数，0 表示不限购' AFTER `safety_stock`;

ALTER TABLE `t_order`
  ADD KEY `idx_order_user_sku_status` (`user_id`, `sku`, `status`);
```

#### 1.4.3 Mapper SQL（全部使用 `#{}` 参数绑定，严禁 `${}`）
- `ProductMapper.xml`：
  ```xml
    <update id="updateStatus">
        UPDATE t_product
        SET status = #{status}
        WHERE sku = #{sku}
    </update>

    <select id="selectStatusCurrentRead" resultType="java.lang.String">
        SELECT status
        FROM t_product
        WHERE sku = #{sku}
        FOR SHARE
    </select>
  ```
- `OrderMapper.xml`：
  ```xml
    <select id="sumUserValidSkuQuantity" resultType="java.lang.Long">
        SELECT COALESCE(SUM(quantity), 0)
        FROM t_order
        WHERE user_id = #{userId}
          AND sku = #{sku}
          AND (
            status = 'PAID'
            OR (status = 'PENDING_PAYMENT' AND (expires_at IS NULL OR expires_at &gt; #{now}))
          )
    </select>
  ```

---

## 2. 业务规则与不变量（Invariants）

1. **不限购口径（`D-1`）**：`perUserLimit == null || perUserLimit <= 0` 一律视为不限购，直接跳过 `sumUserValidSkuQuantity` 查询。
2. **上下架状态机（`D-2, B-2`）**：仅接受 `ON_SALE` / `OFF_SALE`；先校验状态合法性再查库；目标态与当前态一致时幂等返回当前 `Product` 不执行多余 `UPDATE`；不改 `payOrder` / `cancelOrder` / `refundOrder` / `closeExpiredOrders` / `adjustStock`。
3. **限购有效口径（`Q-1=A, D-4`）**：仅计入同 `(userId, sku)` 下 `status = 'PAID'` 或 `status = 'PENDING_PAYMENT' AND (expires_at IS NULL OR expires_at > now)` 的订单件数；`CANCELLED`、`REFUNDED` 及已超时待支付单不计入。
4. **校验顺序与零副作用（`D-4`）**：`createOrder` 中顺序为「幂等命中直返 → 单笔上限 → 商品存在 → `ON_SALE` → `validatePurchaseLimit` → 下游风控/算价 RPC → 扣库存」；`previewOrder` 顺序为「单笔上限 → 商品存在 → `ON_SALE` → `validatePurchaseLimit` → 可售库存 → 下游 RPC」。限购判断使用 `long remaining = (long) perUserLimit - validPurchased; if (quantity > remaining)` 杜绝整型溢出。
5. **并发下架精准判错（`D-5, B-4`）**：`createOrder` 中 `deductStockAboveSafety` 返回 `0` 时，先调用 `releaseCouponSafely(pricing.getAppliedCouponCode(), orderNo)`，再调用 `productMapper.selectStatusCurrentRead(sku)` 当前读最新状态；若返回非空且非 `"ON_SALE"`，抛 `PRODUCT_OFF_SALE`，否则抛 `INSUFFICIENT_STOCK`。

---

## 3. 可验证验收标准（直接引用 `design.md` §2，仅写技术增量）

| AC 编号 | 代码层技术补充 |
| :--- | :--- |
| `AC-2` | `ProductService#updateStatus` 必须标注 `@Transactional(rollbackFor = Exception.class)`；非法状态在 `getBySku` 之前拦截；同态幂等不调用 `productMapper.updateStatus` |
| `AC-4` | `createOrder` 与 `previewOrder` 复用同一 `validatePurchaseLimit` 辅助方法，位于 `ON_SALE` 校验之后、所有 RPC 与库存判断之前 |
| `AC-6` | `perUserLimit` 为 `null` 或 `<= 0` 时不得调用 `orderMapper.sumUserValidSkuQuantity` |
| `AC-7` | `deductStockAboveSafety == 0` 时先退券再调用 `productMapper.selectStatusCurrentRead(sku)`，返回非空且非 `"ON_SALE"` 抛 `PRODUCT_OFF_SALE`，否则抛 `INSUFFICIENT_STOCK`（确保老单测未 stub `selectStatusCurrentRead` 时仍抛 `INSUFFICIENT_STOCK`） |

---

## 4. 编码红线（来自 CONSTITUTION、RULE、Ponytail 与 Pitfalls）

- 严格遵守 `CONSTITUTION.md`、`RULE.md`（`RULE-JSON-01` / `RULE-SEC-01` / `RULE-TX-01`）、`java-anti-slop`（`SLOP-01..06`）与 `java-backend-pitfalls`（`TX/SQL/CONC/SEC/JAVA`）：不新增多余抽象接口、不引入新 Maven 依赖、不改动任务范围外文件。
- **不新增任何测试用例**：`java-coder` 仅实现生产代码，交付门禁仅执行受影响模块编译（`test-compile`）与直接关联的存量测试类（`ProductServiceTest` / `OrderServiceTest`，不跑全量 `mvn test`）。
- 禁止修改 `design.md`、`ai/spec.md`、`ai/base.txt`。
- 若实现中遇到未写死的细节需自行取舍，必须在 `ai/impl-summary.md` 的《实现决策日志》如实记录。

---

## 5. 原子任务清单与交付门禁

见 `ai/tasks.md`（改动生产文件 13 个 > 8，按业务子域分 Phase 1 / Phase 2 派发）。
