# CR 导读卡：优惠券限次/有效期/防重退券 + 近24小时消费风控 + 下单试算预览

> **变更目录**：`docs/specs/changes/20261206-coupon-risk-preview` ｜ **基线**：`d5d977f → d5d977f` ｜ **轮次**：第 `2` 轮 ｜ **评审结论**：`PASS_WITH_COMMENTS`

---

## 1. 一页结论（TL;DR）

- **改动概要**：新增 t_coupon_usage 核销流水表作为退券幂等唯一事实源，t_coupon 增 per_user_limit/expires_at 并在 FOR UPDATE 锁券行下校验有效期与单用户限次；order-service 新增近 24h 有效订单聚合下传单日风控，orderNo 前移绑定流水与全部补偿路径，并新增只读 POST /api/v1/orders/preview（dryRun=true）。第 1 轮唯一 P1（F-1 券核销后下游异常缺补偿）已修复并新增 3 条回归单测，当前无 P0/P1 残留。
- **门禁实证**：编译 `✅` ｜ 单测 🔒 Surefire 实测 `40/40` 通过（失败 0 / 错误 0，耗时 4.7s） ｜ Diff `18 文件 (+926 / -49)`
- **评审统计**：未决 `P0:0 / P1:0 / P2:4`（前序回环已修复 `1` 项）
- **去 AI 味审计**：通过（无多余抽象层、无新增 Maven 依赖、贴合原仓风格；仅预览与下单有少量商品校验重复见 P2 F-4）

---

## 2. 需要你决定的事（Action Required）

### 2.1 未决 AI 审查发现
- **[P2] F-2 — 真实核销强制 orderNo，灰度窗口存在跨版本不兼容风险**（`pricing-risk-service/src/main/java/com/company/pricing/service/PricingRiskService.java:L127`，规则：`B-3 / 跨版本发布兼容性`）
  - 依据：新 pricing 对无 orderNo 的真实核销抛 PARAM_INVALID；旧 order-service 不传 orderNo，若分批先发 pricing 会导致带券下单 400；反向先发 order-service 时旧 pricing 会忽略 dryRun 导致预览误核销。
  - 建议：上线采用两服务同批发布；若必须分批，上线前临时屏蔽预览入口或补充 orderNo 兼容开关。
- **[P2] F-3 — releaseCoupon 未防御 null 券码/订单号**（`pricing-risk-service/src/main/java/com/company/pricing/service/PricingRiskService.java:L150`，规则：`PITFALL-JAVA-01`）
  - 依据：request.getCouponCode().trim() 与 getOrderNo().trim() 对 null 会 NPE；虽然上游网关目前有短路判空，但作为独立内部 RPC 入口较脆弱。
  - 建议：入口加 StringUtils.hasText 校验，缺失则 log.warn 后直接返回。
- **[P2] F-4 — 预览与下单重复四段商品/数量/上架校验**（`order-service/src/main/java/com/company/orderhub/service/OrderService.java:L162`，规则：`SLOP-06 / ID-4`）
  - 依据：previewOrder 与 createOrder 各自维护一份数量上限/查商品/上架校验，后续改规则存在口径漂移风险。
  - 建议：抽 private Product loadOnSaleProduct(String sku, int quantity) 供两处复用（不新建校验器类）。
- **[P2] F-5 — 种子数据 ON DUPLICATE KEY UPDATE 使用已弃用 VALUES() 函数**（`sql/init.sql:L110`，规则：`MySQL 8.0.20+ 语法弃用告警`）
  - 依据：MySQL 8.0.20+ 起 VALUES(col) 会产生 deprecated warning（不影响当前执行）。
  - 建议：后续统一改用行别名语法 INSERT ... VALUES (...) AS new ON DUPLICATE KEY UPDATE col = new.col。

