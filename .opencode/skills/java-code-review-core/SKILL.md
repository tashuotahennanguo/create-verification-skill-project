---
name: java-code-review-core
description: "Java 独立代码评审核心流程（供 java-reviewer 子 Agent 在 MODE: AUDIT 下加载）。承接 reviewdeck_local.py index 的确定性预检（Surefire 时效/契约锁/红线正则/测试删行监控/规模分级），支持按规模自适应的正交视角（FOCUS: ALL | CONTRACT | DEFECT）、Checker 扫描 → Judge 反向反证验真、以及 round >= 2 极简增量复审收敛协议。"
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
   - **`SurefireGate`**：若为 `MISSING`（无 XML 报告）、`FAILED`（存在失败/错误/跳过用例）或 `STALE`（有源码/测试文件的修改时间晚于最后一次 Surefire XML，说明改完代码未重跑全量测试），直接记 **P0**；
   - **`ContractLock`**：若为 `TAMPERED`（`design.md`、`ai/spec.md` 或 `ai/base.txt` 自阶段 3 锁定后被改动），直接记 **P0**；
   - **`PomModified`**：若 `YES`，核对是否经 `ai/spec.md` 明确批准，未经批准记 **P1**；
   - **`RedlineHits`**：脚本通过内置硬红线与 `RULE.md` / `.opencode/rules/**/*.md` 中声明的 `机检正则` 扫出的命中项，必须逐条核验源码（确认非误匹配后沿用其级别）；
   - **`TestDeletionWatch`**：测试文件删除行（`-`）涉及断言、`verify`/`never` 或 `@Test` 的清单，必须逐条核查是否削弱旧测试；
   - **`ShortcutMarkers`**：源码新增的 `// shortcut:` 标记列表，须核对是否已如实写入 `ai/impl-summary.md`；
   - **`AcDisplayNameCoverage` / `FixRegressionTests`**：脚本自动扫描出的 `@DisplayName("AC-x: ...")` 与 `@DisplayName("Fix <编号>: ...")` 实测覆盖表。
2. **加载适用团队规范（自洽发现，不跨载 `java-spec-execution`）**：
   - 直接按 `PRECHECK` 提供的 `RuleFiles (local-first)` 顺序读取规范文件（越靠近改动目录的局部规范优先级越高）；
   - 若 `PRECHECK` 未提供该项，兜底扫描仓库根目录及受影响子模块的 `CONSTITUTION.md`、`AGENTS.md`、`AGENT.md`/`agent.md`、`RULE.md`、`CLAUDE.md` 与 `.opencode/rules/**/*.md`；
   - 提取本次变更命中的**适用规则清单**（保留原规则 ID 如 `[RULE-SEC-01]`；无 ID 时编号为 `R-01, R-02...` 并标注来源文件及行号）。`FOCUS: DEFECT` 仅在判断业务安全/事务红线时按需参考，不产出完整规范台账。
3. **采集契约与源码视图**：
   - 读取 `<CHANGE_DIR>/ai/spec.md`、`ai/tasks.md`、`ai/impl-summary.md`（重点审阅《实现决策日志》与门禁实录）；Standard Lane 存在 `<CHANGE_DIR>/design.md` 时一并读取核对 `D-n`/`B-n`（Fast Lane 无 `design.md` 时以 `ai/spec.md` 为唯一契约）；
   - 优先使用内置只读文件工具读取完整源码与 `[ADDED]` 新增文件；运行 `git diff` 时必须使用 `<CHANGE_DIR>/ai/base.txt` 中的基线 SHA（`git diff <base-sha>`），结合 `git grep` 核查上下游调用方。

## 2. 复审收敛协议与极简增量路径（仅 `round >= 2` 适用）

