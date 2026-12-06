# CR 导读卡：商品安全库存 + 待支付订单超时失效 + 批量超时关单

> **结论**：`PASS_WITH_COMMENTS`（第 `1` 轮 · 未决 `P0:0 / P1:0 / P2:6`）｜ **审查难度**：🟡 中（约 5 分钟） ｜ **变更规模**：`14` 生产 + `3` 测试文件（`+645 / -24`）
> **实证门禁**：编译 `✅ BUILD SUCCESS` ｜ 🔒 Surefire `59/59` 通过（3.64s） ｜ AC `19/20` 实测 ｜ 团队规范 `8/8` 合规 ｜ 基线 `fdfa05b`
> **高危预警**：⚠️ 触及 5 处中高风险存量组件 · 含 DB 表结构/迁移脚本 · 6 项待 `/verify` 或未单测实证

---

## 1. 改动全景与设计取舍

本次上线 3 项核心能力（59 项单元测试全绿，未发现阻断性 Bug）：

1. 下单与下单预览不再卖出商品预留的安全库存；
2. 新建待支付订单自动带上过期时间，超时后禁止支付且不再占满近 24 小时风控额度；
3. 新增批量超时关单接口，逐单独立关闭并自动归还库存与优惠券。

```mermaid
flowchart LR
    n_ctrl_order["[修改] OrderController · create/preview/pay/close-expired"]
    n_ctrl_product["[复用] ProductController · createProduct / adjustStock"]
    n_os["[修改] OrderService · create/preview/pay/closeExpiredOrders"]
    n_ps["[修改] ProductService · createProduct / adjustStock"]
    n_eoc["[新增] ExpiredOrderCloser · closeOne 独立事务"]
    n_pm["[新增] ProductMapper · deductStockAboveSafety（新增）"]
    n_om["[修改] OrderMapper · 支付闸门/聚合/扫描/CAS 关单"]
    n_prs["[复用] PricingRiskRpcGateway · releaseCouponSafely（幂等退券）"]
    n_mq["[复用] OrderEventProducer · ORDER_EXPIRED"]
    n_db["[新增] MySQL DDL · safety_stock / expires_at / 索引"]
    n_ctrl_order -->|"orders/**"| n_os
    n_ctrl_product -->|"products/**"| n_ps
    n_os -->|"deductStockAboveSafety"| n_pm
    n_os -->|"pay / 聚合 / 扫描"| n_om
    n_os -->|"closeOne"| n_eoc
    n_eoc -->|"CAS 取消"| n_om
    n_os -->|"releaseCouponSafely"| n_prs
    n_os -->|"ORDER_EXPIRED"| n_mq
    n_ps -->|"adjustStock → deductStock"| n_pm
    n_om -->|"SQL 落点"| n_db
    classDef newNode fill:#dafbe1,stroke:#1a7f37,color:#1f2328
    classDef modNode fill:#fff8c5,stroke:#9a6700,color:#1f2328
    classDef reuseNode fill:#f1f5f9,stroke:#6e7781,stroke-dasharray:4 3,color:#59636e
    class n_eoc,n_pm,n_db newNode
    class n_ctrl_order,n_os,n_ps,n_om modNode
    class n_ctrl_product,n_prs,n_mq reuseNode
```

**关键设计落地（来自 `design.md`）：**
- **`D-1` 下单扣减与人工调库使用两条 SQL**：新增 deductStockAboveSafety 专供下单；deductStock 原样保留给 adjustStock 🔒 已实测
- **`D-2` expires_at 由应用层写入、DB 允许 NULL**：列 DATETIME NULL；createOrder 显式写入 now + autoCancelMinutes 🔒 已实测
- **`D-3` 支付以「未超时」条件更新作为唯一闸门**：单条 SQL 同时校验 PENDING_PAYMENT 与未超时，影响行数 0 时按快照分流错误码 🔒 已实测
- **`D-4` 风控聚合在 SQL 内排除已超时待支付单**：PAID 全额计入；PENDING_PAYMENT 仅 expires_at 为空或未过期计入 🔒 已实测
- **`D-5` 批量关单逐单独立事务 + 事务外退券/发 MQ**：closeExpiredOrders 无事务；closeOne 独立事务 CAS+回补；提交后再退券与发事件 🔒 已实测
- **`D-6` 关单入口契约**：POST /api/v1/orders/close-expired，limit 默认 50、范围 1..200，返回关闭笔数 🔒 已实测

---

