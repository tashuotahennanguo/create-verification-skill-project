# CR 导读卡：优惠券限次/有效期/防重退券 + 近24小时消费风控 + 下单试算预览

> **结论**：`PASS_WITH_COMMENTS`（第 `2` 轮 · 未决 `P0:0 / P1:0 / P2:4`）｜ **审查难度**：🟡 中（约 5 分钟） ｜ **变更规模**：`16` 生产 + `2` 测试文件（`+926 / -49`）
> **实证门禁**：编译 `✅` ｜ 🔒 Surefire `40/40` 通过（4.7s） ｜ AC `16/17` 实测 ｜ 团队规范 `11/11` 合规 ｜ 基线 `d5d977f`
> **高危预警**：⚠️ 触及 3 处中高风险存量组件 · 含 DB 表结构/迁移脚本 · 2 项待 `/verify` 或未单测实证

---

## 1. 改动全景与设计取舍

新增 t_coupon_usage 流水实现幂等退券与 FOR UPDATE 单用户限次，接入近 24h 单日风控与只读下单试算；第 1 轮 P1（补偿缺失）已修复，当前无阻断项。

```mermaid
flowchart LR
    n_ctrl["[修改] OrderController · createOrder / +preview"]
    n_create["[修改] OrderService#createOrder · 聚合 + orderNo前移 + 补偿"]
    n_preview["[新增] OrderService#previewOrder · 无事务只读编排"]
    n_omap["[新增] OrderMapper.xml · +近24h聚合 SQL"]
    n_risk["[修改] PricingRisk#checkRisk · +单日累计风控上限"]
    n_calc["[修改] PricingRisk#calculate · FOR UPDATE/限次/dryRun"]
    n_rel["[修改] PricingRisk#releaseCoupon · 按流水影响行数幂等退券"]
    n_db["[新增] t_coupon / t_coupon_usage · +2列 +核销流水表"]
    n_ctrl -->|"POST /orders"| n_create
    n_ctrl -->|"POST /preview"| n_preview
    n_create -->|"近24h聚合"| n_omap
    n_preview -->|"近24h聚合"| n_omap
    n_create -->|"RPC risk"| n_risk
    n_create -->|"orderNo"| n_calc
    n_create -->|"失败补偿"| n_rel
    n_preview -->|"只读"| n_risk
    n_preview -->|"dryRun=true"| n_calc
    n_calc -->|"FOR UPDATE + INSERT"| n_db
    n_rel -->|"条件更新=1才回补"| n_db
    classDef newNode fill:#dafbe1,stroke:#1a7f37,color:#1f2328
    classDef modNode fill:#fff8c5,stroke:#9a6700,color:#1f2328
    classDef reuseNode fill:#f1f5f9,stroke:#6e7781,stroke-dasharray:4 3,color:#59636e
    class n_preview,n_omap,n_db newNode
    class n_ctrl,n_create,n_risk,n_calc,n_rel modNode
```

**关键设计落地（来自 `design.md`）：**
- **`D-1` 以 t_coupon_usage 流水作为退券幂等唯一事实源**：新增核销流水表（uk_usage_order_no），退券按 CONSUMED→RELEASED 影响行数=1 才回补 remaining_count 🔒 已实测
- **`D-2` FOR UPDATE 锁券行 + 流水计数防并发超限**：真实核销事务内先锁 t_coupon 行，再查 CONSUMED 流水数并与 per_user_limit 比较 🔒 已实测
- **`D-3` orderNo 前移生成以统一全路径补偿闭环**：算价 RPC 前生成真实 orderNo，流水与四处补偿共用同一订单号，删除硬编码 COMPENSATE-NO-STOCK 🔒 已实测
- **`D-4` 近 24h 消费聚合留在 order-service，单向传给风控服务**：OrderMapper.xml 用 COALESCE(SUM) 聚合近 24h PENDING_PAYMENT/PAID，随 RiskCheckRequest 下传 🔒 已实测
- **`D-5` 试算预览采用无事务只读编排 + dryRun=true**：复用下单校验与 RPC，dryRun=true 不扣减不写流水；风控拒/券不可用返回 HTTP 200 结论 🔒 已实测

---

## 2. 需要你拍板的事（Action Required）

