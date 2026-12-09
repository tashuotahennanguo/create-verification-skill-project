---
name: java-code-review-core
description: "Java 独立代码评审核心流程（供 java-reviewer 子 Agent 在 MODE: AUDIT 下加载）。承接 reviewdeck_local.py index 的确定性预检（Surefire 存量测试时效/红线正则/存量测试删行监控/规模分级），支持按规模自适应的正交视角（FOCUS: ALL | CONTRACT | DEFECT）、Checker 扫描 → Judge 反向反证验真、以及 round >= 2 极简增量复审收敛协议。"
license: MIT
compatibility: opencode
metadata:
  category: java-review
  inspired-by: alibaba/open-code-review, OneKashLabs/devloop
---

# Java 独立代码评审核心流程（`MODE: AUDIT`）

本技能确保 AI 评审**高精准、低噪音、回环可收敛**：在 `MODE: AUDIT` 下先承接确定性脚本预检事实，再按 `FOCUS`（`ALL` / `CONTRACT` / `DEFECT`）聚焦审阅，不把上下文浪费在写导读 JSON 或 Markdown 上（导读生成拆分到终审后的 `MODE: NARRATE`）。

## 1. 承接确定性预检与采集变更视图（只读）

1. **优先读取 `<CHANGE_DIR>/ai/diff-index.txt` 顶部的 `# === PRECHECK ===` 确定性事实块**（绝不盲信 `ai/impl-summary.md` 口头汇报）：
   - **`ContractLock`（契约防篡改锁）**：若为 `TAMPERED`，说明编码期擅自修改了 `design.md` / `ai/spec.md` / `ai/base.txt`，直接记 **P0**；
   - **`SurefireGate`（定向存量测试门禁，不要求全量 `mvn test`）**：若为 `FAILED`（存在失败/错误/跳过用例），直接记 **P0**；因编码门禁不再跑全量 `mvn test`，`MISSING` 或 `STALE` **不得判为 P0/P1**，只需对照 `ai/impl-summary.md` 确认已完成受影响模块 `test-compile` 且直接关联的存量测试类（如有）已定向通过；
   - **`PomModified`**：若 `YES`，核对是否经 `ai/spec.md` 明确批准，未经批准记 **P1**；
   - **`RedlineHits`**：脚本通过内置硬红线与 `RULE.md` / `.opencode/rules/**/*.md` 中声明的 `机检正则` 扫出的命中项，必须逐条核验源码（确认非误匹配后沿用其级别）；
   - **`TestDeletionWatch`**：存量测试文件删除行（`-`）涉及断言、`verify`/`never` 或 `@Test` 的清单，必须逐条核查是否削弱旧测试；
   - **`ShortcutMarkers`**：源码新增的 `// shortcut:` 标记列表，须核对是否已如实写入 `ai/impl-summary.md`。
2. **加载适用团队规范（自洽发现，不跨载 `java-spec-execution`）**：
   - 直接按 `PRECHECK` 提供的 `RuleFiles (local-first)` 顺序读取规范文件（越靠近改动目录的局部规范优先级越高）；
   - 若 `PRECHECK` 未提供该项，兜底扫描仓库根目录及受影响子模块的 `CONSTITUTION.md`、`AGENTS.md`、`AGENT.md`/`agent.md`、`RULE.md`、`CLAUDE.md` 与 `.opencode/rules/**/*.md`；
   - 提取本次变更命中的**适用规则清单**（保留原规则 ID 如 `[RULE-SEC-01]`；无 ID 时编号为 `R-01, R-02...` 并标注来源文件及行号）。`FOCUS: DEFECT` 仅在判断业务安全/事务红线时按需参考，不产出完整规范台账。