## 2. 需要你拍板的事（Action Required）

### 2.1 待确认 AI 建议（4 项 · 仅列影响安全/事务/容错/口径的建议）
- **[P2] `FC-2`** `OrderController.java:L48` **close-expired 挂在用户态前缀，任意登录用户可触发全站批量关单**：该接口沿用 /api/v1/orders/** 拦截器，只校验登录态不校验角色，而它的写作用域是全站超时订单（而非当前用户）；设计 D-6 接受了 demo 阶段语义，但生产化存在越权面。 → **建议**：如保留当前 demo 方案请明确备案为内网接口；如需加固，迁至内部路径或补充管理员角色/调用方白名单校验。
- **[P2] `FD-1`** `OrderService.java:L290` **批量关单逐笔同步退券无显式超时配置**：releaseCouponSafely 为 Feign 弱依赖（默认读超时 60s），当单批 limit=200 且下游抖动时，可能长时间占满请求线程。 → **建议**：为该 Feign 客户端配置显式短 connect/read 超时（如 1s/3s）并保留降级日志。
- **[P2] `FD-2`** `ExpiredOrderCloser.java:L22` **closeOne 使用默认 REQUIRED，逐单隔离隐式依赖调用方无事务**：目前靠 closeExpiredOrders 不加 @Transactional 保证逐笔提交；若未来有人在事务方法内复用 closeOne，将退化为同一事务并破坏单笔失败隔离。 → **建议**：显式改为 @Transactional(propagation = REQUIRES_NEW, rollbackFor = Exception.class) 从根源锁定独立事务语义。
- **[P2] `FD-4`** `OrderService.java:L149` **auto-cancel-minutes 配置为 0 或负数时缺少校验与告警**：若线上配置误填 <= 0，所有新订单创建瞬间即过期，表现为「刚下单就无法支付」且无明显告警日志。 → **建议**：在配置属性绑定处加 @Positive 或启动校验，非法配置直接 fail-fast 或告警兜底。

### 2.2 Coder 实现期高影响隐式决策（1 项 · Spec 未写死、影响运行行为/容错）
| 编号与位置 | AI 决定与理由 | 备选方案 |
| :--- | :--- | :--- |
| **`ID-8`** `OrderService.java:L284` | 批量关单 catch(Exception) 吞掉单笔失败并记 error 日志，留待下一轮扫描重试（保证单笔 DB/网络异常不会中断整批关单；由于 CAS 未提交即未回补库存，下轮重试安全幂等） | 遇到未知异常立即中止整批并向上抛出（会阻塞后续超时单释放库存，但告警更直接） |

### 2.3 需确认的存量行为变化（4 项）
| 编号与场景 | 改造前 → 改造后 | 影响对象 |
| :--- | :--- | :--- |
| **`B-1`** 下单/预览可售库存口径 | stock >= quantity 即可下单 **→** stock - safety_stock >= quantity；存量商品默认 0，行为不变 | 存量商品（仅配置安全库存后生效） |
| **`B-3`** 新建待支付订单 | 订单无过期概念，永久可支付 **→** 写入 expires_at = now + 配置分钟数（默认 30）；历史 NULL 单不超时 | 新订单 / 历史订单 |
| **`B-4`** 支付已超时订单 | 只要 PENDING_PAYMENT 即可支付 **→** 返回 409 ORDER_EXPIRED，无状态变更与事件；历史 NULL 单仍可支付 | 全部支付调用方 |
| **`B-5`** 近 24h 风控消费聚合 | 所有待支付/已支付订单全额计入 **→** 已超时的待支付单不再计入（额度自动释放）；NULL 待支付单与 PAID 仍计入 | 风控单日额度 |

---

## 3. 存量影响面 & 建议阅读顺序

**💥 存量中高风险组件（`git grep` 实查调用点）：**
| 存量组件 | 真实调用点 | 调用方受到的影响 | 需要你后续做什么 |
| :--- | :--- | :--- | :--- |
| 🔴 **t_product 与 t_order 存量表结构变更（需先迁移后发布）** | 🔒 生产 `2` / 测试 `0` | 新版本应用启动后，下单、支付、风控聚合与批量关单都会直接读写 safety_stock 和 expires_at 两列；若先发应用未迁库，上述核心接口会直接报 SQL 未知列错误。 | ⚡ 上线必须动作：① 发布应用前先在目标库执行 sql/migration_20261206_safety_stock_order_expiry.sql（老数据带默认值/可空，无需刷数）；② 上线前用 /verify 在真实 MySQL 跑一遍迁移验证。 |
| 🔴 **OrderService#payOrder（老支付逻辑替换更新 SQL）** | 🔒 生产 `3` / 测试 `5` | 以前只要订单是待支付状态就能一直付成功；改动后，已超过 expires_at 的新订单发起支付会收到新的 409 错误码 ORDER_EXPIRED（历史 expires_at 为 NULL 的老单不受影响，仍可支付；取消/退款仍走原 SQL 不受影响）。 | 📣 联调确认：确认前端/支付调用方已识别新错误码 409 ORDER_EXPIRED（提示「订单已超时，请重新下单」），避免展示生硬的通用报错。 |
| 🔴 **OrderMapper#sumRecentValidOrderAmountCents（风控 24h 消费聚合方法）** | 🔒 生产 `2` / 测试 `5` | ① 代码编译面：方法由 2 参改为 3 参（新增 now），同服务内唯一生产调用点与 4 处单测已同步改齐；② 业务行为面：用户有未支付且已超时的订单时，这部分金额不再占满近 24 小时风控额度，下单/预览更容易通过风控。 | ✅ 无需你额外改代码（该 Mapper 仅在 order-service 内部调用，未对外暴露且已全部同步修改；只需确认业务上认可「超时待支付单自动释放风控额度」）。 |
| 🟡 **ProductMapper#restoreStock（既有库存回补 SQL 新增调用方）** | 🔒 生产 `4` / 测试 `4` | 既有手动取消订单逻辑不受影响；但现在同一张待支付订单可能同时面临「用户手动取消/支付」与「定时任务触发批量超时关单」并发竞争，若并发控制有漏洞会导致库存多加。 | 🔍 建议验证：上线前执行 /verify 跑一次端到端超时关单取证，确认重复触发 close-expired 时库存只回补一次。 |
| 🟡 **OrderService 构造器依赖扩展（7 参 → 8 参）** | 🔒 生产 `2` / 测试 `3` | 构造器末尾新增第 8 个参数 ExpiredOrderCloser；Spring 运行期自动装配无感知，仅手工 new 对象的测试代码会因参数数量变化编译报错（本仓既有测试已全部同步补齐）。 | ✅ 无需你额外操作（若其他未合并分支里也手工 new 了 OrderService，合并代码时顺手补上第 8 个参数即可）。 |

> 另有 3 处低风险向后兼容扩展已收至文末折叠底账。

**🗺️ 建议阅读顺序（端到端业务链路自顶向下，单测已分离）：**
1. 🔴 **安全库存下单与预览链路**（附 20 块单测） — 入口：`下单：POST /api/v1/orders → createOrder ｜ 并列预览：POST /api/v1/orders/preview → previewOrder`
   - 调用链路：`下单入口改走安全库存扣减` → `deductStockAboveSafety 原子 SQL` ｜ `并列入口：下单预览预校验`
   - **下单入口：扣减库存改走安全库存口径**：本方法负责完整下单编排（风控校验 → 算价核销券 → 扣库存 → 落库）。本次只将「扣库存」一步由普通扣减替换为 deductStockAboveSafety，让可售量校验下沉到数据库行锁中原子完成；若并发售罄返回 0，则沿用下方原有补偿逻辑自动退券并抛出库存不足。
   - **原子扣减 SQL：保证扣后剩余不低于安全库存**：在 ProductMapper 新增专供下单的扣减方法与 XML SQL，执行 UPDATE 时在 WHERE 条件直接约束「stock - safety_stock >= quantity」。借助数据库行锁避免高并发先查后扣造成超卖，同时把原有的 deductStock 完整留给后台人工调库（运营仍可手动调低至安全库存以下）。
   - **下单预览预校验：在调用风控与算价前按同一口径拦截**：previewOrder 是只读试算接口，用来在用户提交订单前预估价格和校验资格（不扣库存、不核销券）。本次在调用下游风控/算价 RPC 之前，把库存拦截公式同步改成「stock - safetyStock」（空值按 0 兜底防 NPE），确保预览提示与真实下单的库存口径完全一致，避免预览通过却下单失败。
2. 🔴 **待支付订单超时失效与支付闸门**（附 7 块单测） — 入口：`写入：createOrder ⋯▸ 支付校验：POST /api/v1/orders/{orderNo}/pay → payOrder`
   - 调用链路：`下单时写入 expiresAt` ⋯> `支付时未超时条件更新与 409 分流` ｜ `本功能新增字段 / 错误码 / 幂等补列`
   - **下单落库时写入订单过期时间 expiresAt**：在 createOrder 装配订单对象时，按配置项 auto-cancel-minutes（默认 30 分钟）计算并写入 expiresAt 字段。数据库层允许该列为 NULL，这样上线前的历史老订单无需刷数回填，依然保持原状不会被误判过期。
   - **支付唯一闸门：状态 + 未超时条件更新，失败精准分流 409**：payOrder 负责校验订单归属并把订单置为已支付。为了避免「先查未过期、刚准备更新时已超时或被关单」的并发竞态，直接改用单条条件更新 SQL updateStatusToPaidIfNotExpired 作为唯一闸门（历史 expires_at 为 NULL 的老单同样放行）；当影响行数为 0 时，再根据快照的 expiresAt 精准区分抛出 409 ORDER_EXPIRED 或原来的状态错误。
   - **本功能新增字段与契约：Order.expiresAt、ORDER_EXPIRED 错误码与幂等查询补列**：本功能为了承载订单过期语义新增了 3 处模型/契约改动：① Order 实体新增 expiresAt 字段（供下单写入、支付校验与返回给前端展示）；② ErrorCode 新增 409 ORDER_EXPIRED 错误码（供支付超时分支抛出）；③ 幂等查询 SQL selectByUserAndIdempotencyKey 的显式列清单补齐 expires_at，避免重复请求幂等命中时返回的订单丢失过期时间。
3. 🟡 **近 24 小时风控聚合口径**（附 6 块单测） — 入口：`createOrder / previewOrder → OrderService#recentValidAmount → OrderMapper#sumRecentValidOrderAmountCents`
   - 调用链路：`应用层取同一时刻快照 (since, now)` → `聚合 SQL 排除已超时待支付单`
   - **应用层：一次取 now 并同步推导 24 小时窗口起点**：recentValidAmount 被下单与下单预览共同调用，用于汇总用户近 24 小时有效消费金额传给风控服务。本次将 Mapper 方法由 2 参扩展为 3 参 (userId, since, now)，由应用层一次获取 now 并推导 since，保证查询窗口与超时判定基准对齐且方便单元测试断言。
   - **SQL 落点：PAID 全额计入 + 仅未超时/NULL 的待支付单计入**：在聚合 SQL 中把原先的 status IN ('PAID','PENDING_PAYMENT') 细化为「已支付全额计入，待支付仅统计 expires_at 为空（历史老单）或尚未过期的订单」。这样订单一旦超时，即使定时关单还没扫到，用户的风控额度也会实时释放，且过滤下沉到数据库直接利用既有联合索引。
4. 🔴 **批量超时关单链路**（附 13 块单测） — 入口：`POST /api/v1/orders/close-expired?limit=50 → OrderService#closeExpiredOrders → ExpiredOrderCloser#closeOne`
   - 调用链路：`Controller 批量关单入口` → `扫描候选 + 逐笔编排与异常隔离` → `closeOne 独立事务 CAS + 回补库存` ⋯> `时间线展示 ORDER_EXPIRED 文案`
   - **HTTP 入口：接收批量关单触发请求与 limit 参数**：在 OrderController 新增 POST /api/v1/orders/close-expired 接口，接收可选查询参数 limit（默认 50），直接委托给 OrderService#closeExpiredOrders 执行并返回本次实际关闭的订单笔数。按设计约定服务内不内置定时任务，仅暴露幂等触发入口给外部调度器或运营调用，后续由步骤 2 校验 limit 上限 200 防止扫表风暴。
   - **批量编排：扫描过期候选、逐笔隔离异常并提交后退券发事件**：OrderService#closeExpiredOrders 负责整批调度且刻意不加 @Transactional：先校验 limit 必须在 1..200 之间，再按过期时间正序扫描最多 limit 条已超时的待支付候选单；随后在循环中逐笔调用步骤 3 的 expiredOrderCloser.closeOne 做独立事务关单（单笔抛异常仅记录日志并跳过，不阻断整批），只有 closeOne 返回 true（事务已提交）后，才调用幂等退券并发布 ORDER_EXPIRED 事件。
   - **单笔独立事务：CAS 关单命中才回补库存（含全部新增关单 SQL）**：新建独立 Spring Bean ExpiredOrderCloser，让 closeOne 的 @Transactional 代理真正按单笔生效（避免同类自调用导致事务失效）。方法内先执行带「待支付 + 已过期」条件的 CAS 关单 SQL cancelExpiredIfPending，只有影响行数 = 1（证明本轮真正抢到关单权、未被并发支付或重复关单）时才执行 restoreStock 回补库存并返回 true，从根源杜绝重复加库存。
   - **时间线文案：把 ORDER_EXPIRED 事件映射为「订单超时关闭」**：OrderService#summarize 负责把订单事件日志中的英文事件类型翻译为面向用户的中文时间线文案。本次在 switch 中补齐 ORDER_EXPIRED →「订单超时关闭」分支，确保超时关闭后的订单在时间线页面展示清晰，未识别的事件类型仍原样兜底回显。
5. 🟡 **商品创建与人工调库**（附 8 块单测） — 入口：`创建：POST /api/v1/products → createProduct ｜ 并列调库：PUT /api/v1/products/{sku}/stock → adjustStock`
   - 调用链路：`createProduct 落库 safetyStock` ｜ `并列对照：人工调库保持原口径` ｜ `本功能新增字段：入参 DTO 与商品实体`
   - **创建商品：安全库存可选，未传默认落库 0**：ProductService#createProduct 负责校验 SKU 唯一性并新建上架商品。本次补充把入参中的 safetyStock 写入实体（前端或旧调用方不传时自动按 0 落库，保证完全向后兼容且不改动既有种子商品基线）。
   - **后台人工调库：刻意保持原 deductStock，允许击穿安全库存**：运营日常盘点或人工扣减库存时，业务上必须允许把总库存调整到低于安全库存阈值，因此 adjustStock 刻意没有改走安全库存 SQL，仍继续调用原有的普通 deductStock（仅要求 stock >= 扣减量）。
   - **本功能新增字段：CreateProductRequest 与 Product.safetyStock**：为了支持「商品安全库存」功能新增了 2 处字段定义：① CreateProductRequest 新增可选字段 safetyStock 并加 @Min(0) 防止传入负数；② Product 实体新增 safetyStock 字段，供创建商品落库以及下单/预览计算可售库存时读取（响应 JSON 为纯增量字段，旧客户端可安全忽略）。
6. 🟡 `[DDL/底座]` **数据库表结构与迁移脚本（DDL）** — 说明：`上线前须先执行增量迁移脚本再发布应用（各功能实体/DTO 字段已归入对应业务主链路）`
   - 包含内容：`建表脚本 init.sql（新库）` · `存量库增量迁移脚本（先迁后发）`
   - **新库建表脚本：补充 safety_stock、expires_at 与复合索引**：同步更新 sql/init.sql，使新部署环境一步建齐所有列与索引：t_product 新增 safety_stock（非空默认 0，服务安全库存功能）；t_order 新增 expires_at（可空，服务订单超时功能）及联合索引 idx_order_status_expires（加速批量超时关单扫描）。既有测试种子数据保持不变。
   - **存量库增量迁移脚本：上线前执行，历史数据无需回填**：新增独立迁移脚本 migration_20261206_safety_stock_order_expiry.sql 供生产/测试老库升级。由于 safety_stock 带默认值 0、expires_at 允许为 NULL，两张表的历史记录都无需刷数回填；上线顺序必须为「先执行本迁移 SQL → 再滚动发布应用」。

---

## 4. 待验证短板 & 下一步

- ⚠️ **未实测 `AC-20`**：幂等查询显式列清单包含 expires_at（⚠️ 代码已实现 · 待 /verify 实测）
- ⚠️ **失败模式待实测**：支付与关单在临界点并发（同一订单）（🔒 单测已过 (2 例) · 真实环境待 /verify）
- ⚠️ **失败模式待实测**：历史 expires_at IS NULL 的待支付单（🔒 单测已过 (1 例) · 真实环境待 /verify）
- ⚠️ **失败模式待实测**：closeOne 事务在 Spring 代理下的真实提交/回滚时序（🔒 单测已过 (1 例) · 真实环境待 /verify）
- ⚠️ **失败模式待实测**：退券 RPC / MQ 慢响应或不可用（⚠️ 代码已实现 · 待 /verify 实测）
- ⚠️ **失败模式待实测**：存量库执行 DDL/迁移脚本（⚠️ 代码已实现 · 待 /verify 实测）
- 🖥️ **交互式审阅台**：打开 `docs/specs/changes/20261206-safety-stock-order-expiry/cr-review.html` 逐行看 Diff、展开完整方法与一键导出修改指令；CR 定稿后可执行 `/verify` 做真实环境端到端取证。

<details>
<summary>📋 展开完整验证与合规底账（失败模式 7 条 · AC 20 条 · 团队规范 8 条 · 低风险影响 3 条 · 历史修复 0 条）</summary>

### 其余次要代码优化建议（注释/单测细节，不影响合并）
- **[P2] `FC-1` t_order_event_log.event_type 列注释未同步新增事件类型**：顺手把该列注释补齐为 5 种事件类型即可。
- **[P2] `FC-3` AC-19 中 result.getStock() 断言因 mock 复用而恒真**：删除该恒真断言或改用两次连续 stub 返回值即可。

### 其余常规工程实现细节（无需拍板，仅备案）
- **`ID-5`**：previewOrder 可售量按 stock==null→0 归一后再算 stock - safetyStock(null→0)（保留原实现对空库存的防御，同时与扣减 SQL 口径一致）
- **`ID-6`**：支付失败分支用第二次 LocalDateTime.now() 与快照 expiresAt 比较，不复用入参 now（严格按 Spec「取当前时刻」判定，毫秒级差异不影响语义）
- **`ID-7`**：ExpiredOrderCloser 作为最后一个构造器字段注入（末尾追加 1 参，既有参数位不平移，测试改动面最小）
- **`ID-9`**：把 AC-13「无 @Transactional」静态核对写成反射断言单测（让契约约束可回归，避免后续无意加注解而无人发现）

### 其余行为变化（无需额外确认）
- **`B-2` 后台人工调库 adjustStock**：仅要求 stock >= 扣减量 → 保持不变：运营可把 stock 调减到低于 safety_stock（影响：运营调库接口）
- **`B-6` 超时关单入口（纯新增接口）**：无批量关单接口 → 新增 close-expired：逐单 CAS 取消 + 回补库存 + 幂等退券 + 发 ORDER_EXPIRED（影响：运营 / 外部调度方）
- **`B-7` 商品/订单响应 JSON 与时间线**：无新字段；时间线无超时文案 → 追加 safetyStock / expiresAt（纯增量）；时间线新增「订单超时关闭」（影响：旧客户端）

### 低风险存量兼容改动
- **ProductMapper#deductStock（既有普通扣库存 SQL 语义确认不变）**（生产 2 / 测试 5）：✅ 语义保持不变：允许调低至安全库存以下 — ProductServiceTest#adjustStock_whenNegativeDelta_deductsViaPlainDeductStockNotSafetyAware
- **OrderMapper#selectByUserAndIdempotencyKey（幂等查单补返回列）**（生产 2 / 测试 0）：✅ 纯增量补查 expires_at 列 — OrderServiceTest 幂等相关既有用例全绿
- **OrderService#summarize（时间线事件中文摘要映射）**（生产 1 / 测试 0）：✅ 仅新增 ORDER_EXPIRED switch 分支 — OrderServiceTest#getOrderTimeline_whenOrderExpiredEvent_presentsChineseSummary

### 失败模式防御表（均指代码中已实现的防护逻辑）
| 故障场景 | 已实现防御（及尚未覆盖缺口） | 验证程度 |
| :--- | :--- | :--- |
| 支付与关单在临界点并发（同一订单） | 支付与关单两条 SQL 均已改为同时带 status + expires_at 条件的原子更新，数据库行锁确保只有一方影响行数 = 1；失败方返回 409 或跳过且不发事件。 | 🔒 单测已过 (2 例) · 真实环境待 /verify |
| 同一订单被重复关单导致重复回补库存 | closeOne 中已先执行 cancelExpiredIfPending 条件更新，重复触发时影响行数为 0，代码直接返回 false 且不会调用 restoreStock。 | 🔒 单测实证 (2 例通过) |
| 历史 expires_at IS NULL 的待支付单 | 扫描关单 SQL 已加 expires_at IS NOT NULL 过滤不会误关历史老单；支付与风控聚合 SQL 均已显式兼容 expires_at IS NULL，老单可正常支付并计入风控。 | 🔒 单测已过 (1 例) · 真实环境待 /verify |
| 单笔关单流程抛异常（DB/连接异常） | 批量循环中已对每笔 closeOne 加 try/catch，异常时仅记 error 日志并继续处理下一笔；因事务回滚未回补库存，该单安全留待下一轮扫描重试。 | 🔒 单测实证 (1 例通过) |
| closeOne 事务在 Spring 代理下的真实提交/回滚时序 | 已将 closeOne 拆到独立 Spring Bean ExpiredOrderCloser 并标 @Transactional，外层 closeExpiredOrders 不带事务，确保单笔提交后才执行退券与发事件。 | 🔒 单测已过 (1 例) · 真实环境待 /verify |
| 退券 RPC / MQ 慢响应或不可用 | 已将退券与发事件放在单笔事务提交之后，且 releaseCouponSafely 内部兜底捕获异常仅记日志，不会影响关单与库存回补结果。；⚠️ 尚未覆盖：退券 Feign 客户端尚未配置显式 connect/read 超时（默认 60s），极端慢响应下 limit=200 可能长时间占满请求线程（对应待拍板建议 FD-1）。 | ⚠️ 代码已实现 · 待 /verify 实测 |
| 存量库执行 DDL/迁移脚本 | 已编写增量迁移 SQL（列带默认值或可空，无需回填历史数据）并与实体、Mapper、init.sql 五方字段一致。 | ⚠️ 代码已实现 · 待 /verify 实测 |

### Spec 验收标准矩阵（AC）
| AC | 验收标准摘要 | 实现落点 | 实证级别 |
| :--- | :--- | :--- | :--- |
| `AC-1` | 下单走 deductStockAboveSafety 且不调用 deductStock | `OrderService#createOrder` | 🔒 单测实证 (1 例通过) |
| `AC-2` | 扣减未命中按同一 orderNo 退券且不落库 | `OrderService#createOrder` | 🔒 单测实证 (1 例通过) |
| `AC-3` | 预览 stock=5/safety=3 时 quantity=3 被拦截且无 RPC/写操作 | `OrderService#previewOrder` | 🔒 单测实证 (1 例通过) |
| `AC-4` | 预览可售量边界放行，safetyStock 为空按 0 计 | `OrderService#previewOrder` | 🔒 单测实证 (1 例通过) |
| `AC-5` | 创建订单写入 autoCancelMinutes 之后的过期时间 | `OrderService#createOrder` | 🔒 单测实证 (1 例通过) |
| `AC-6` | 已超时订单支付抛 ORDER_EXPIRED 且无事件 | `OrderService#payOrder` | 🔒 单测实证 (1 例通过) |
| `AC-7` | 未超时/NULL 过期时间订单可支付并发布 ORDER_PAID | `OrderService#payOrder` | 🔒 单测实证 (2 例通过) |
| `AC-8` | 非待支付状态支付抛 INVALID_ORDER_STATUS | `OrderService#payOrder` | 🔒 单测实证 (1 例通过) |
| `AC-9` | 支付成功闸门唯一为未超时条件更新 | `OrderService#payOrder` | 🔒 单测实证 (1 例通过) |
| `AC-10` | 近 24h 聚合按 (userId, since, now) 三分量调用并下传风控 | `OrderService#recentValidAmount` | 🔒 单测实证 (2 例通过) |
| `AC-11` | 批量关单按 CAS 结果逐笔计数并只补偿成功项 | `OrderService#closeExpiredOrders` | 🔒 单测实证 (1 例通过) |
| `AC-12` | 单笔关单异常被隔离，整批继续 | `OrderService#closeExpiredOrders` | 🔒 单测实证 (1 例通过) |
| `AC-13` | 退券与发事件在 closeOne 之后，方法无 @Transactional | `OrderService#closeExpiredOrders` | 🔒 单测实证 (2 例通过) |
| `AC-14` | limit 越界抛 PARAM_INVALID 且不扫描 | `OrderService#closeExpiredOrders` | 🔒 单测实证 (1 例通过) |
| `AC-15` | CAS 未命中不回补库存并返回 false | `ExpiredOrderCloser#closeOne` | 🔒 单测实证 (1 例通过) |
| `AC-16` | CAS 命中按订单数量回补库存并返回 true | `ExpiredOrderCloser#closeOne` | 🔒 单测实证 (1 例通过) |
| `AC-17` | ORDER_EXPIRED 时间线条目摘要为「订单超时关闭」 | `OrderService#summarize` | 🔒 单测实证 (1 例通过) |
| `AC-18` | 创建商品 safetyStock 为空落 0、传 5 落 5 且状态 ON_SALE | `ProductService#createProduct` | 🔒 单测实证 (2 例通过) |
| `AC-19` | 人工调库走 deductStock 且不受安全库存限制 | `ProductService#adjustStock` | 🔒 单测实证 (1 例通过) |
| `AC-20` | 幂等查询显式列清单包含 expires_at | `OrderMapper.xml#selectByUserAndIdempotencyKey` | ⚠️ 代码已实现 · 待 /verify 实测 |

### 团队规范合规台账（规范源：`CONSTITUTION.md · AGENTS.md · RULE.md`）
| 规则 | 级别 | 状态 | 证据 |
| :--- | :-: | :-: | :--- |
| **`CONSTITUTION-RESULT`** 对外接口统一返回 Result / 业务失败抛 BizException | `P1` | ✅ 合规 | closeExpiredOrders 返回 Result<Integer>，limit 越界抛 BizException(PARAM_INVALID) |
| **`CONSTITUTION-TIME`** 时间字段统一 LocalDateTime，金额统一 Long 分 | `P1` | ✅ 合规 | now/since 均为 LocalDateTime；金额沿用 Long cents，无 Date/Calendar 混用 |
| **`RULE-TX-01`** 写事务必须 rollbackFor=Exception.class 且 MQ 仅 afterCommit 发布 | `P1` | ✅ 合规 | createOrder/payOrder/cancelOrder/refundOrder 与 closeOne 均标注 rollbackFor；事件统一走 publishAfterCommit |
| **`RULE-JSON-01`** JSON 序列化统一使用 Jackson ObjectMapper，禁用 Fastjson | `P1` | ✅ 合规 | 退款审计仍用注入的 ObjectMapper；本次未新增任何 JSON 依赖 |
| **`RULE-SEC-01`** 用户态接口必须用 UserContext + getOrder 做归属校验 | `P1` | ⚠️ 例外（D-6 已拍板） | 创建/预览/查询/支付/取消/退款/事件/时间线全部合规；close-expired 为全站写入口，按 D-6 例外，见 FC-2 |
| **`SLOP-01..06`** 无多余抽象、无重复造轮子、无新增依赖、贴合原仓风格 | `P2` | ✅ 全部通过 | 新增仅 1 个 @Service 小类（为事务代理必需）；无策略/工厂/多余封装；pom 未变更 |
| **`SPEC-SQL-01`** 新增 SQL 一律 #{} 绑定、禁止 ${} | `P1` | ✅ 合规 | 新增 4 段 SQL 全部 #{} 绑定；红线预扫 0 命中 |
| **`SPEC-DDL-CONSISTENCY`** Entity/Mapper/XML/init.sql/migration 五处字段一致 | `P1` | ✅ 静态合规（未实跑 DDL） | safety_stock/expires_at 五处命名一致；真实 ALTER TABLE 待 /verify |

</details>

<details>
<summary>📦 展开变更文件清单（生产 14 个 · 测试 3 个）</summary>

**生产与配置/SQL 文件：**
- `[MODIFIED]` `order-common/src/main/java/com/company/common/api/ErrorCode.java` (`+1/-0`)
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/controller/OrderController.java` (`+5/-0`)
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/dto/CreateProductRequest.java` (`+3/-0`)
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/entity/Order.java` (`+1/-0`)
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/entity/Product.java` (`+1/-0`)
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/mapper/OrderMapper.java` (`+12/-1`)
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/mapper/ProductMapper.java` (`+2/-0`)
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/service/OrderService.java` (`+46/-4`)
- `[MODIFIED]` `order-service/src/main/java/com/company/orderhub/service/ProductService.java` (`+2/-0`)
- `[MODIFIED]` `order-service/src/main/resources/mapper/OrderMapper.xml` (`+34/-2`)
- `[MODIFIED]` `order-service/src/main/resources/mapper/ProductMapper.xml` (`+8/-0`)
- `[MODIFIED]` `sql/init.sql` (`+4/-1`)
- `[ADDED]` `order-service/src/main/java/com/company/orderhub/service/ExpiredOrderCloser.java` (`+31/-0`)
- `[ADDED]` `sql/migration_20261206_safety_stock_order_expiry.sql` (`+13/-0`)

**测试文件：**
- `[MODIFIED]` `order-service/src/test/java/com/company/orderhub/service/OrderServiceTest.java` (`+315/-16`)
- `[ADDED]` `order-service/src/test/java/com/company/orderhub/service/ExpiredOrderCloserTest.java` (`+72/-0`)
- `[ADDED]` `order-service/src/test/java/com/company/orderhub/service/ProductServiceTest.java` (`+95/-0`)

</details>