### 2.1 未决 AI 建议（4）
- **[P2] `F-2`** `PricingRiskService.java:L127` **真实核销强制 orderNo，灰度窗口存在跨版本不兼容风险**：新 pricing 对无 orderNo 的真实核销抛 PARAM_INVALID；旧 order-service 不传 orderNo，若分批先发 pricing 会导致带券下单 400；反向先发 order-service 时旧 pricing 会忽略 dryRun 导致预览误核销。 → **建议**：上线采用两服务同批发布；若必须分批，上线前临时屏蔽预览入口或补充 orderNo 兼容开关。
- **[P2] `F-3`** `PricingRiskService.java:L150` **releaseCoupon 未防御 null 券码/订单号**：request.getCouponCode().trim() 与 getOrderNo().trim() 对 null 会 NPE；虽然上游网关目前有短路判空，但作为独立内部 RPC 入口较脆弱。 → **建议**：入口加 StringUtils.hasText 校验，缺失则 log.warn 后直接返回。
- **[P2] `F-4`** `OrderService.java:L162` **预览与下单重复四段商品/数量/上架校验**：previewOrder 与 createOrder 各自维护一份数量上限/查商品/上架校验，后续改规则存在口径漂移风险。 → **建议**：抽 private Product loadOnSaleProduct(String sku, int quantity) 供两处复用（不新建校验器类）。
- **[P2] `F-5`** `init.sql:L110` **种子数据 ON DUPLICATE KEY UPDATE 使用已弃用 VALUES() 函数**：MySQL 8.0.20+ 起 VALUES(col) 会产生 deprecated warning（不影响当前执行）。 → **建议**：后续统一改用行别名语法 INSERT ... VALUES (...) AS new ON DUPLICATE KEY UPDATE col = new.col。

### 2.2 Coder 实现期隐式决策（4 项 — Spec 未写死、AI 自行拍板）
| 编号与位置 | AI 决定与理由 | 备选方案 |
| :--- | :--- | :--- |
| **`ID-1`** `OrderService.java:L119` | calculatePrice 抛 BizException 时仅对 RPC_CALL_FAILED 触发退券补偿，确定性业务拒绝不补偿（COUPON_INVALID / COUPON_EXHAUSTED 在下游事务内已回滚，再发退券无意义且增 RPC 负担；只有读超时/响应丢失才可能下游已提交。） | 所有异常一律无条件调用幂等 releaseCouponSafely（更保守，但每次券不可用都会多发一次无效 RPC） |
| **`ID-2`** `OrderService.java:L209` | previewOrder 中用 !Boolean.FALSE.equals(pricing.getCouponValid()) 将 null 视作券有效（兼容旧版 pricing-risk-service 未返回 couponValid 字段时的响应，避免无券订单在灰度窗口误判为券无效。） | 严格要求 Boolean.TRUE.equals(...)（需确保 pricing-risk-service 严格先完成全量升级） |
| **`ID-3`** `PricingRiskService.java:L101` | 有效期临界点采用 !expiresAt.isAfter(now)（即 now >= expiresAt 即判定过期）（与常见左闭右开有效期区间对齐，消除恰好等于过期时刻的歧义。） | 使用 expiresAt.isBefore(now)（恰好等于过期秒数仍放行） |
| **`ID-4`** `OrderService.java:L162` | previewOrder 内联复写商品/数量/上架校验，未抽公共私有方法（保持对 createOrder 既有校验代码零改动（最小 Diff），且目前仅两处重复未触达 Rule of Three。） | 抽取 private Product loadOnSaleProduct(String sku, int quantity) 消除重复并防口径漂移（见 P2 F-4） |

### 2.3 需确认的存量行为变化（3 项）
| 编号与场景 | 改造前 → 改造后 | 影响对象 |
| :--- | :--- | :--- |
| **`B-1`** 老券单用户使用次数 | 无限制，同一用户可无限次核销同一张券 **→** per_user_limit 默认 1，第 2 次返回 409 COUPON_EXHAUSTED | 存量用户 / 旧种子券 |
| **`B-2`** 历史无流水订单取消退券 | 无条件 remaining_count + 1（重复退券会多加） **→** 仅按 t_coupon_usage 流水回补，上线前无流水的历史订单取消不再回补 | 上线前存量未完成订单 |
| **`B-3`** 跨服务灰度发布窗口 | 算价不校验 orderNo，也不识别 dryRun **→** 真实核销缺 orderNo 抛 400；旧 pricing 忽略 dryRun 可能导致预览误核销（建议两服务同批发布） | 灰度期间跨版本调用方 |

---