3. **采集契约与源码视图**：
   - 读取 `<CHANGE_DIR>/ai/spec.md`、`ai/tasks.md`、`ai/impl-summary.md`（重点审阅《实现决策日志》与门禁实录）；Standard Lane 存在 `<CHANGE_DIR>/design.md` 时一并读取核对 `D-n`/`B-n`/`AC-n`（Fast Lane 无 `design.md` 时以 `ai/spec.md` 为唯一契约）；
   - 优先使用内置只读文件工具读取完整源码与 `[ADDED]` 新增文件；运行 `git diff` 默认使用 `git diff HEAD`（若 `diff-index.txt` 头部显式指定了自定义 `base=<sha>` 则以该 SHA 为准），结合 `git grep` 核查上下游调用方。

## 2. 复审收敛协议与极简增量路径（仅 `round >= 2` 适用）

当 `round >= 2` 且传入了上一轮问题清单时，严禁重读全仓对未改动老代码反复挑刺导致回环无法收敛：
1. **极简上下文路径**：仅读取 `ai/diff-index.txt`（重点看 `PRECHECK` 与带 **`[CHANGED_THIS_ROUND]`** 标记的增量 Hunk）、上一轮问题清单、`ai/impl-summary.md`（门禁实录与 §4《修复前后对照表》），以及旧问题和增量 Hunk 指向的源码与 `ai/spec.md` 相关条款；**不重读 `design.md` 与无关模块规范**。
2. **先核销旧问题**：逐条核对上一轮每个 P0/P1，明确给出状态：
   - `FIXED`：确认生产源码已精准修复且未引入新缺陷、`ai/impl-summary.md` 记录已通过受影响模块编译与定向存量测试（如有），且 `PRECHECK` 的 `SurefireGate` 不为 `FAILED`（**不要求新增 Fix 回归单测，也不要求全量 `mvn test`**）；
   - `UNRESOLVED`：仍未修全、未重跑存量测试或引入新漏洞，保留为本轮 P0/P1。
3. **限定新增扫描范围**：仅对标记为 **`[CHANGED_THIS_ROUND]`** 的 Hunk 及其直接波及的调用链执行 Checker 扫描（并复核 `PRECHECK` 中新增的 `RedlineHits` 与 `TestDeletionWatch`）；除非发现上一轮漏掉的真实 P0 安全/数据一致性 Bug，否则不再对未改动代码追加新的 P1/P2 意见。

## 3. 第一阶段：Checker 多维候选扫描（按 `FOCUS` 正交分工）

根据传入的 `FOCUS` 决定执行维度与问题编号前缀（未传时默认 `FOCUS: ALL`）：

| `FOCUS` | 适用场景 | 执行的 Checker 维度 | 问题编号前缀 | 是否输出 AC 核验表与规范摘要 |
| :--- | :--- | :--- | :--- | :--- |
| **`ALL`** | 中小变更 / Fast Lane / `round >= 2` 复审 | 全部 6 维（① ② ③ ④ ⑤ ⑥） | `F-1, F-2...` | 是 |
| **`CONTRACT`** | 大变更并行视角 1（AC 兑现、规范与存量测试保护） | 仅 **① ② ④ ⑤**（跳过 ③ ⑥） | `FC-1, FC-2...` | 是 |
| **`DEFECT`** | 大变更并行视角 2（缺陷、安全、并发与影响面） | 仅 **③ ⑥**（跳过 ① ② ④ ⑤） | `FD-1, FD-2...` | 否 |

6 个扫描维度定义如下：

1. **① `AC-1..N` 逐条兑现核验与契约一致性（Conformance，最高优先级）**：
   - 以 `design.md` §2（如有）及 `ai/spec.md` §3 增量的 **`AC-1..N`** 为核心基准，先看 `ai/impl-summary.md` §0《AC 落地对照表》定位源码行号，再**逐条实读生产源码验证**：每条 AC 的正常路径、权限/状态拦截、无副作用前置校验与故障降级补偿是否真实兑现，在输出 JSON 的 `acVerification` 中逐条填报 `AUDIT_PASS`（脚本将渲染为 `🔎 审计符合（未实跑）`）或 `FAIL`（缺漏或偏离直接记 **P0**）；
   - 核对接口签名、DTO 校验注解、错误码、SQL 及 `D-n` / `B-n` 是否完整落实；
   - **隐式决策核查**：审阅 `ai/impl-summary.md` §1《实现决策日志》并反向扫描实际 Diff 中未写死的边界拍板与 `// shortcut:`——若拍板本身引发正确性/契约风险按缺陷定级；若逻辑本身合理但仅漏写进交接单，记为 **P2** 直接提示给人类确认（不触发打回）；
   - 检查是否存在未在 `ai/tasks.md` 范围内的越界改动、未经批准的 `pom.xml` 依赖变更，或编码期篡改 `design.md`/`ai/spec.md`。
