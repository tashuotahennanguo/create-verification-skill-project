# 验收与提交评审单（CR Review）：商品安全库存 + 待支付订单超时失效 + 批量超时关单

> **能否提交**：`🟡 确认下方问题与建议后提交`
> **评审与门禁**：第 `1` 轮收敛（`P0:0 / P1:0 / P2:4`）｜ 编译与回归：`mvn test-compile` 通过，存量回归 `59/59` 全绿 ｜ 规模：`14` 个生产文件（`+179 / -8` 生产代码）
> **上线前置动作**：先执行 `sql/migration_20261206_safety_stock_order_expiry.sql` 再发布应用；通知前端/支付方适配 `409 ORDER_EXPIRED`（详见 §5.2 勾选单）

---

## 1. 做了什么（3 句话速览）

- 下单扣减与下单预览改为按 `stock - safety_stock` 计算可售量，后台人工调库 `adjustStock` 保持原语义（可击穿安全库存）。
- 新建待支付订单写入 `expires_at`（默认 +30 分钟），超时支付返 `409 ORDER_EXPIRED` 且近 24h 风控聚合自动释放额度；历史 `NULL` 单兼容不受影响。
- 新增 `POST /api/v1/orders/close-expired?limit=50`（1..200），逐笔独立事务 CAS 关单回补库存，事务提交后幂等退券并发 `ORDER_EXPIRED` 事件。

---

## 2. 人工必看 Hunk 清单（脚本按风险自动筛选 Top 3~5）

> 无需通读全量 Diff，点击下方链接定点抽查高风险改动点：