当 `round >= 2` 且传入了上一轮问题清单时，严禁重读全仓对未改动老代码反复挑刺导致回环无法收敛：
1. **极简上下文路径**：仅读取 `ai/diff-index.txt`（重点看 `PRECHECK` 与带 **`[CHANGED_THIS_ROUND]`** 标记的增量 Hunk）、上一轮问题清单、`ai/impl-summary.md`（门禁实录与 §4《修复前后对照表》），以及旧问题和增量 Hunk 指向的源码、测试与 `ai/spec.md` 相关条款；**不重读 `design.md` 与无关模块规范**。
2. **先核销旧问题**：逐条核对上一轮每个 P0/P1，明确给出状态：
   - `FIXED`：确认源码已精准修复，已补充 `@DisplayName("Fix <编号>: ...")` 回归单测且 `PRECHECK` 的 `SurefireGate` 为 `FRESH_PASS`（且对应测试在 `FixRegressionTests` / Surefire 中实测通过）；
   - `UNRESOLVED`：仍未修全、缺有效回归单测或引入新漏洞，保留为本轮 P0/P1。
3. **限定新增扫描范围**：仅对标记为 **`[CHANGED_THIS_ROUND]`** 的 Hunk 及其直接波及的调用链执行 Checker 扫描（并复核 `PRECHECK` 中新增的 `RedlineHits` 与 `TestDeletionWatch`）；除非发现上一轮漏掉的真实 P0 安全/数据一致性 Bug，否则不再对未改动代码追加新的 P1/P2 意见。

## 3. 第一阶段：Checker 多维候选扫描（按 `FOCUS` 正交分工）

根据传入的 `FOCUS` 决定执行维度与问题编号前缀（未传时默认 `FOCUS: ALL`）：

| `FOCUS` | 适用场景 | 执行的 Checker 维度 | 问题编号前缀 | 是否输出规范台账 |
| :--- | :--- | :--- | :--- | :--- |
| **`ALL`** | 中小变更 / Fast Lane / `round >= 2` 复审 | 全部 6 维（① ② ③ ④ ⑤ ⑥） | `F-1, F-2...` | 是 |
| **`CONTRACT`** | 大变更并行视角 1（契约、规范与测试） | 仅 **① ② ④ ⑤**（跳过 ③ ⑥） | `FC-1, FC-2...` | 是 |
| **`DEFECT`** | 大变更并行视角 2（缺陷、安全、并发与影响面） | 仅 **③ ⑥**（跳过 ① ② ④ ⑤） | `FD-1, FD-2...` | 否 |

6 个扫描维度定义如下：

1. **① Spec 与决策一致性 & 隐式决策透明化（Conformance）**：
   - 逐条核对 `design.md`（如有）的 `D-n` / `B-n` 与 `ai/spec.md` 的接口签名、DTO 校验注解、错误码、SQL 及 `AC-1..N` 是否完整兑现；
   - **隐式决策双向核查**：既审阅 `ai/impl-summary.md`《实现决策日志》里的拍板是否偏离需求或引入边界风险，也反向核对实际 Diff——凡 `ai/spec.md` 未写死而代码中自行拍板的边界策略/补偿逻辑/空值语义，以及 `PRECHECK` 列出的 `// shortcut:` 标记，若漏写进《实现决策日志》须指出补全；
   - 检查是否存在未在 `ai/tasks.md` 范围内的越界改动或未经批准的 `pom.xml` 依赖变更。
2. **② 团队规范逐条审计台账（Rule Compliance Audit）**：
   - 对命中的每条适用团队规范逐条核查（优先核实 `PRECHECK` 的 `RedlineHits`），明确给出：`✅ 合规` / `❌ 违规（文件:行号）` / `➖ 不适用`，禁止笼统跳过。
3. **③ Java 后端深度排雷与 SQL 四方一致性（Correctness & Safety）**：
   - 按变更触及的层对照 `java-backend-pitfalls`（`PITFALL-TX-*` / `SQL-*` / `CONC-*` / `SEC-*` / `JAVA-*`）逐项核查，重点覆盖第三方依赖超时/隔离与弱依赖降级（`PITFALL-CONC-05`）、批量无界与有界隔离线程池（`PITFALL-JAVA-04`）；
   - **SQL / DDL 四方一致性**：凡涉及表结构或 SQL 变更，交叉核对 **Entity 字段 ↔ Mapper XML/注解 SQL ↔ `sql/init.sql` ↔ `sql/migration_*.sql`** 四方列名、类型、索引与默认值完全一致。