### 2.2 Coder 实现期隐式决策（Spec 未写死、由 AI 自行拍板）
| 编号 | 位置 | AI 决定 | 理由 | 备选方案 |
| :--- | :--- | :--- | :--- | :--- |
| `ID-1` | `OrderService.java:L119` | calculatePrice 抛 BizException 时仅对 RPC_CALL_FAILED 触发退券补偿，确定性业务拒绝不补偿 | COUPON_INVALID / COUPON_EXHAUSTED 在下游事务内已回滚，再发退券无意义且增 RPC 负担；只有读超时/响应丢失才可能下游已提交。 | 所有异常一律无条件调用幂等 releaseCouponSafely（更保守，但每次券不可用都会多发一次无效 RPC） |
| `ID-2` | `OrderService.java:L209` | previewOrder 中用 !Boolean.FALSE.equals(pricing.getCouponValid()) 将 null 视作券有效 | 兼容旧版 pricing-risk-service 未返回 couponValid 字段时的响应，避免无券订单在灰度窗口误判为券无效。 | 严格要求 Boolean.TRUE.equals(...)（需确保 pricing-risk-service 严格先完成全量升级） |
| `ID-3` | `PricingRiskService.java:L101` | 有效期临界点采用 !expiresAt.isAfter(now)（即 now >= expiresAt 即判定过期） | 与常见左闭右开有效期区间对齐，消除恰好等于过期时刻的歧义。 | 使用 expiresAt.isBefore(now)（恰好等于过期秒数仍放行） |
| `ID-4` | `OrderService.java:L162` | previewOrder 内联复写商品/数量/上架校验，未抽公共私有方法 | 保持对 createOrder 既有校验代码零改动（最小 Diff），且目前仅两处重复未触达 Rule of Three。 | 抽取 private Product loadOnSaleProduct(String sku, int quantity) 消除重复并防口径漂移（见 P2 F-4） |

### 2.3 存量行为变化确认（Before → After）
| 编号 | 场景 | 改造前 | 改造后 | 影响对象 |
| :--- | :--- | :--- | :--- | :--- |
| `B-1` | 老券单用户使用次数 | 无限制，同一用户可无限次核销同一张券 | per_user_limit 默认 1，第 2 次返回 409 COUPON_EXHAUSTED | 存量用户 / 旧种子券 |
| `B-2` | 历史无流水订单取消退券 | 无条件 remaining_count + 1（重复退券会多加） | 仅按 t_coupon_usage 流水回补，上线前无流水的历史订单取消不再回补 | 上线前存量未完成订单 |
| `B-3` | 跨服务灰度发布窗口 | 算价不校验 orderNo，也不识别 dryRun | 真实核销缺 orderNo 抛 400；旧 pricing 忽略 dryRun 可能导致预览误核销（建议两服务同批发布） | 灰度期间跨版本调用方 |
| `B-4` | 单日风控累计口径 | 仅校验黑名单与单笔上限（50 万分） | 新增近 24h 有效订单实付 + 本次原价 <= 100 万分（券抵扣不释放额度） | 当日高频大额下单用户 |

### 2.4 重点人工复核清单（Focus Points）
1. **`OrderService.java:L119` 补偿触发边界（关联隐式决策 ID-1）**：确认业务口径：仅 RPC_CALL_FAILED + RuntimeException 回补，确定性券拒绝不回补，是否符合你的风险偏好。
2. **`PricingRiskService.java:L152` 真实 MySQL 并发退券与 FOR UPDATE 行锁行为**：单测仅 mock Mapper；并发核销限次与取消/补偿同时退券只回补一次，需上线前跑 /verify 真库取证。
3. **`PricingRiskService.java:L127` 跨版本发布顺序（关联 B-3 / F-2）**：先发 pricing 会导致旧 order-service 带券下单 400，先发 order-service 会导致旧 pricing 忽略 dryRun；建议同批发布。

---

## 3. 存量影响面与真实调用点（Blast Radius）