2. **② 团队规范异常优先核查（Rule Compliance — Exception-Only）**：
   - 逐条对照命中的适用团队规范与 `PRECHECK` 的 `RedlineHits` 核查源码，但 **`AUDIT` 输出实行异常优先**：仅输出 `❌ 违规（文件:行号 + 规则 ID）`，全部合规时用一行收口（`团队规范：全通过（已核对 <RuleFiles>）`），不再在 `AUDIT` 阶段刷屏输出大量 `✅/➖` 行（完整底账留待 `MODE: NARRATE` 按需生成）。
3. **③ Java 后端深度排雷与 SQL 四方一致性（Correctness & Safety）**：
   - 按变更触及的层对照 `java-backend-pitfalls`（`PITFALL-TX-*` / `SQL-*` / `CONC-*` / `SEC-*` / `JAVA-*`）逐项核查，重点覆盖第三方依赖超时/隔离与弱依赖降级（`PITFALL-CONC-05`）、批量无界与有界隔离线程池（`PITFALL-JAVA-04`）；
   - **SQL / DDL 四方一致性**：凡涉及表结构或 SQL 变更，交叉核对 **Entity 字段 ↔ Mapper XML/注解 SQL ↔ `sql/init.sql` ↔ `sql/migration_*.sql`** 四方列名、类型、索引与默认值完全一致。
4. **④ 存量测试保护与防削弱审计（Existing Test Integrity）**：
   - **不要求新增任何单元测试**：严禁因“未新增 AC 单测 / 未补 Fix 回归单测 / 缺 `@DisplayName`”报出 P0/P1（也无需作为 P2 噪音反复提示）；
   - **防存量测试削弱/造假**：逐条核查 `PRECHECK` 的 `TestDeletionWatch` 及测试文件 `-` 删除行，严查通过放宽断言、删除 `verify(..., never())` 或加 `@Disabled`/`@Ignore` 凑绿（仅当改动老方法签名导致存量单测编译失败且在 `impl-summary.md` 说明时，才允许最小适配）；
   - 若 `java-coder` 违反约定新建了测试文件，记 P2 提醒清理。
5. **⑤ 去 AI 味审计（Slop Audit）**：
   - 对照 `java-anti-slop`（`SLOP-01..06`）排查多余抽象、重复造轮子、无意义内部判空或画风割裂（代码分层与注释规范一律以所在仓库的 `CONSTITUTION.md` / `RULE.md` 为准）。
6. **⑥ 删除行副作用、存量影响面与失败模式推演（Blast Radius & Failure Modes）**：
   - 专门审查生产代码 `-` 删除行是否隐性破坏既有校验、状态流转或异常契约；
   - 对改动的存量共享 DTO / 公共方法 / 表结构，用 `git grep` 核实全仓调用方兼容性与**跨版本灰度发布窗口兼容性**（及迁移脚本幂等性）；
   - 推演并发竞态、越权、参数越界、外部/第三方依赖超时或弱依赖故障、历史脏数据、DB 异常回滚时的真实行为；若高风险故障场景在生产代码中缺乏防护，直接记为 P0/P1。

## 4. 第二阶段：Judge 上下文验真与反向反证（关键降噪步骤）

为消除 Checker 与 Judge 在同一上下文产生的**自我确认偏差**，对每条候选问题在保留前必须执行以下 3 步：

