# 编码交接单（impl-summary）：商品安全库存 + 待支付订单超时失效 + 批量超时关单

> 本文件是 `java-coder` 给下游（后续 Phase / `java-reviewer` / `cr-review.html`）的**极简交接备忘**。不重复罗列 `tasks.md` 任务表、`git diff` 文件清单或 AC 全表。

- **变更目录**：`docs/specs/changes/20261206-safety-stock-order-expiry`
- **当前状态**：`DONE`（T1~T8 全部 `[x]`，最终门禁已跑通）
- **确定性门禁实录**（最后一次源码改动之后实测，Windows PowerShell）：

| 命令 | 结果 |
| :--- | :--- |
| `mvn -pl order-service -am test "-Dtest=ExpiredOrderCloserTest" "-Dsurefire.failIfNoSpecifiedTests=false"`（T5 RED，先测后写） | `Tests run: 2, Failures: 0, Errors: 2`（`UnsupportedOperation` 骨架），EXIT=1 |
| 同上（T5 GREEN） | `Tests run: 2, Failures: 0, Errors: 0, Skipped: 0`，EXIT=0 |
| `... "-Dtest=OrderServiceTest" ...`（T6 RED） | `Tests run: 33, Failures: 4, Errors: 8`（AC-1/3/5/6/7/8/9/17 真实红灯），EXIT=1 |
| 同上（T6 GREEN） | `Tests run: 33, Failures: 0, Errors: 0, Skipped: 0`，EXIT=0 |
| 同上（T7 RED） | `Tests run: 38, Failures: 1, Errors: 3`（AC-11/12/13/14），EXIT=1 |
| 同上（T7 GREEN） | `Tests run: 38, Failures: 0, Errors: 0, Skipped: 0`，EXIT=0 |
| **`mvn test`（最终全量）** | pricing-risk-service `16` + order-service `43`（OrderService 38 / ProductService 3 / ExpiredOrderCloser 2）= **59 通过，Failures 0 / Errors 0 / Skipped 0**，`BUILD SUCCESS`，EXIT=0 |
| surefire 产物 | `order-service/target/surefire-reports/TEST-*.xml`（3 个）与 `pricing-risk-service/.../TEST-*.xml`（1 个）均为本轮 20:12 刷新，可直接供 `reviewdeck_local.py` 实证核验 |
| `git status --short` / `git diff --stat` | 仅本变更范围内文件（13 改 + 4 新增），无 `pom.xml` 依赖变更，`design.md` / `ai/spec.md` / `ai/base.txt` 未改 |

---

## 1. 实现决策日志（Implicit Decisions）

| 编号 | 位置（文件:行号） | 决定 | 理由 | 备选方案 |
| :--- | :--- | :--- | :--- | :--- |
| `ID-5` | `OrderService.java:179-184` | `previewOrder` 可售量按 `stock==null → 0` 归一后再算 `stock - safetyStock(null→0)` | 保留原实现对 `stock` 为空的防御（脏数据同样返回 `INSUFFICIENT_STOCK`），同时与扣减 SQL 口径一致 | 直接 `(long) stock - safety`——`stock` 为 NULL 时 NPE，破坏既有防御 |
| `ID-6` | `OrderService.java:254-259` | `payOrder` 失败分支用**第二次** `LocalDateTime.now()` 与快照 `expiresAt` 比较（不复用条件更新入参的 `now`） | 严格按 `spec.md §1.2.4` 第 3 条"取当前时刻"；两者相差毫秒级，不影响语义，避免主观改写契约 | 复用同一个 `now`——差几十毫秒仍正确，但与契约文字不符 |
| `ID-7` | `OrderService.java:58` | `ExpiredOrderCloser` 作为**最后一个**构造器字段注入 | `spec.md §1.2.3` 允许"紧跟 gateway 之后或末尾"，末尾可让既有 7 参构造器仅追加 1 参，测试改动面最小 | 插到 `pricingRiskRpcGateway` 后——会平移后续 3 个参数位，diff 更大 |
| `ID-8` | `OrderService.java:284-288` | 批量关单 `catch (Exception ex)` 吞掉单笔失败并 `log.error`，不区分业务/运行时异常 | 契约要求"任何单笔异常必须捕获并继续"；CAS 未成功即未回补库存，唯一后果是留待下一轮扫描重试，无需补偿 | 仅 catch `RuntimeException`——会漏掉受检异常路径导致整批中断 |
| `ID-9` | `OrderServiceTest.java:923-927` | 把 AC-13 的"无 `@Transactional`"静态核对写成反射断言单测 | 让契约约束可回归，而非依赖人工评审时肉眼确认 | 仅留 CR 阶段人工核对——回归时易被无意加注解破坏 |

---

## 2. 已知未验证项与偏差（1~3 条）

- **逐笔事务的真实提交/回滚未在 Spring 容器实测**：`ExpiredOrderCloser#closeOne` 的 `@Transactional(rollbackFor = Exception.class)` 由单测以 Mockito 验证语义（CAS 未命中不回补、命中回补），真实代理生效与"CAS 命中后才提交"留待 `/verify` 端到端取证。
- **顺序验证仅到调用序层面**：AC-13 的 `InOrder` 证明 `closeOne → releaseCouponSafely → publish` 的代码调用顺序，不等于跨 Bean 的事务提交时序已实测；`closeExpiredOrders` 无事务 + `closeOne` 独立事务的组合依赖 Spring 代理，属静态+单测保障。
- **AC-3 / AC-4 落在 `OrderServiceTest`**：`tasks.md` 把 `AC-3/AC-4` 列在 T3，但预览可售量逻辑在 `OrderService.previewOrder`，Phase 1 的 `ProductServiceTest` 无法覆盖，故本轮在 `OrderServiceTest` 补两条用例（与 AC 编号一致，非范围外改动）。
- **DDL/索引未在真实 MySQL 实跑**（承接 Phase 1）：`safety_stock`、`expires_at`、`idx_order_status_expires` 仅静态五方一致性核对，实际 `ALTER TABLE` 留待 `/verify`。

---

## 3. Phase 交接备忘（Phase 2 首读）

- **状态**：`Phase 1`（T1~T4）与 `Phase 2`（T5~T8）均已完成，`ai/tasks.md` 全部任务与最终门禁项已 `[x]`。
- **本 Phase 落地契约**：`ExpiredOrderCloser#closeOne(Order, LocalDateTime)`（CAS 关单 + 提交后回补）；`OrderService#closeExpiredOrders(int)`（limit 1..200、逐笔 try/catch、提交后 `releaseCouponSafely` → `ORDER_EXPIRED`，无 `@Transactional`）；`OrderService` 构造器末位新增 `ExpiredOrderCloser` 依赖；`POST /api/v1/orders/close-expired?limit=50`（受既有 `/api/v1/orders/**` 鉴权拦截，返回 `Result<Integer>`）。
- **环境/构建备忘**：`-pl order-service -am` 必须带 `"-Dsurefire.failIfNoSpecifiedTests=false"`（`order-common` 无测试类）；PowerShell 下 `-D` 整体加双引号。
- **Phase 1 遗留编译断点已闭**：`OrderService#recentValidAmount` 已改三参 `(userId, now-24h, now)`（同一 `now` 快照），`OrderServiceTest` 四处两参 mock 同步补齐。

---

## 4. 修复前后对照表（仅 `MODE: FIX` 轮次追加；首次实现可省略本节）

本轮为首次实现与最终 Phase，无 `MODE: FIX` 修复记录。