| 被改动存量组件 | 脚本 `git grep` 真实调用点 | 兼容性评估 | 回归验证 |
| :--- | :--- | :--- | :--- |
| **PricingCalculateRequest（新增可空 dryRun / orderNo）** (`medium`) | 🔒 生产 `7` 处 / 测试 `10` 处（OrderService#createOrder、OrderService#previewOrder、PricingRiskRpcGateway#calculatePrice、InternalPricingRiskController） | ⚠️ 跨版本窗口：新 pricing 对无 orderNo 真实核销抛 400（见 B-3 / F-2） | OrderServiceTest 覆盖下单/预览请求字段；建议同批发布 |
| **PricingCalculateResponse（新增可空 couponValid / couponMessage）** (`low`) | 🔒 生产 `13` 处 / 测试 `14` 处（OrderService#previewOrder 读取新字段；createOrder 不读） | ✅ 向后兼容（null 视为券有效，见 OrderService.java:209 / ID-2） | previewOrder 正常与券不可用两例单测通过 |
| **RiskCheckRequest（新增 @Min(0) recent24hAmountCents）** (`low`) | 🔒 生产 `7` 处 / 测试 `3` 处（OrderService#createOrder、OrderService#previewOrder、PricingRiskService#checkRisk） | ✅ 向后兼容（null 按 0，PricingRiskService.java:60） | checkRisk_whenRecent24hAmountNull_treatsAsZero + AC-1 单测全绿 |
| **PricingRiskService#releaseCoupon 语义变更（按流水幂等回补）** (`medium`) | 🔒 生产 `6` 处 / 测试 `9` 处（OrderService#cancelOrder 及 createOrder 四处补偿） | ⚠️ 行为变更：改造前无流水的历史订单取消不再回补（见 B-2） | PricingRiskServiceTest 2 例 + OrderServiceTest cancel/refund 既有用例全绿 |
| **t_coupon 新增 per_user_limit / expires_at + 新建 t_coupon_usage** (`high`) | 🔒 生产 `8` 处 / 测试 `0` 处（pricing-risk-service 全部券读写；存量库必须先执行 migration_20261206_coupon_risk_preview.sql） | ⚠️ 未执行迁移脚本的存量库将因缺列报 500 | AC-17 仅静态核对，待 /verify 真实 MySQL 验收 |

---

## 4. 失败模式防御表（出问题会怎样？）

| 故障 / 异常场景 | 预期系统行为 | 保障机制与证据 | 实证级别 |
| :--- | :--- | :--- | :--- |
| **算价 RPC 已核销但响应丢失/读超时（下游已提交 CONSUMED + remaining_count-1）** | 按同一真实 orderNo 退券一次后原样抛出 RPC_CALL_FAILED；订单不落库、库存不扣；用户券额度不被永久占用 | OrderService.java:116-122 条件回补 + OrderServiceTest#createOrder_whenPricingRpcFails_compensatesCouponWithRealOrderNoAndRethrows | 🔒 Surefire 实测通过 (1 例) |
| **扣库存 SQL 抛运行时异常（连接重置/死锁回滚）** | 本地事务整体回滚，下游已核销的券按同一 orderNo 退券一次，原异常保留堆栈抛出 | OrderService.java:123-127 + OrderServiceTest#createOrder_whenDeductStockThrows_compensatesCouponWithRealOrderNoAndRethrows | 🔒 Surefire 实测通过 (1 例) |
| **券确定性拒绝（COUPON_INVALID / COUPON_EXHAUSTED / PARAM_INVALID）** | 下游事务已回滚，本地不得再退券；异常码与文案原样透出 400/409 | OrderService.java:119 仅 RPC_CALL_FAILED 进入回补 + OrderServiceTest#createOrder_whenCouponInvalid_rejectsWithoutCompensationRpc | 🔒 Surefire 实测通过 (1 例) |
| **并发售罄（库存条件更新影响行数 0）** | 单路径回补一次已核销券并返回 409 INSUFFICIENT_STOCK，不落订单、不发 MQ | OrderService.java:130-133 + OrderServiceTest#createOrder_whenInsufficientStock_compensatesCouponWithRealOrderNoAndThrows | 🔒 Surefire 实测通过 (1 例) |
| **同一 orderNo 重复退券 / 补偿重放** | releaseByOrderNo 影响行数 0 → 仅记 info 日志，不再 remaining_count+1（天然幂等） | CouponUsageMapper.java:14 + PricingRiskService.java:152-156 + PricingRiskServiceTest#releaseCoupon_whenUsageAlreadyReleasedOrCodeMismatch_neverRestoresRemainingCount | 🔒 Surefire 实测通过 (1 例) |
| **同一用户并发用同券（per_user_limit=1）** | SELECT ... FOR UPDATE 串行化同券核销，第二个请求计数命中上限后 409，不扣减、不写流水 | CouponMapper.java:11 锁券行 + PricingRiskServiceTest#calculateAndConsumeCoupon_whenPerUserLimitReached_throwsCouponExhaustedWithoutConsumingOrWritingUsage（真实锁并发待 /verify） | 🔒 单测实跑 1 例通过 · 真实环境待 /verify |
| **预览接口被高频调用（零写要求）** | 不扣库存、不写券/流水、不落订单、不发 MQ，风控拒绝与券不可用仍返回 200 结论 | OrderService.java:162-212 + OrderServiceTest#previewOrder_whenEverythingPasses_returnsAmountsAndConclusionsWithoutSideEffects 等 7 例 | 🔒 Surefire 实测通过 (3 例) |
| **单日风控边界（等于上限 / null 累计 / 超限）** | 等于上限通过（PASS），null 按 0 处理，超限返回 DAILY_AMOUNT_LIMIT_EXCEEDED | PricingRiskService.java:60-70 + PricingRiskServiceTest#checkRisk_whenDailyTotalExceedsLimit_rejectsWithDailyDecision 等 3 例 | 🔒 Surefire 实测通过 (3 例) |