| # | 位置与方法（可点击直达） | 风险标签 | 建议重点看什么 |
| :-: | :--- | :--- | :--- |
| 1 | [ExpiredOrderCloser.java:L1-L31](../../../../order-service/src/main/java/com/company/orderhub/service/ExpiredOrderCloser.java#L1-L31)（`ExpiredOrderCloser#closeOne`） | `评审命中 / 事务边界` | 优先核对 F-2(P2)；确认事务范围、rollbackFor 与提交后副作用时机 |
| 2 | [OrderService.java:L265-L299](../../../../order-service/src/main/java/com/company/orderhub/service/OrderService.java#L265-L299)（`OrderService#closeExpiredOrders`） | `评审命中 / 外部依赖/容错` | 优先核对 F-4(P2)；确认强/弱依赖降级、超时隔离与补偿不误触发 |
| 3 | [OrderMapper.xml:L31-L63](../../../../order-service/src/main/resources/mapper/OrderMapper.xml#L31-L63)（`OrderMapper.xml`） | `SQL/并发/DDL` | 核对条件更新 WHERE、索引命中、参数化 #{} 与四方一致 |
| 4 | [migration_20261206_safety_stock_order_expiry.sql:L1-L13](../../../../sql/migration_20261206_safety_stock_order_expiry.sql#L1-L13)（`(new file)`） | `SQL/并发/DDL` | 核对条件更新 WHERE、索引命中、参数化 #{} 与四方一致 |
| 5 | [OrderController.java:L45-L55](../../../../order-service/src/main/java/com/company/orderhub/controller/OrderController.java#L45-L55)（`OrderController#closeExpiredOrders`） | `评审命中` | 优先核对 F-1(P2) |

---

## 3. Spec / Design 验收核对（区分验证强度）

> 图例：`🔎 审计符合（未实跑）` = 仅代码逻辑审计通过 ｜ `🧪 单测通过` = 已跑通单测 ｜ `🌐 verify 通过` = 已跑通端到端实测 ｜ `❌ 缺漏/偏差` = 未兑现

| 编号 | 预期行为与边界（来自 `design.md` §2） | 代码落点 | 验收结论 |
| :--- | :--- | :--- | :-: |
| `AC-1` | 下单按可售量扣减并落库 expiresAt；幂等重试完整带回 expiresAt | `OrderService.java:L113` | `🧪 单测通过` |
| `AC-2` | 建品 safetyStock 空落 0 / 传值落值；人工调库不受安全库存限制 | `ProductService.java:L58` | `🧪 单测通过` |
| `AC-3` | 未超时/NULL 可付；已超时返 409 ORDER_EXPIRED、非法状态返 INVALID_ORDER_STATUS，失败零副作用 | `OrderService.java:L250` | `🧪 单测通过` |
| `AC-4` | 预览超可售量直接抛 409 不调 RPC；safetyStock<0 或 limit 越界抛 400 零扫描 | `OrderService.java:L176` | `🧪 单测通过` |
| `AC-5` | 近 24h 风控聚合在 SQL 内排除已过期待支付单，额度即时释放 | `OrderService.java:L444` | `🧪 单测通过` |
| `AC-6` | 已核销券但扣减可售库存失败时，按 orderNo 幂等退券且不插订单 | `OrderService.java:L113` | `🧪 单测通过` |
| `AC-7` | 批量关单仅 CAS 命中项回补库存，提交后退券并发 ORDER_EXPIRED；未命中零副作用 | `ExpiredOrderCloser.java:L22` | `🧪 单测通过` |
| `AC-8` | 单笔关单异常隔离不中断整批；弱依赖退券/MQ 失败仅记日志不回滚已关单事务 | `OrderService.java:L265` | `🧪 单测通过` |

- **改动边界核对**：契约锁 `ContractLock=OK` ｜ `无未经批准依赖` ｜ `⚠️ 检出 6 处存量测试删行（须确认未削弱断言）`。

---

## 4. 检出问题与项目规范核查

### 4.1 代码问题与评审建议（P0 / P1 阻断项 + P2 建议）

| 编号 | 级别 | 规则/来源 | 位置 | 问题描述与实际影响 | 建议做法 |
| :--- | :-: | :--- | :--- | :--- | :--- |
| `F-1` | `P2` | `[RULE-SEC-01]` | `order-service/src/main/java/com/company/orderhub/controller/OrderController.java:L48` | `close-expired` 挂在用户态前缀 `/api/v1/orders/**`，任意登录用户均可触发全站批量关单（D-6 接受 demo 语义）（影响：生产化存在越权面） | 确认仅作内网/demo 备案，或迁至内部路径并加管理员鉴权 |
| `F-2` | `P2` | `PITFALL-TX-02` | `order-service/src/main/java/com/company/orderhub/service/ExpiredOrderCloser.java:L22` | `closeOne` 使用默认 REQUIRED，逐笔独立提交隐式依赖调用方无事务（影响：后续若被事务方法复用将破坏单笔隔离） | 显式改为 `@Transactional(propagation = REQUIRES_NEW, rollbackFor = Exception.class)` |
| `F-3` | `P2` | `DEFENSIVE-CFG` | `order-service/src/main/java/com/company/orderhub/service/OrderService.java:L149` | `auto-cancel-minutes <= 0` 缺少校验（影响：配置误填会导致新订单创建即过期） | 在配置属性加 `@Positive` |
| `F-4` | `P2` | `PITFALL-CONC-05` | `order-service/src/main/java/com/company/orderhub/service/OrderService.java:L290` | 逐笔同步退券 Feign 未配置显式短超时（默认读超时 60s）（影响：下游抖动且 limit=200 时占满请求线程） | 为该 Feign 客户端补短 connect/read 超时（如 1s/3s） |

### 4.2 项目约定与规范核查（`CONSTITUTION.md` / `RULE.md` / `AGENTS.md`）

| 规范编号与来源 | 级别 | 状态 | 位置 | 不符合/例外说明与处理建议 |
| :--- | :-: | :-: | :--- | :--- |
| `[RULE-SEC-01] (RULE.md)` | `P1` | `⚠️ 设计例外` | `OrderController.java:L48` | 用户态接口须校验归属权，但 `close-expired` 为全站批量入口；因 design.md D-6 已拍板接受 demo 语义未打回，上线前确认是否加内网隔离 |
| `DDL 注释同步 (CONSTITUTION)` | `P2` | `⚠️ 轻微遗漏` | `sql/init.sql` | `t_order_event_log.event_type` 列注释未补写 `ORDER_EXPIRED`，不影响运行 |

---

## 5. 编码期隐式拍板、上线检查单与待验证项

### 5.1 编码期隐式拍板（来自 `ai/impl-summary.md` §1）

| 编号 | 位置（文件:行号） | 决定 | 理由 | 备选方案 |
| :--- | :--- | :--- | :--- | :--- |
| `ID-5` | `OrderService.java:179-184` | `previewOrder` 可售量按 `stock==null → 0` 归一后再算 `stock - safetyStock(null→0)` | 保留原实现对 `stock` 为空的防御（脏数据同样返回 `INSUFFICIENT_STOCK`），同时与扣减 SQL 口径一致 | 直接 `(long) stock - safety`——`stock` 为 NULL 时 NPE，破坏既有防御 |
| `ID-6` | `OrderService.java:254-259` | `payOrder` 失败分支用**第二次** `LocalDateTime.now()` 与快照 `expiresAt` 比较（不复用条件更新入参的 `now`） | 严格按 `spec.md §1.2.4` 第 3 条"取当前时刻"；两者相差毫秒级，不影响语义，避免主观改写契约 | 复用同一个 `now`——差几十毫秒仍正确，但与契约文字不符 |
| `ID-7` | `OrderService.java:58` | `ExpiredOrderCloser` 作为**最后一个**构造器字段注入 | `spec.md §1.2.3` 允许"紧跟 gateway 之后或末尾"，末尾可让既有 7 参构造器仅追加 1 参，测试改动面最小 | 插到 `pricingRiskRpcGateway` 后——会平移后续 3 个参数位，diff 更大 |
| `ID-8` | `OrderService.java:284-288` | 批量关单 `catch (Exception ex)` 吞掉单笔失败并 `log.error`，不区分业务/运行时异常 | 契约要求"任何单笔异常必须捕获并继续"；CAS 未成功即未回补库存，唯一后果是留待下一轮扫描重试，无需补偿 | 仅 catch `RuntimeException`——会漏掉受检异常路径导致整批中断 |
| `ID-9` | `OrderServiceTest.java:923-927` | 把 AC-13 的"无 `@Transactional`"静态核对写成反射断言单测 | 让契约约束可回归，而非依赖人工评审时肉眼确认 | 仅留 CR 阶段人工核对——回归时易被无意加注解破坏 |

---

### 5.2 上线检查单与待验证项

- [ ] **DDL 迁移**：先执行 `sql/migration_20261206_safety_stock_order_expiry.sql` 再滚动发布应用
- [ ] **调用方联调**：核对新增接口/错误码是否已同步前端或上游调用方
- [ ] **回滚预案**：确认代码回滚时新增可空列/默认列无害（或已备好回滚脚本）

**待验证项**：
- **逐笔事务的真实提交/回滚未在 Spring 容器实测**：`ExpiredOrderCloser#closeOne` 的 `@Transactional(rollbackFor = Exception.class)` 由单测以 Mockito 验证语义（CAS 未命中不回补、命中回补），真实代理生效与"CAS 命中后才提交"留待 `/verify` 端到端取证。
- **顺序验证仅到调用序层面**：AC-13 的 `InOrder` 证明 `closeOne → releaseCouponSafely → publish` 的代码调用顺序，不等于跨 Bean 的事务提交时序已实测；`closeExpiredOrders` 无事务 + `closeOne` 独立事务的组合依赖 Spring 代理，属静态+单测保障。
- **AC-3 / AC-4 落在 `OrderServiceTest`**：`tasks.md` 把 `AC-3/AC-4` 列在 T3，但预览可售量逻辑在 `OrderService.previewOrder`，Phase 1 的 `ProductServiceTest` 无法覆盖，故本轮在 `OrderServiceTest` 补两条用例（与 AC 编号一致，非范围外改动）。
- **DDL/索引未在真实 MySQL 实跑**（承接 Phase 1）：`safety_stock`、`expires_at`、`idx_order_status_expires` 仅静态五方一致性核对，实际 `ALTER TABLE` 留待 `/verify`。


---

<details>
<summary>展开查看：变更文件清单（14 个生产文件）与修复轮次记录</summary>

- `[MODIFIED]` `order-common/src/main/java/com/company/common/api/ErrorCode.java`（`+1/-0`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/controller/OrderController.java`（`+5/-0`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/dto/CreateProductRequest.java`（`+3/-0`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/entity/Order.java`（`+1/-0`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/entity/Product.java`（`+1/-0`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/mapper/OrderMapper.java`（`+12/-1`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/mapper/ProductMapper.java`（`+2/-0`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/service/OrderService.java`（`+46/-4`）
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/service/ProductService.java`（`+2/-0`）
- `[MODIFIED]` `order-service/src/main/resources/mapper/OrderMapper.xml`（`+34/-2`）
- `[MODIFIED]` `order-service/src/main/resources/mapper/ProductMapper.xml`（`+8/-0`）
- `[MODIFIED]` `sql/init.sql`（`+4/-1`）
- `[ADDED]` `order-service/src/main/java/com/company/orderhub/service/ExpiredOrderCloser.java`（`+31/-0`）
- `[ADDED]` `sql/migration_20261206_safety_stock_order_expiry.sql`（`+13/-0`）

### 修复轮次记录

本轮为首次实现与最终 Phase，无 `MODE: FIX` 修复记录。

</details>