## 3. 存量影响面 & 建议阅读顺序

**💥 存量中高风险组件（`git grep` 实查调用点）：**
| 存量组件 | 真实调用点 | 兼容性与上线要求 |
| :--- | :--- | :--- |
| 🟡 **PricingCalculateRequest（新增可空 dryRun / orderNo）** | 🔒 生产 `7` / 测试 `10` | ⚠️ 跨版本窗口：新 pricing 对无 orderNo 真实核销抛 400（见 B-3 / F-2） |
| 🟡 **PricingRiskService#releaseCoupon 语义变更（按流水幂等回补）** | 🔒 生产 `6` / 测试 `9` | ⚠️ 行为变更：改造前无流水的历史订单取消不再回补（见 B-2） |
| 🔴 **t_coupon 新增 per_user_limit / expires_at + 新建 t_coupon_usage** | 🔒 生产 `8` / 测试 `0` | ⚠️ 未执行迁移脚本的存量库将因缺列报 500 |

> 另有 2 处低风险向后兼容扩展已收至文末折叠底账。

**🗺️ 建议阅读顺序（端到端业务链路自顶向下，底座置后，单测已分离）：**
1. 🔴 **下单主链路：近 24h 风控 + 锁券限次核销 + 异常补偿**（附 24 块单测） — 入口：`POST /api/v1/orders → OrderService#createOrder`
   - 调用链路：`createOrder 聚合 & 单号前移` → `checkRisk 单日风控` → `calculate 锁券限次写流水` → `算价/扣库异常退券补偿`
   - **入口编排：近 24h 有效订单聚合与 orderNo 前移**：在调下游 RPC 前先生成真实 orderNo 统一流水与补偿单号，并用 COALESCE(SUM) 聚合近 24h 有效订单实付下传风控（对齐索引 idx_order_user_status）。
   - **跨服务风控：单日累计消费上限校验**：在既有黑名单与单笔上限之后追加单日校验：null 按 0 兼容老调用方，Math.addExact 防溢出，按原价叠加判定上限。
   - **跨服务核销：FOR UPDATE 锁券 + 有效期/限次校验 + 写核销流水**：真实核销事务先锁 t_coupon 行串行化同券请求，校验有效期（见 ID-3）与单用户 CONSUMED 次数，再扣减余量并落 t_coupon_usage 流水。
   - **失败回滚闭环：算价超时 / 扣库存异常的全路径退券补偿（含 F-1 修复）**：算价读超时或扣库存异常时下游可能已提交核销，合并 try 块仅对 RPC_CALL_FAILED 与 RuntimeException 按真实 orderNo 回补（见 ID-1）。
2. 🟡 **下单试算预览：无事务只读编排 + dryRun=true**（附 13 块单测） — 入口：`POST /api/v1/orders/preview → OrderController#previewOrder`
   - 调用链路：`POST /preview 路由 & DTO` → `previewOrder 只读编排` → `下游 dryRun=true 结论分流`
   - **HTTP 入口：新增预览路由与响应 DTO**：挂在 /api/v1/orders 下自动复用 AuthInterceptor 鉴权与 CreateOrderRequest 的 @Valid 校验，返回精简预览响应。
   - **服务编排：无事务只读校验与风控/试算串联**：不加 @Transactional 且全程零写；先做商品/库存快照拦截省去无效 RPC，再调风控与 dryRun=true 算价，并对旧版 null couponValid 兜底为 true（见 ID-2）。
   - **下游试算分流：dryRun=true 零锁零写与 rejectCoupon 返回 200 结论**：与真实核销共用一套有效期/限次校验规则防口径漂移：dryRun 下不锁行、不扣减、不写流水，券不可用时由 rejectCoupon 返回 couponValid=false 结论而非抛异常。
3. 🔴 **取消订单与失败补偿：按流水幂等退券**（附 2 块单测） — 入口：`OrderService#cancelOrder / 下单异常补偿 → PricingRiskService#releaseCoupon`
   - 调用链路：`releaseCoupon 按流水条件回补`
   - **退券幂等闸门：以 t_coupon_usage 影响行数决定是否回补 remaining_count**：仅当 releaseByOrderNo 影响行数 > 0 时才执行 remaining_count + 1；重复退券、历史无流水订单或券码不匹配直接短路防多加（见 B-2）。