---

## 5. 设计决策落地核对（`D-1..D-n`）

| 决策 | 选择摘要 | 代码落点 | 实证级别 |
| :--- | :--- | :--- | :--- |
| **`D-1` 以 t_coupon_usage 流水作为退券幂等唯一事实源** | 新增核销流水表（uk_usage_order_no），退券按 CONSUMED→RELEASED 影响行数=1 才回补 remaining_count | `CouponUsageMapper.java:L14`、`PricingRiskService.java:L152` | 🔒 Surefire 实测通过 (2 例) |
| **`D-2` FOR UPDATE 锁券行 + 流水计数防并发超限** | 真实核销事务内先锁 t_coupon 行，再查 CONSUMED 流水数并与 per_user_limit 比较 | `CouponMapper.java:L11`、`PricingRiskService.java:L97` | 🔒 Surefire 实测通过 (2 例) |
| **`D-3` orderNo 前移生成以统一全路径补偿闭环** | 算价 RPC 前生成真实 orderNo，流水与四处补偿共用同一订单号，删除硬编码 COMPENSATE-NO-STOCK | `OrderService.java:L89`、`OrderService.java:L119` | 🔒 Surefire 实测通过 (4 例) |
| **`D-4` 近 24h 消费聚合留在 order-service，单向传给风控服务** | OrderMapper.xml 用 COALESCE(SUM) 聚合近 24h PENDING_PAYMENT/PAID，随 RiskCheckRequest 下传 | `OrderMapper.xml:L17`、`PricingRiskService.java:L60` | 🔒 Surefire 实测通过 (3 例) |
| **`D-5` 试算预览采用无事务只读编排 + dryRun=true** | 复用下单校验与 RPC，dryRun=true 不扣减不写流水；风控拒/券不可用返回 HTTP 200 结论 | `OrderController.java:L44`、`OrderService.java:L162`、`PricingRiskService.java:L119` | 🔒 Surefire 实测通过 (4 例) |

---

## 6. 按业务功能垂直切片的导读地图

### 分组 1：存量影响面与共享契约扩展（风险：`medium`）
- **执行链路**：`RPC DTO (+5可空字段)` → `近24h聚合SQL & 单日配置` → `DDL & 存量迁移脚本`
  - **步骤 1：跨服务 RPC 契约扩展（5 个可空字段）**（D-3, D-4, D-5, B-3） — 为保持两个微服务的单向依赖边界，所有新增能力都通过既有 RPC DTO 扩展可空包装字段传递：近 24h 消费额随 RiskCheckRequest 下传，dryRun 与 orderNo 随 PricingCalculateRequest 下传，券校验结论随 PricingCalculateResponse 返回。
  - **步骤 2：近 24h 有效订单聚合 SQL 与单日风控配置**（D-4, B-4, AC-1） — 聚合 SQL 只统计 PENDING_PAYMENT 与 PAID 两种有效状态，用 COALESCE 防空结果 NPE，WHERE 条件对齐既有索引 idx_order_user_status(user_id, status, created_at) 避免全表扫描；单日上限默认 100 万分放在 pricing-risk-service 配置中便于按环境覆写。
  - **步骤 3：表结构升级（init.sql 新库 + migration 存量库）**（D-1, D-2, B-1, AC-17） — init.sql 的 CREATE TABLE IF NOT EXISTS 不会给存量库补列，因此同时提供一次性迁移脚本 migration_20261206_coupon_risk_preview.sql。t_coupon_usage 对 order_no 建唯一键作为退券幂等根基，并新增已过期但 ACTIVE 的种子券 EXPIRED20 方便验收。

