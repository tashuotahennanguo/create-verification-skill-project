---
name: spec-dev
description: "Java Spec 驱动编码全流程编排入口（对应 /spec-dev）。当用户提出需要按规范完成的新需求、功能改动或复杂缺陷修复时触发：先读仓库宪章与现有代码完成 1~2 轮需求澄清并输出面向人类的技术方案 design.md，待人工确认后生成 spec.md 与 tasks.md，再依次派发独立上下文的 java-coder 子 Agent 编码与只读 java-reviewer 子 Agent 评审（P0/P1 最多自动回环修复 2 轮），最终产出 cr-brief.md 辅助人工快速 CR。"
license: MIT
compatibility: opencode
metadata:
  category: spec-driven-development
---

# Java Spec 驱动编码全流程（`/spec-dev`）

本技能是面向 Java 后端团队的唯一 Spec 编码主编排器。全流程中文输出（仅保留类名、字段名、路径、SQL、命令等技术标识为英文）。

## 0. 启动初始化与车道分流

1. 读取仓库根目录 `CONSTITUTION.md`（若不存在则检查 `AGENTS.md` / `README.md` 与 `pom.xml`，提取 Java/Spring 版本、分层约定与构建命令）。
2. 为本次需求确定变更目录：`docs/specs/changes/<YYYYMMDD-kebab-slug>/`（记为 `<CHANGE_DIR>`）。
3. **快慢车道判断**（先读相关源码再判断，不凭空猜测）：
   - **Fast Lane（轻量通道）**：仅涉及单模块、无表结构/RPC 契约变更、不涉及复杂并发或状态机的小改动或简单 Bug 修复。
     - 若符合，向用户确认是否走 Fast Lane；同意后跳过完整 `design.md`，用 10 行以内摘要确认根因与改法 → 写入精简 `spec.md` 与 `tasks.md` → 直接进入阶段 3 和阶段 4。
   - **Standard Lane（标准通道，默认）**：新接口、改表、跨模块 RPC/MQ、核心业务链路或状态机改动。严格执行阶段 1 → 4。

---

## 阶段 1：需求澄清与技术方案（面向人类评审）

**目标**：在不浪费用户时间的前提下消除需求歧义，产出一份让研发/TL 5 分钟能拍板的《技术方案》。

1. **先读代码，后提问**：定位需求涉及的 Controller、Service、Mapper/XML、Entity、DTO、RPC/MQ 与数据库脚本，掌握现有调用链与同类实现。禁止询问代码里已经写明的事实。
2. **1~2 轮聚焦追问**：仅针对真正影响设计且代码中无法推导的歧义提问（业务边界、异常行为、历史数据兼容、幂等与权限策略、并发量级）。每个问题给出你的**推荐默认选项**，方便用户快速回复确认。若需求本身已无实质歧义，跳过追问直接出方案。
3. **撰写技术方案 `<CHANGE_DIR>/design.md`**：
   - 在写文件前，先读取 [`references/design-template.md`](references/design-template.md) 并完整遵循其章节结构。
   - **源头反过度设计（YAGNI）**：明确写出 `Out of Scope（明确不做什么）`；优先复用仓库既有组件、表字段与分层风格，拒绝无真实复用场景的策略模式、多余抽象层和预留扩展点。
4. **【强制人工门禁】**：向用户简要汇报 `design.md` 路径与 3~5 个最需关注的设计决策点，**立即停止并等待用户明确回复“确认/通过”**。在用户修改意见全部收敛前，严禁进入阶段 2，严禁修改任何业务源码。

**完成标准**：`<CHANGE_DIR>/design.md` 已落盘且获得用户明确放行。

---

## 阶段 2：生成执行契约（`spec.md`）与原子任务清单（`tasks.md`）

1. 读取 [`references/spec-template.md`](references/spec-template.md)，将已确认的 `design.md` 固化为 `<CHANGE_DIR>/spec.md`：
   - 精确到包路径、类名、方法签名、入参/出参 DTO 及校验注解、错误码、SQL/DDL 与**可验证的 Given-When-Then 验收标准（AC-1, AC-2...）**。
   - `spec.md` 与 `design.md` 保持单向一致，不擅自加需求。
2. 读取 [`references/tasks-template.md`](references/tasks-template.md)，生成 `<CHANGE_DIR>/tasks.md`：
   - 按 Java 依赖顺序分层拆分原子任务（如 `T1 契约/模型 → T2 数据层 → T3 核心 Service + 单测 → T4 接口层 + 校验测试`）。
   - 每条任务绑定精确涉及文件、对应 AC 编号与定向 Maven 验证命令。
3. 向用户用 3 行通报 `spec.md` 与 `tasks.md` 已生成，随即进入阶段 3（若用户在阶段 1 确认时要求先审 Spec/Task，则在此暂停一次）。

