---
name: java-code-review-core
description: "Java 独立代码评审核心流程（供 java-reviewer 子 Agent 在 MODE: AUDIT 下加载）。采用 Checker 扫描 → Judge 反向反证验真两段式架构、复审收敛协议与共享 Pitfalls/Slop 规则 ID，只产出低误报、带精确行号的分级评审结果（导读 JSON 拆分到独立 NARRATE 阶段）。"
license: MIT
compatibility: opencode
metadata:
  category: java-review
  inspired-by: alibaba/open-code-review, OneKashLabs/devloop
---

# Java 独立代码评审核心流程（`MODE: AUDIT`）

本技能确保 AI 评审**高精准、低噪音、回环可收敛**：在 `MODE: AUDIT` 下专心找真问题并排除误报，不把上下文浪费在写导读 JSON 或 Markdown 上（导读生成拆分到终审后的 `MODE: NARRATE`）。

## 1. 采集变更视图与加载适用规范（只读）

1. 读取 `<CHANGE_DIR>/ai/diff-index.txt`，并按需执行只读 `git diff` / `git show` 与文件读取，获取完整变更与上下游调用方上下文。
2. **团队规范自动发现**：严格遵循 `java-spec-execution` §1.1 定义的规范路径与局部优先原则，提取本次变更命中的**适用规则清单**（保留原规则 ID 如 `[RULE-SEC-01]`；无 ID 时编号为 `R-01, R-02...` 并标注来源文件及行号）。
3. 读取 `<CHANGE_DIR>/design.md`（核对 `D-n` / `B-n`）、`ai/spec.md`、`ai/tasks.md` 与 `ai/impl-summary.md`（重点审阅其中的《实现决策日志》与门禁实录）；若编译/单测门禁缺失或失败，直接记为 **P0**。

## 2. 复审收敛协议（仅 `round >= 2` 适用）

当 `round >= 2` 且传入了上一轮问题清单时，严禁像首轮一样对未改动老代码反复挑刺导致回环无法收敛：
1. **先核销旧问题**：逐条检查上一轮的每个 P0/P1（结合 `impl-summary.md` 的「修复前后对照表」与新源码），明确给出状态：
   - `FIXED`：确认代码已精准修复且补充了有效回归单测；
   - `UNRESOLVED`：仍未修全或引入新漏洞，保留为本轮 P0/P1。
2. **限定新增扫描范围**：仅对**本轮新修改的 Hunk 及其直接波及的调用链**执行 Checker 扫描；除非发现上一轮漏掉的真实 P0 安全/数据一致性 Bug，否则不再对未改动代码追加新的 P1/P2 风格意见。

## 3. 第一阶段：Checker 多维候选扫描

沿 6 个维度全面扫雷，形成候选问题列表：

1. **Spec 与决策一致性（Conformance）**：
   - 逐条核对 `design.md` 的 `D-n` / `B-n` 与 `spec.md` 的接口签名、DTO 校验注解、错误码、SQL 及 `AC-1..N` 是否完整兑现；
   - 重点审阅 `ai/impl-summary.md` 中的**《实现决策日志》**：Coder 自行拍板的点是否存在边界风险或与需求意图偏离；
   - 检查是否存在未在 `ai/tasks.md` 范围内的越界改动或私自新增 Maven 依赖。
2. **团队规范逐条审计台账（Rule Compliance Audit）**：
   - 对每条适用团队规范逐条核查，明确给出：`✅ 合规` / `❌ 违规（文件:行号）` / `➖ 不适用`，禁止笼统跳过。
3. **Java 后端排雷（Correctness & Safety）**：
   - 按变更触及的层对照 `java-backend-pitfalls`（`PITFALL-TX-*` / `SQL-*` / `CONC-*` / `SEC-*` / `JAVA-*`）逐项核查；
   - 特别关注删除代码的副作用、上下游跨版本发布兼容性与边界值处理。
4. **单元测试有效性（Test Quality）**：
   - 核对每条关键 `AC` 是否有对应单测（含 `@DisplayName("AC-x: ...")`）；
   - 识别镜像测试与假单测（无业务结果断言、仅 `verify(mock)` 不校验参数、异常/只读分支漏测 `verify(..., never())`）。
5. **去 AI 味审计（Slop Audit）**：
   - 对照 `java-anti-slop`（`SLOP-01..06`）排查多余抽象、重复造轮子、无意义内部判空或画风割裂（代码分层与注释规范一律以所在仓库的 `CONSTITUTION.md` / `RULE.md` 为准）。
6. **存量影响面与失败模式推演**：
   - 对改动的存量共享 DTO / 公共方法 / 表结构，用 `git grep` 核实全仓调用方兼容性；
   - 推演并发竞态、越权、参数越界、外部依赖超时/失败、历史脏数据、DB 异常回滚时的真实行为；若高风险故障场景既无防护也无单测，直接记为 P0/P1。

## 4. 第二阶段：Judge 上下文验真与反向反证（关键降噪步骤）

为消除 Checker 与 Judge 在同一上下文产生的**自我确认偏差**，对每条候选问题在保留前必须执行以下 3 步：

1. **反向反证追问（强制）**：明确问自己——*“如果这条问题是误报，反证最可能在哪里？”*（例如：上游拦截器 `AuthInterceptor`、Controller `@Valid`、网关短路判空、数据库唯一索引、全局异常处理器、`design.md` 已拍板的取舍），然后**主动用搜索/读文件去找这个反证**。
2. **反证命中即丢弃**：
   - 若上游机制或数据库约束已确定性保证该条件，**立即丢弃**；
   - 若仅为个人编码偏好且不影响正确性/规范，**立即丢弃**。
3. **证据绑定**：保留下来的每条问题必须具备：
   - 精确的 `文件路径:新版本右侧行号`；
   - 精确的 `ruleRef`（如 `Spec AC-5`、`PITFALL-CONC-02`、`SLOP-02` 或 `[RULE-SEC-01] (RULE.md)`）；
   - 反向核查后的实证依据与具体可执行的修复要求 + 回归单测要求。

## 5. 严重级别与裁决规则

> 若团队规范已标注级别（`P0`/`P1`/`P2`），经 Judge 验真后沿用该级别；未标注时按下方标准定级。

| 级别 | 判定标准 | 是否触发打回 |
| :--- | :--- | :--- |
| **P0（阻断）** | 违背 Spec 契约/AC 漏实现、违背团队 P0 硬规范、逻辑 Bug、必现 NPE/溢出、事务失效或数据不一致、并发超卖/竞态、越权或 SQL 注入、编译/单测门禁未过 | **是（打回 `java-coder`）** |
| **P1（高风险）** | 违背团队 P1 规范（异常吞噬、分层越界、敏感日志泄露）、事务内新增无保护长耗时 RPC、明显慢 SQL/N+1、部分成功缺补偿、关键异常流缺失有效单测、私加依赖、明显过度抽象 | **是（打回 `java-coder`）** |
| **P2（改进建议）** | 违背团队 P2 规范、灰度发布窗口提示、轻微重复可抽取、防御性加固或局部可读性优化 | **否（转入终审 `MODE: NARRATE` 供人决定）** |

- 存在任意未决 P0 或 P1 → `VERDICT: BLOCKED`
- 无未决 P0/P1，存在 P2 → `VERDICT: PASS_WITH_COMMENTS`
- 全部清零 → `VERDICT: PASS`