### 分组 2：优惠券限次/有效期/流水核销、单日风控与幂等退券（风险：`high`）
- **执行链路**：`checkRisk 单日上限` → `Coupon/Usage 实体与SQL` → `calculate 锁券+限次+dryRun` → `releaseCoupon 幂等退券` → `16条行为单测`
  - **步骤 1：单日累计消费风控（保留黑名单与单笔上限优先级）**（D-4, B-4, AC-2, AC-3） — 在黑名单与单笔上限校验之后追加单日累计判断：recent24hAmountCents 为 null 时按 0 兼容旧调用方，使用 Math.addExact 防长整型溢出，按原价叠加超过 maxDailyOrderCents 返回 DAILY_AMOUNT_LIMIT_EXCEEDED。
  - **步骤 2：实体字段与锁券行 / 流水计数 / 条件退券 SQL**（D-1, D-2, B-1） — 为根治并发超限与重复退券，新增 CouponUsage 流水实体与三条核心注解 SQL：selectByCodeForUpdate 串行化同一张券的核销，countConsumed 统计该用户有效核销次数，releaseByOrderNo 仅在 status='CONSUMED' 时置 RELEASED。
  - **步骤 3：核心核销事务：FOR UPDATE 锁券 + 有效期/限次 + dryRun 复用**（D-2, D-5, B-1, B-3, ID-3, AC-4, AC-5, AC-6, AC-7, AC-8, AC-9, AC-16） — dryRun 走普通查询且零写库，真实核销先 FOR UPDATE 锁券行再校验有效期（!isAfter(now) 见 ID-3）与单用户次数；校验失败由私有 rejectCoupon 统一收敛（dryRun 返回结论、真实核销抛异常），彻底避免预览与下单两套逻辑漂移。
  - **步骤 4：按流水影响行数幂等退券（彻底根治 remaining_count 多加）**（D-1, B-2, AC-10, AC-11） — 只有当 releaseByOrderNo 条件更新影响行数 > 0 时，才执行 couponMapper.releaseCoupon(+1)；重复退券、无流水或券码不匹配时影响行数为 0 直接短路返回。点开下方上下文可看到既有 cancelOrder 如何调用本接口。
  - **步骤 5：PricingRiskServiceTest 16 条行为单测（默认折叠为规格清单）**（AC-2, AC-3, AC-4, AC-5, AC-6, AC-7, AC-8, AC-9, AC-10, AC-11, AC-16） — 覆盖单日风控 5 例、真实核销 4 例、dryRun 4 例、无券回归 1 例、幂等退券 2 例，所有拦截与 dryRun 分支均带 verify(never()) 无副作用断言。

### 分组 3：下单链路：近 24h 风控聚合 + orderNo 前移与补偿闭环（风险：`high`）
- **执行链路**：`近24h聚合 & orderNo前移` → `算价+扣库 异常补偿闭环` → `8条创建/补偿回归单测`
  - **步骤 1：近 24h 消费聚合下传与 orderNo 前移生成**（D-3, D-4, AC-1） — 把 generateOrderNo() 移到风控/算价 RPC 之前，保证下游写入的 t_coupon_usage.order_no 与后续任意失败分支的补偿退券、最终落库的 t_order.order_no 完全一致；同时通过 recentValidAmount 查近 24h 有效订单实付额传给风控。
  - **步骤 2：算价与扣库存合并 try 段：四处失败路径全覆盖补偿（含 R1 P1 修复）**（D-3, ID-1, AC-1） — 第 1 轮发现算价读超时或扣库存抛运行时异常时，下游已扣券且写 CONSUMED 流水，但本地回滚无订单可取消导致用户额度被永久锁死。本轮将两步合并进 try 块：仅 RPC_CALL_FAILED 与 RuntimeException 按真实 orderNo 回补，确定性业务拒绝（券过期/超限）不误补（见 ID-1）。
  - **步骤 3：创建与补偿回归单测（8 条，含 R1 新增 3 条补偿回归用例）**（AC-1） — 用 ArgumentCaptor 锁定算价、落库与四处补偿全部传入同一个真实 orderNo，并验证 COUPON_INVALID 确定性拒绝时绝不触发 releaseCouponSafely。