**完成标准**：`<CHANGE_DIR>/spec.md` 与 `<CHANGE_DIR>/tasks.md` 均完整落盘，且每条 AC 至少映射到一个 Task。

---

## 阶段 3：派发独立 `java-coder` Subagent 编码

**目标**：让编码 Agent 在干净上下文中严格按契约与 Ponytail 克制原则完成代码与单测，并过确定性构建门禁。

1. 调用 **`java-coder` subagent**（独立子会话），提示词中仅传递必要路径与指令，不倾倒阶段 1 的冗长闲聊：
   - 仓库与团队规范：`CONSTITUTION.md`（并自动发现仓库/受影响模块下的 `AGENTS.md`、`RULE.md`、`CLAUDE.md`、`.opencode/rules/**/*.md`）
   - 变更目录：`<CHANGE_DIR>/spec.md`、`<CHANGE_DIR>/tasks.md`
   - 要求加载 `java-spec-execution`、`java-anti-slop`、`java-unit-testing`，按 `tasks.md` 逐块实现并更新勾选状态，跑通 Maven 编译与单测门禁，最终将交付摘要写入 `<CHANGE_DIR>/impl-summary.md`。
2. 收到 `java-coder` 回报后：
   - 若其上报“Spec 与现状代码存在实质冲突（BLOCKED）”：立即向用户汇报冲突并裁决，不强行继续。
   - 核对 `<CHANGE_DIR>/impl-summary.md` 中确定性门禁（编译 + 单测）为全绿后，进入阶段 4。

**完成标准**：`tasks.md` 全部勾选、`impl-summary.md` 已落盘、确定性构建与单测门禁全绿。

---

## 阶段 4：派发独立只读 `java-reviewer` Subagent 评审与回环闭环

**目标**：在**完全隔离的新上下文**中以只读身份做 Checker → Judge 两段式审查，消除盲区并输出人类可读的 CR 导读卡。

设 `review_round = 1`，最大自动修复回环次数 `MAX_FIX_ROUNDS = 2`：

1. 启动全新的 **`java-reviewer` subagent**（只读，严禁复用 `java-coder` 上下文），传递：
   - 仓库与团队规范：`CONSTITUTION.md`（并自动扫描仓库/受影响模块下的 `AGENTS.md`、`RULE.md`、`CLAUDE.md`、`.opencode/rules/**/*.md`，按改动路径筛选适用规则做逐条台账审计）
   - 变更契约：`<CHANGE_DIR>/spec.md`、`<CHANGE_DIR>/tasks.md`、`<CHANGE_DIR>/impl-summary.md`
   - 评审轮次：`round = <review_round>`
   - 要求加载 `java-code-review-core`、`java-backend-pitfalls`、`cr-brief-generator`，完成 Checker → Judge 审查并返回：**评审结论（`PASS` / `PASS_WITH_COMMENTS` / `BLOCKED`）+ 结构化分级问题清单（P0/P1/P2）+ 完整《CR 导读卡》Markdown 正文（含团队规范合规核对表）**。
2. **根据评审结论流转**：
   - **存在 P0 或 P1 问题，且 `review_round <= MAX_FIX_ROUNDS`**：
     1. 再次派发新的 `java-coder` subagent，仅传入 `<CHANGE_DIR>/spec.md` 与本次 Reviewer 确认的 P0/P1 问题清单，要求定点修复、补齐对应单测并重跑全量 Maven 单测，同时追加记录到 `<CHANGE_DIR>/impl-summary.md`。
     2. `review_round += 1`，回到步骤 1 启动全新的 `java-reviewer` 复验。
   - **无 P0/P1 问题，或已达到 `MAX_FIX_ROUNDS` 熔断上限**：
     1. 将最终版《CR 导读卡》写入 `<CHANGE_DIR>/cr-brief.md`（若因熔断退出，必须在顶部显著标注“已达最大自动修复轮次，以下遗留问题需人工拍板”）。
     2. 结束流程。

**完成标准**：`<CHANGE_DIR>/cr-brief.md` 已落盘，且所有回环状态与未决风险透明呈现。

---

## 5. 最终交付给用户

用精炼的中文向用户汇报 4 件事：
1. **最终状态**：`PASS` / `PASS_WITH_COMMENTS` / `需人工介入（熔断）`，以及经历了多少轮评审回环；
2. **核心产出链接**：`design.md`、`spec.md`、`tasks.md`、`impl-summary.md`、**`cr-brief.md`（推荐优先阅读）**；
3. **关键提示**：`cr-brief.md` 中列出的 2~4 个最需人工肉眼核对的高风险点及遗留 P2 建议；
4. **下一步建议**：若仓库存在 `.opencode/skills/verify-*/SKILL.md`，提示用户可直接运行 `/verify <目标功能>` 做真实环境端到端接口与 DB/MQ 验证；合入后可将 `<CHANGE_DIR>` 移入 `docs/specs/archive/` 归档。