4. **④ 单元测试有效性与防造假审计（Test Quality & Integrity）**：
   - 结合 `PRECHECK` 的 `AcDisplayNameCoverage` 核对每条关键 `AC` 是否有对应单测（含 `@DisplayName("AC-x: ...")`）；
   - **防测试削弱/造假**：逐条核查 `PRECHECK` 的 `TestDeletionWatch` 及测试文件 `-` 删除行，严查通过放宽断言、删除 `verify(..., never())` 或加 `@Disabled`/`@Ignore` 凑绿（仅当旧夹具与新 Spec 明确冲突且在 `impl-summary.md` 说明时才允许调整）；
   - 识别镜像测试与假单测（无业务结果断言、仅 `verify(mock)` 不校验参数、异常/只读分支漏测 `verify(..., never())`）。
5. **⑤ 去 AI 味审计（Slop Audit）**：
   - 对照 `java-anti-slop`（`SLOP-01..06`）排查多余抽象、重复造轮子、无意义内部判空或画风割裂（代码分层与注释规范一律以所在仓库的 `CONSTITUTION.md` / `RULE.md` 为准）。
6. **⑥ 删除行副作用、存量影响面与失败模式推演（Blast Radius & Failure Modes）**：
   - 专门审查生产代码 `-` 删除行是否隐性破坏既有校验、状态流转或异常契约；
   - 对改动的存量共享 DTO / 公共方法 / 表结构，用 `git grep` 核实全仓调用方兼容性与**跨版本灰度发布窗口兼容性**（及迁移脚本幂等性）；
   - 推演并发竞态、越权、参数越界、外部/第三方依赖超时或弱依赖故障、历史脏数据、DB 异常回滚时的真实行为；若高风险故障场景既无防护也无单测，直接记为 P0/P1。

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
   - 反向核查后的实证依据与具体可执行的修复要求 + 回归单测要求。

## 5. 严重级别与裁决规则

> 若团队规范已标注级别（`P0`/`P1`/`P2`），经 Judge 验真后沿用该级别；未标注时按下方标准定级。

| 级别 | 判定标准 | 是否触发打回 |
| :--- | :--- | :--- |
| **P0（阻断）** | 违背 Spec 契约/AC 漏实现、违背团队 P0 硬规范、逻辑 Bug、必现 NPE/溢出、事务失效或数据不一致、并发超卖/竞态、越权或 SQL 注入、`ContractLock` 契约被篡改、Surefire 报告缺失/失败/过期（`STALE`）、删减断言或 `@Disabled` 削弱测试凑绿 | **是（打回 `java-coder`）** |
| **P1（高风险）** | 违背团队 P1 规范（异常吞噬、分层越界、敏感日志泄露）、SQL/DDL 四方不一致、事务内新增无保护长耗时 RPC、第三方弱依赖缺超时/降级拖垮主流程、无界批量或无界线程池、明显慢 SQL/N+1、部分成功缺补偿、关键异常流缺失有效单测、漏报关键隐式决策或 `// shortcut:`、私加依赖、明显过度抽象 | **是（打回 `java-coder`）** |
| **P2（改进建议）** | 违背团队 P2 规范、灰度发布窗口提示、轻微重复可抽取、防御性加固或局部可读性优化 | **否（转入终审 `MODE: NARRATE` 供人决定）** |

- 存在任意未决 P0 或 P1 → `VERDICT: BLOCKED`
- 无未决 P0/P1，存在 P2 → `VERDICT: PASS_WITH_COMMENTS`
- 全部清零 → `VERDICT: PASS`