4. 🟡 `[底座/按需]` **底座与契约附录：共享 RPC DTO、实体配置与 DDL** — 说明：`按需查阅（读完上面 3 条业务链路后，再核对字段定义与迁移脚本即可）`
   - 包含内容：`RPC DTO (+5可空字段)` · `优惠券实体 & 风控配置` · `表结构 DDL & 存量迁移`
   - **跨服务 RPC 契约扩展（5 个可空字段）**：保持微服务单向依赖，全部新能力通过既有 RPC DTO 扩展可空字段传递，避免破坏老签名（灰度窗口注意 B-3）。
   - **优惠券实体字段与单日风控配置项**：Coupon 新增 perUserLimit / expiresAt，新增 CouponUsage 流水实体，单日风控上限抽至 application.yml 便于按环境覆写。
   - **表结构升级（init.sql 新库 + migration 存量库脚本）**：init.sql 不会给存量库补列，因此配套一次性迁移脚本；t_coupon_usage 以 order_no 唯一键作为退券幂等事实源。

---

## 4. 待验证短板 & 下一步

- ⚠️ **未实测 `AC-17`**：DDL 与种子可执行（t_coupon 新列 / t_coupon_usage / EXPIRED20）（🤖 AI 静态声明 · 待 /verify 实测）
- ⚠️ **失败模式待实测**：同一用户并发用同券（per_user_limit=1）（🔒 单测实跑 1 例通过 · 真实环境待 /verify）
- ✅ **自动回环已修复**：`F-1`（R1）（第 1 轮 P1=1（F-1 算价超时/扣库异常缺退券补偿）打回 → 第 2 轮已修复并补 3 条回归单测，P0=0 / P1=0 / P2=4，结论 PASS_WITH_COMMENTS。）
- 🖥️ **交互式审阅台**：打开 `docs/specs/changes/20261206-coupon-risk-preview/cr-review.html` 逐行看 Diff、展开完整方法与一键导出修改指令；CR 定稿后可执行 `/verify` 做真实环境端到端取证。

<details>
<summary>📋 展开完整验证与合规底账（失败模式 8 条 · AC 17 条 · 团队规范 11 条 · 低风险影响 2 条 · 历史修复 1 条）</summary>

### 其余行为变化（无需额外确认）
- **`B-4` 单日风控累计口径**：仅校验黑名单与单笔上限（50 万分） → 新增近 24h 有效订单实付 + 本次原价 <= 100 万分（券抵扣不释放额度）（影响：当日高频大额下单用户）

### 低风险存量兼容改动
- **PricingCalculateResponse（新增可空 couponValid / couponMessage）**（生产 13 / 测试 14）：✅ 向后兼容（null 视为券有效，见 OrderService.java:209 / ID-2） — previewOrder 正常与券不可用两例单测通过
- **RiskCheckRequest（新增 @Min(0) recent24hAmountCents）**（生产 7 / 测试 3）：✅ 向后兼容（null 按 0，PricingRiskService.java:60） — checkRisk_whenRecent24hAmountNull_treatsAsZero + AC-1 单测全绿

### 失败模式防御表
| 故障场景 | 预期行为 | 实证级别 |
| :--- | :--- | :--- |
| 算价 RPC 已核销但响应丢失/读超时（下游已提交 CONSUMED + remaining_count-1） | 按同一真实 orderNo 退券一次后原样抛出 RPC_CALL_FAILED；订单不落库、库存不扣；用户券额度不被永久占用 | 🔒 Surefire 实测通过 (1 例) |
| 扣库存 SQL 抛运行时异常（连接重置/死锁回滚） | 本地事务整体回滚，下游已核销的券按同一 orderNo 退券一次，原异常保留堆栈抛出 | 🔒 Surefire 实测通过 (1 例) |
| 券确定性拒绝（COUPON_INVALID / COUPON_EXHAUSTED / PARAM_INVALID） | 下游事务已回滚，本地不得再退券；异常码与文案原样透出 400/409 | 🔒 Surefire 实测通过 (1 例) |
| 并发售罄（库存条件更新影响行数 0） | 单路径回补一次已核销券并返回 409 INSUFFICIENT_STOCK，不落订单、不发 MQ | 🔒 Surefire 实测通过 (1 例) |
| 同一 orderNo 重复退券 / 补偿重放 | releaseByOrderNo 影响行数 0 → 仅记 info 日志，不再 remaining_count+1（天然幂等） | 🔒 Surefire 实测通过 (1 例) |
| 同一用户并发用同券（per_user_limit=1） | SELECT ... FOR UPDATE 串行化同券核销，第二个请求计数命中上限后 409，不扣减、不写流水 | 🔒 单测实跑 1 例通过 · 真实环境待 /verify |
| 预览接口被高频调用（零写要求） | 不扣库存、不写券/流水、不落订单、不发 MQ，风控拒绝与券不可用仍返回 200 结论 | 🔒 Surefire 实测通过 (3 例) |
| 单日风控边界（等于上限 / null 累计 / 超限） | 等于上限通过（PASS），null 按 0 处理，超限返回 DAILY_AMOUNT_LIMIT_EXCEEDED | 🔒 Surefire 实测通过 (3 例) |

