# 验收与提交评审单（CR Review）：商品限购与上下架管理

> **能否提交**：`✅ 可直接提交`
> **评审与门禁**：第 `1` 轮收敛（`P0:0 / P1:0 / P2:0`）｜ 单测与覆盖率：`64/64 PASS`（新增 23 条），JaCoCo Diff 增量行 `25/25 (100.0%)` / 分支 `22/22 (100.0%)` ｜ 规模：`13` 个生产文件（`+106 / -2`）
> **上线前置动作**：先在 MySQL 执行 `sql/migration_20261213_product_purchase_limit.sql`，再发布 `order-common` + `order-service`（详看 §5.2）

---

## 1. 做了什么（3 句话速览）

- 商品模型与 DDL 新增单用户累计限购字段 per_user_limit（0/NULL 不限购），建品支持选填且非负校验，列表与详情查询透出该字段，迁移脚本与 init.sql 完全一致。
- 新增幂等上下架接口 PUT /api/v1/products/{sku}/status（支持 ON_SALE/OFF_SALE 互切，非法状态零查库拦截、同态直返不写库），下架仅拦截新下单与预览，不影响幂等重试及已下单的支付/取消/退款。
- 下单与预览在 ON_SALE 校验后、下游 RPC 前共享前置限购校验（仅计 PAID 与未超时 PENDING_PAYMENT，超限抛 409 PURCHASE_LIMIT_EXCEEDED 且零副作用），并在扣库存失败退券后通过 FOR SHARE 当前读精准区分并发下架与库存不足。

---

## 2. 人工必看 Hunk 清单（脚本按风险自动筛选 Top 3~5）

> 无需通读全量 Diff，点击下方链接定点抽查高风险改动点：