### 分组 4：下单试算预览（POST /api/v1/orders/preview）（风险：`medium`）
- **执行链路**：`POST /preview 路由 & DTO` → `OrderService#previewOrder 只读编排` → `7条预览零副作用单测`
  - **步骤 1：新增预览路由与响应 DTO（复用登录态与 CreateOrderRequest）**（D-5, AC-12） — 挂载在既有 /api/v1/orders 路径下自动受 AuthInterceptor 鉴权保护，复用 CreateOrderRequest 的 @Valid 校验；返回精简 OrderPreviewResponse，承载预估金额、风控与券结论。
  - **步骤 2：无事务只读编排：风控拒/券不可用回 200，商品/库存异常抛 BizException**（D-5, ID-2, ID-4, AC-12, AC-13, AC-14, AC-15） — 不加 @Transactional 且绝不调用 deductStock/insert/releaseCoupon/publishAfterCommit；先做商品/数量/库存快照拦截（不触发多余 RPC），再依次调只读风控与 dryRun=true 算价，并对旧版 null couponValid 兜底为 true（见 ID-2）。
  - **步骤 3：预览 7 条零副作用单元测试（默认折叠为规格清单）**（AC-12, AC-13, AC-14, AC-15） — 分别验证正常试算、风控拒绝 200、券不可用 200 及 4 类前置拦截（数量超限/商品不存在/下架/库存不足），全量用例以 verify(never()) 锁定零写库、零发 MQ、前置拦截零 RPC。

---

## 7. Spec 验收标准达成矩阵

| AC | 关联决策 | 验收标准摘要 | 实现落点 | 实证级别 |
| :--- | :--- | :--- | :--- | :--- |
| `AC-1` | `D-3, D-4` | 下单：近 24h 聚合下传 + orderNo 前移且落库号与算价号一致 | `OrderService#createOrder` | 🔒 Surefire 实测通过 (1 例) |
| `AC-2` | `D-4, B-4` | 单日风控上限：超限拒绝 / 等于上限通过 / null 按 0 | `PricingRiskService#checkRisk` | 🔒 Surefire 实测通过 (3 例) |
| `AC-3` | `D-4` | 黑名单与单笔上限优先于单日判断 | `PricingRiskService#checkRisk` | 🔒 Surefire 实测通过 (2 例) |
| `AC-4` | `D-2` | 真实核销：过期券抛 COUPON_INVALID 且零写 | `PricingRiskService#calculateAndConsumeCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-5` | `D-2, B-1` | 真实核销：单用户限次抛 COUPON_EXHAUSTED 且零写 | `PricingRiskService#calculateAndConsumeCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-6` | `D-1, D-2` | 真实核销：扣减 + 写 CONSUMED 流水（含 orderNo/consumedAt） | `PricingRiskService#calculateAndConsumeCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-7` | `D-1, B-3` | 真实核销缺 orderNo 抛 PARAM_INVALID 且零写 | `PricingRiskService#calculateAndConsumeCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-8` | `D-5` | dryRun 有效券只读试算、零写 | `PricingRiskService#calculateAndConsumeCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-9` | `D-5` | dryRun 券不可用返回结论（过期/限次/余量 0）且零副作用 | `PricingRiskService#rejectCoupon` | 🔒 Surefire 实测通过 (3 例) |
| `AC-10` | `D-1` | 退券首次成功回补一次 | `PricingRiskService#releaseCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-11` | `D-1, B-2` | 重复退券/券码不匹配不回补 | `PricingRiskService#releaseCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-12` | `D-5` | 预览正常路径：金额与结论正确且四类写操作零发生 | `OrderService#previewOrder` | 🔒 Surefire 实测通过 (1 例) |
| `AC-13` | `D-5` | 预览风控拒绝返回 200 结论 | `OrderService#previewOrder` | 🔒 Surefire 实测通过 (1 例) |
| `AC-14` | `D-5` | 预览券不可用返回 200 结论（discount=0 / applied=null） | `OrderService#previewOrder` | 🔒 Surefire 实测通过 (1 例) |
| `AC-15` | `D-5` | 预览数量/商品不存在/下架/库存不足边界，且均无 RPC 无写副作用 | `OrderService#previewOrder` | 🔒 Surefire 实测通过 (4 例) |
| `AC-16` | `D-2` | 无券算价回归（不查券、不写流水） | `PricingRiskService#calculateAndConsumeCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-17` | `D-1, D-2` | DDL 与种子可执行（t_coupon 新列 / t_coupon_usage / EXPIRED20） | `sql/init.sql + migration SQL` | 🤖 AI 静态声明 · 待 /verify 实测 |