### Spec 验收标准矩阵（AC）
| AC | 验收标准摘要 | 实现落点 | 实证级别 |
| :--- | :--- | :--- | :--- |
| `AC-1` | 下单：近 24h 聚合下传 + orderNo 前移且落库号与算价号一致 | `OrderService#createOrder` | 🔒 Surefire 实测通过 (1 例) |
| `AC-2` | 单日风控上限：超限拒绝 / 等于上限通过 / null 按 0 | `PricingRiskService#checkRisk` | 🔒 Surefire 实测通过 (3 例) |
| `AC-3` | 黑名单与单笔上限优先于单日判断 | `PricingRiskService#checkRisk` | 🔒 Surefire 实测通过 (2 例) |
| `AC-4` | 真实核销：过期券抛 COUPON_INVALID 且零写 | `PricingRiskService#calculateAndConsumeCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-5` | 真实核销：单用户限次抛 COUPON_EXHAUSTED 且零写 | `PricingRiskService#calculateAndConsumeCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-6` | 真实核销：扣减 + 写 CONSUMED 流水（含 orderNo/consumedAt） | `PricingRiskService#calculateAndConsumeCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-7` | 真实核销缺 orderNo 抛 PARAM_INVALID 且零写 | `PricingRiskService#calculateAndConsumeCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-8` | dryRun 有效券只读试算、零写 | `PricingRiskService#calculateAndConsumeCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-9` | dryRun 券不可用返回结论（过期/限次/余量 0）且零副作用 | `PricingRiskService#rejectCoupon` | 🔒 Surefire 实测通过 (3 例) |
| `AC-10` | 退券首次成功回补一次 | `PricingRiskService#releaseCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-11` | 重复退券/券码不匹配不回补 | `PricingRiskService#releaseCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-12` | 预览正常路径：金额与结论正确且四类写操作零发生 | `OrderService#previewOrder` | 🔒 Surefire 实测通过 (1 例) |
| `AC-13` | 预览风控拒绝返回 200 结论 | `OrderService#previewOrder` | 🔒 Surefire 实测通过 (1 例) |
| `AC-14` | 预览券不可用返回 200 结论（discount=0 / applied=null） | `OrderService#previewOrder` | 🔒 Surefire 实测通过 (1 例) |
| `AC-15` | 预览数量/商品不存在/下架/库存不足边界，且均无 RPC 无写副作用 | `OrderService#previewOrder` | 🔒 Surefire 实测通过 (4 例) |
| `AC-16` | 无券算价回归（不查券、不写流水） | `PricingRiskService#calculateAndConsumeCoupon` | 🔒 Surefire 实测通过 (1 例) |
| `AC-17` | DDL 与种子可执行（t_coupon 新列 / t_coupon_usage / EXPIRED20） | `sql/init.sql + migration SQL` | 🤖 AI 静态声明 · 待 /verify 实测 |