| # | 位置与方法（可点击直达） | 风险标签 | 建议重点看什么 |
| :-: | :--- | :--- | :--- |
| 1 | [ProductService.java:L83-L100](../../../../order-service/src/main/java/com/company/orderhub/service/ProductService.java#L83-L100)（`ProductService#updateStatus`） | `事务边界` | 确认事务范围、rollbackFor 与提交后副作用时机 |
| 2 | [ProductMapper.xml:L25-L41](../../../../order-service/src/main/resources/mapper/ProductMapper.xml#L25-L41)（`ProductMapper.xml`） | `SQL/并发/DDL` | 核对条件更新 WHERE、索引命中、参数化 #{} 与四方一致 |
| 3 | [OrderMapper.xml:L24-L40](../../../../order-service/src/main/resources/mapper/OrderMapper.xml#L24-L40)（`OrderMapper.xml`） | `SQL/并发/DDL` | 核对条件更新 WHERE、索引命中、参数化 #{} 与四方一致 |
| 4 | [migration_20261213_product_purchase_limit.sql:L1-L11](../../../../sql/migration_20261213_product_purchase_limit.sql#L1-L11)（`(new file)`） | `SQL/并发/DDL` | 核对条件更新 WHERE、索引命中、参数化 #{} 与四方一致 |
| 5 | [init.sql:L76-L83](../../../../sql/init.sql#L76-L83)（`CREATE TABLE IF NOT EXISTS `t_order` (`） | `SQL/并发/DDL` | 核对条件更新 WHERE、索引命中、参数化 #{} 与四方一致 |

---

## 3. Spec / Design 验收核对（区分验证强度）

> 图例：`🔎 审计符合（未实跑）` = 仅代码逻辑审计通过 ｜ `🧪 单测通过` = 已跑通单测 ｜ `🌐 verify 通过` = 已跑通端到端实测 ｜ `❌ 缺漏/偏差` = 未兑现

| 编号 | 预期行为与边界（来自 `design.md` §2） | 代码落点 | 验收结论 |
| :--- | :--- | :--- | :-: |
| `AC-1` | 建品传 perUserLimit=null 落 0、传 2 落 2 且列表与详情均透出；传 -1 由 Bean Validation 拦于入库前抛 400 PARAM_INVALID 且零落库 | `CreateProductRequest.java:L27-L28, Product.java:L20, ProductService.java:L63-L64` | `🧪 单测通过` |
| `AC-2` | PUT /api/v1/products/{sku}/status 支持 ON_SALE/OFF_SALE 互切与同态幂等（不执行多余 UPDATE）；非法状态先于查库抛 400 PARAM_INVALID，不存在 SKU 抛 404 PRODUCT_NOT_FOUND，且方法声明 @Transactional(rollbackFor = Exception.class) | `UpdateProductStatusRequest.java:L7-L10, ProductController.java:L55-L59, ProductService.java:L87-L99, ProductMapper.xml:L28-L32` | `🧪 单测通过` |
| `AC-3` | 下架商品新下单与预览于 RPC/写库前抛 409 PRODUCT_OFF_SALE；同幂等键重试直接返回原单；存量订单支付、取消（含回补库存）与退款不受商品下架影响 | `OrderService.java:L62-L70,L83-L85,L181-L183,L257-L372` | `🧪 单测通过` |
| `AC-4` | createOrder 与 previewOrder 在 ON_SALE 后、RPC 与库存校验前共享 validatePurchaseLimit，使用 long 差值防溢出，未超限放行、超限抛 409 PURCHASE_LIMIT_EXCEEDED 且零 RPC/扣库存/写库/发 MQ | `OrderService.java:L86,L184,L452-L465, ErrorCode.java:L19` | `🧪 单测通过` |
| `AC-5` | sumUserValidSkuQuantity 按 (user_id, sku) 仅统计 PAID、未超时 PENDING_PAYMENT 与 expires_at IS NULL 待支付，排除已超时、CANCELLED 与 REFUNDED，且跨用户与跨 SKU 隔离 | `OrderMapper.java:L19-L21, OrderMapper.xml:L27-L36` | `🧪 单测通过` |
| `AC-6` | 商品 perUserLimit 为 null 或 <= 0 时直接返回，跳过 sumUserValidSkuQuantity 聚合查询，存量不限购零额外开销 | `OrderService.java:L453-L456` | `🧪 单测通过` |
| `AC-7` | deductStockAboveSafety 返回 0 时先按 orderNo 幂等退券且不插订单，再经 selectStatusCurrentRead（FOR SHARE）复查状态：非空且非 ON_SALE 抛 409 PRODUCT_OFF_SALE，否则抛 409 INSUFFICIENT_STOCK | `OrderService.java:L132-L139, ProductMapper.java:L17, ProductMapper.xml:L34-L39` | `🧪 单测通过` |
| `AC-8` | sql/migration_20261213_product_purchase_limit.sql 与 sql/init.sql 的列定义及复合索引逐字一致，种子商品数据未改动且默认 per_user_limit=0 | `sql/init.sql:L18,L80, sql/migration_20261213_product_purchase_limit.sql:L6-L11` | `🔎 审计符合（未实跑）` |

- **改动边界与覆盖率核对**：契约锁 `ContractLock=OK` ｜ `无未经批准依赖` ｜ `无存量测试删行` ｜ **JaCoCo Diff**：行 `25/25 (100.0%)`、分支 `22/22 (100.0%)`（`ProductController` 1/1、`ProductService` 9/9 行 10/10 分支、`OrderService` 15/15 行 12/12 分支）。

---

## 4. 检出问题与项目规范核查

### 4.1 代码问题与评审建议（P0 / P1 阻断项 + P2 建议）

无检出代码问题。

### 4.2 项目约定与规范核查（`CONSTITUTION.md` / `RULE.md` / `AGENTS.md`）

已核对 `CONSTITUTION.md, AGENTS.md, RULE.md` 全部适用条款，无违规及例外项。

---

## 5. 编码期隐式拍板、上线检查单与待验证项

### 5.1 编码期隐式拍板（来自 `ai/impl-summary.md` §1）

| 编号 | 位置（文件:行号） | 决定 | 理由 | 备选方案 |
| :--- | :--- | :--- | :--- | :--- |
| `ID-1` | `ProductService.java:L63-L64` | `createProduct` 对 `perUserLimit < 0` 依赖 `CreateProductRequest` 的 `@Min(0)` Bean Validation（对齐既有 `safetyStock` 做法），Service 内仅做 `null -> 0` 兜底 | 严格贴合同方法 `safetyStock` 原仓风格（`SLOP-01`/`SLOP-04`）及 `spec.md §1.3` | 在 `ProductService#createProduct` 重复写 `if (perUserLimit < 0)`（与同方法 `safetyStock` 不一致） |
| `ID-2` | `OrderService.java:L457-L458` | `validatePurchaseLimit` 对 `sumUserValidSkuQuantity` 返回值做 `purchased == null ? 0L : purchased` 防御，并以 `product.getSku()` 传参 | SQL 已用 `COALESCE(..., 0)`，Java 侧防御对齐既有 `recentValidAmount`（`OrderService.java:L471`），同时避免单测未 stub 时拆箱 NPE；`product.getSku()` 贴合 `spec.md §1.2` 三参签名 | 直接拆箱 `long` 或为 `validatePurchaseLimit` 增加第 4 个 `sku` 参数 |

---

### 5.2 上线检查单与待验证项

- [ ] **DDL 迁移**：先执行 `sql/migration_20261213_product_purchase_limit.sql`（为 `t_product` 增 `per_user_limit` 列、为 `t_order` 增 `idx_order_user_sku_status` 索引），再打包发布 `order-common` + `order-service`
- [ ] **调用方联调**：同步前端/运营端适配新接口 `PUT /api/v1/products/{sku}/status`、商品响应新增字段 `perUserLimit` 及新错误码 `409 PURCHASE_LIMIT_EXCEEDED`
- [ ] **回滚预案**：代码回滚时 `per_user_limit` 默认 `0` 且新增索引无副作用，可直接回滚应用镜像无需回退表结构

**待验证项**：
- `AC-1..AC-7` 已通过 64 条单元测试与 100% JaCoCo Diff 增量覆盖率验证；真实 MySQL 8 环境下 `sumUserValidSkuQuantity` SQL 执行计划、`FOR SHARE` 并发下架当前读及 `migration_20261213_product_purchase_limit.sql` 迁移执行（`AC-8`），可按需运行 `/verify` 端到端实测验证。


---

<details>
<summary>展开查看：变更文件清单（13 个生产文件）与修复轮次记录</summary>

- `[MODIFIED]` `order-common/src/main/java/com/company/common/api/ErrorCode.java`（`+1/-0`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/controller/ProductController.java`（`+7/-0`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/dto/CreateProductRequest.java`（`+3/-0`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/entity/Product.java`（`+1/-0`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/mapper/OrderMapper.java`（`+4/-0`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/mapper/ProductMapper.java`（`+4/-0`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/service/OrderService.java`（`+22/-1`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/service/ProductService.java`（`+16/-0`）
- `[MODIFIED]` `order-service/src/main/resources/mapper/OrderMapper.xml`（`+11/-0`）
- `[MODIFIED]` `order-service/src/main/resources/mapper/ProductMapper.xml`（`+13/-0`）
- `[MODIFIED]` `sql/init.sql`（`+3/-1`）
- `[ADDED]` `order-service/src/main/java/com/company/orderhub/dto/UpdateProductStatusRequest.java`（`+10/-0`）
- `[ADDED]` `sql/migration_20261213_product_purchase_limit.sql`（`+11/-0`）

</details>