---

## 8. 团队规范合规核对表

> **已加载规范源**：`CONSTITUTION.md` · `RULE.md` · `AGENTS.md`

| 规则 | 来源 | 级别 | 状态 | 证据 |
| :--- | :--- | :--- | :--- | :--- |
| **`RULE-JSON-01`** 严禁 Fastjson，统一注入 Jackson ObjectMapper | `RULE.md` | `P0` | ✅ 合规 | 复用既有注入 ObjectMapper，pom.xml 无变更 |
| **`RULE-SEC-01`** 用户态订单读写必须取 UserContext 并校验归属 | `RULE.md` | `P0` | ✅ 合规 | preview 取 UserContext.getUserId()；聚合 SQL 按 user_id 过滤 |
| **`RULE-TX-01`** 写事务必须 rollbackFor=Exception.class 且 MQ 仅 afterCommit 发布 | `RULE.md` | `P1` | ✅ 合规 | createOrder / calculateAndConsumeCoupon / releaseCoupon 均声明 rollbackFor=Exception.class；MQ 仍走 publishAfterCommit |
| **`R-01`** 统一 Result<T> + BizException，禁止吞异常返回 null | `CONSTITUTION.md §2` | `P1` | ✅ 合规 | rejectCoupon 统一抛 BizException 或返回结论 |
| **`R-02`** 金额 Long 分 + Math.multiplyExact / Math.addExact / SUM 用 COALESCE | `CONSTITUTION.md §2` | `P1` | ✅ 合规 | addExact(:61)、multiplyExact(:80)、OrderMapper.xml COALESCE |
| **`R-03`** 用户态接口经 AuthInterceptor + UserContext 鉴权 | `CONSTITUTION.md §2` | `P0` | ✅ 合规 | POST /api/v1/orders/preview 落在 /api/v1/orders/** 拦截范围，带 @Valid |
| **`R-04`** XML/注解 SQL 全部 #{} 参数绑定，禁止 ${} | `CONSTITUTION.md §2` | `P0` | ✅ 合规 | #{userId} / #{since}；CouponMapper 与 CouponUsageMapper 均为 #{} |
| **`R-05`** 禁止私自新增 Maven 依赖、禁止范围外改动 | `CONSTITUTION.md §2` | `P1` | ✅ 合规 | 仅 14 改 + 4 新增，pom.xml 无变更 |
| **`R-06`** 条件更新防超卖 + 失败显式补偿 | `CONSTITUTION.md §2` | `P1` | ✅ 合规 | deductStock==0、算价超时、扣库异常与落库异常四处均按真实 orderNo 补偿 |
| **`R-07`** 单测 JUnit5 + Mockito + AssertJ，含无副作用断言 | `CONSTITUTION.md §4` | `P2` | ✅ 合规 | 40 条单测命名规范，异常与只读分支均含 verify(never()) |
| **`R-08`** 事务内避免长耗时外部调用（既有模式说明） | `CONSTITUTION.md §2` | `P2` | ✅ 合规（沿用既有模式） | design.md §5 已明确沿用既有模式并补全补偿闭环 |

---

## 9. 自动回环修复记录 & 后续建议

- **回环历史**：第 1 轮 P1=1（F-1 算价超时/扣库异常缺退券补偿）打回 → 第 2 轮已修复并补 3 条回归单测，P0=0 / P1=0 / P2=4，结论 PASS_WITH_COMMENTS。
- **已修复 [P1] `F-1`（第 1 轮）**：券核销后算价 RPC 超时或扣库存异常缺退券补偿 — 已在第 2 轮核销：OrderService.java:106-127 已完成条件回补，OrderServiceTest 新增 3 条回归用例实测通过。
- **交互式审阅台**：请优先在浏览器打开 `docs/specs/changes/20261206-coupon-risk-preview/cr-review.html` 查看完整方法视图、交互全景图与逐步实现导读。
- **端到端验证**：CR 定稿后可执行 `/verify <目标功能>` 做真实 MySQL/Nacos/RocketMQ 实测；PR 合并后将变更目录归档至 `docs/specs/archive/`。