### 团队规范合规台账（规范源：`CONSTITUTION.md · RULE.md · AGENTS.md`）
| 规则 | 级别 | 状态 | 证据 |
| :--- | :-: | :-: | :--- |
| **`RULE-JSON-01`** 严禁 Fastjson，统一注入 Jackson ObjectMapper | `P0` | ✅ 合规 | 复用既有注入 ObjectMapper，pom.xml 无变更 |
| **`RULE-SEC-01`** 用户态订单读写必须取 UserContext 并校验归属 | `P0` | ✅ 合规 | preview 取 UserContext.getUserId()；聚合 SQL 按 user_id 过滤 |
| **`RULE-TX-01`** 写事务必须 rollbackFor=Exception.class 且 MQ 仅 afterCommit 发布 | `P1` | ✅ 合规 | createOrder / calculateAndConsumeCoupon / releaseCoupon 均声明 rollbackFor=Exception.class；MQ 仍走 publishAfterCommit |
| **`R-01`** 统一 Result<T> + BizException，禁止吞异常返回 null | `P1` | ✅ 合规 | rejectCoupon 统一抛 BizException 或返回结论 |
| **`R-02`** 金额 Long 分 + Math.multiplyExact / Math.addExact / SUM 用 COALESCE | `P1` | ✅ 合规 | addExact(:61)、multiplyExact(:80)、OrderMapper.xml COALESCE |
| **`R-03`** 用户态接口经 AuthInterceptor + UserContext 鉴权 | `P0` | ✅ 合规 | POST /api/v1/orders/preview 落在 /api/v1/orders/** 拦截范围，带 @Valid |
| **`R-04`** XML/注解 SQL 全部 #{} 参数绑定，禁止 ${} | `P0` | ✅ 合规 | #{userId} / #{since}；CouponMapper 与 CouponUsageMapper 均为 #{} |
| **`R-05`** 禁止私自新增 Maven 依赖、禁止范围外改动 | `P1` | ✅ 合规 | 仅 14 改 + 4 新增，pom.xml 无变更 |
| **`R-06`** 条件更新防超卖 + 失败显式补偿 | `P1` | ✅ 合规 | deductStock==0、算价超时、扣库异常与落库异常四处均按真实 orderNo 补偿 |
| **`R-07`** 单测 JUnit5 + Mockito + AssertJ，含无副作用断言 | `P2` | ✅ 合规 | 40 条单测命名规范，异常与只读分支均含 verify(never()) |
| **`R-08`** 事务内避免长耗时外部调用（既有模式说明） | `P2` | ✅ 合规（沿用既有模式） | design.md §5 已明确沿用既有模式并补全补偿闭环 |

### 前序回环已修复记录
- **[P1] `F-1`（R1）** 券核销后算价 RPC 超时或扣库存异常缺退券补偿 — 已在第 2 轮核销：OrderService.java:106-127 已完成条件回补，OrderServiceTest 新增 3 条回归用例实测通过。

</details>

<details>
<summary>📦 展开变更文件清单（生产 16 个 · 测试 2 个）</summary>

**生产与配置/SQL 文件：**
- `[MODIFIED]` `order-common/src/main/java/com/company/common/rpc/PricingCalculateRequest.java` (`+4/-0`)
- `[MODIFIED]` `order-common/src/main/java/com/company/common/rpc/PricingCalculateResponse.java` (`+2/-0`)
- `[MODIFIED]` `order-common/src/main/java/com/company/common/rpc/RiskCheckRequest.java` (`+3/-0`)
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/controller/OrderController.java` (`+6/-0`)
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/mapper/OrderMapper.java` (`+5/-0`)
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/service/OrderService.java` (`+90/-12`)
- `[MODIFIED]` `order-service/src/main/resources/mapper/OrderMapper.xml` (`+8/-0`)
- `[MODIFIED]` `pricing-risk-service/src/main/java/com/company/pricing/entity/Coupon.java` (`+2/-0`)
- `[MODIFIED]` `pricing-risk-service/src/main/java/com/company/pricing/mapper/CouponMapper.java` (`+4/-0`)
- `[MODIFIED]` `pricing-risk-service/src/main/java/com/company/pricing/service/PricingRiskService.java` (`+97/-16`)
- `[MODIFIED]` `pricing-risk-service/src/main/resources/application.yml` (`+1/-0`)
- `[MODIFIED]` `sql/init.sql` (`+25/-5`)
- `[ADDED]` `order-service/src/main/java/com/company/orderhub/dto/OrderPreviewResponse.java` (`+24/-0`)
- `[ADDED]` `pricing-risk-service/src/main/java/com/company/pricing/entity/CouponUsage.java` (`+23/-0`)
- `[ADDED]` `pricing-risk-service/src/main/java/com/company/pricing/mapper/CouponUsageMapper.java` (`+16/-0`)
- `[ADDED]` `sql/migration_20261206_coupon_risk_preview.sql` (`+35/-0`)

**测试文件：**
- `[MODIFIED]` `order-service/src/test/java/com/company/orderhub/service/OrderServiceTest.java` (`+310/-2`)
- `[MODIFIED]` `pricing-risk-service/src/test/java/com/company/pricing/service/PricingRiskServiceTest.java` (`+271/-14`)

</details>