1. **反向反证追问（强制）**：明确问自己——*“如果这条问题是误报，反证最可能在哪里？”*（例如：同进程上游拦截器 `AuthInterceptor`、Controller `@Valid`、同服务上游方法已校验的非空内部调用、数据库唯一索引、全局异常处理器、`design.md` 已拍板的取舍），然后**主动用搜索/读文件去找这个反证**。
   - **信任边界例外铁律（对齐 `java-anti-slop` `SLOP-04`）**：Controller 入参、**跨微服务内部 RPC Controller / 供远程调用的公共 Service 入口**、外部 RPC 响应、MQ 消费体与数据库历史可空列属于信任边界——**严禁**仅因“上游调用方或网关当前已短路判空”就把入口缺失校验当作误报丢弃。
2. **反证命中即丢弃**：
   - 若上述合法上游机制或数据库约束已确定性保证该条件，**立即丢弃**；
   - 若仅为个人编码偏好且不影响正确性/规范，**立即丢弃**。
3. **证据绑定**：保留下来的每条问题必须具备：
   - 精确的 `文件路径:新版本右侧行号`；
   - 精确的 `ruleRef`（如 `Spec AC-5`、`PITFALL-CONC-02`、`SLOP-02`、`TEST-INTEGRITY` 或 `[RULE-SEC-01] (RULE.md)`）；
   - 反向核查后的实证依据与具体可执行的修复要求。

## 5. 严重级别与裁决规则（收紧 P1，严控无效打回）

> 若团队规范已标注级别（`P0`/`P1`/`P2`），经 Judge 验真后沿用该级别；未标注时严格按下方标准定级。
>
> **打回克制铁律**：每次打回都会触发一轮新的 `java-coder` + 索引 + `java-reviewer` 完整开销。**凡是“不改也不会导致线上故障/数据错乱/安全越权、不违背 `design.md` 明确契约、不违背仓库硬性 P0/P1 红线”的改进建议，一律定级 P2 直接交给人类决定，严禁拔高为 P1 触发不必要的 Fix 回环。**

| 级别 | 判定标准 | 是否触发打回 |
| :--- | :--- | :--- |
| **P0（阻断）** | 违背 Spec 契约/已确认 `AC` 漏实现或行为偏离、违背团队 P0 硬规范、逻辑 Bug、必现 NPE/溢出、事务失效或数据不一致、并发超卖/竞态、越权或 SQL 注入、编码期篡改 `design.md`/`ai/spec.md`、编译未通过或定向存量测试失败（`SurefireGate: FAILED`）、删减断言或 `@Disabled` 削弱存量测试凑绿 | **是（打回 `java-coder`）** |
| **P1（高风险 — 仅限真实生产/契约硬伤）** | 违背仓库显式 P1 硬规范（异常吞噬返回 `null`、分层越界、敏感日志泄露）、SQL/DDL 四方不一致、事务内新增无保护长耗时 RPC、第三方弱依赖缺超时/降级会拖垮主流程、无界批量或无界线程池导致 OOM 风险、明显慢 SQL/N+1、部分成功缺补偿导致数据脏态、未经批准修改 `pom.xml` 新增依赖 | **是（打回 `java-coder`）** |
| **P2（改进建议 — 绝不打回）** | 锦上添花的防御性判空/加固（非必现 NPE 且非信任边界漏洞）、轻微过度抽象或局部重复可抽取、隐式决策或 `// shortcut:` 漏记入 `impl-summary.md`（代码本身无 Bug，由 Reviewer 直接提示人确认即可）、擅自新建冗余测试文件、违背 P2 规范、灰度发布窗口提示、命名/日志格式/可读性优化 | **否（直接汇报人类 / 转入按需 `NARRATE` 供人决定）** |

- 存在任意未决 P0 或 P1 → `VERDICT: BLOCKED`
- 无未决 P0/P1，存在 P2 → `VERDICT: PASS_WITH_COMMENTS`
- 全部清零 → `VERDICT: PASS`
