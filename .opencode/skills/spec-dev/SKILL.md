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

## 阶段 4：派发独立只读 `java-reviewer` Subagent 评审与渲染本地 CR 审阅台

**目标**：在**完全隔离的新上下文**中以只读身份做 Checker → Judge 两段式审查，并通过确定性 Python 脚本同时生成文本版 `cr-brief.md` 与交互式离线网页 `cr-review.html`。

设 `review_round = 1`，最大自动修复回环次数 `MAX_FIX_ROUNDS = 2`：

1. **生成确定性 Diff Hunk 索引**（主会话执行）：
   ```bash
   python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py index \
     --repo . \
     --out <CHANGE_DIR>/diff-index.json \
     --summary <CHANGE_DIR>/diff-index.txt
   ```
2. **启动全新的 `java-reviewer` subagent**（只读，严禁复用 `java-coder` 上下文），传递：
   - 仓库与团队规范：`CONSTITUTION.md`（并自动扫描仓库/受影响模块下的 `AGENTS.md`、`AGENT.md`、`RULE.md`、`CLAUDE.md`、`.opencode/rules/**/*.md`，按改动路径筛选适用规则做逐条台账审计）
   - 变更契约与 Hunk 索引：`<CHANGE_DIR>/spec.md`、`<CHANGE_DIR>/tasks.md`、`<CHANGE_DIR>/impl-summary.md`、`<CHANGE_DIR>/diff-index.txt`
   - 评审轮次：`round = <review_round>`
   - 要求加载 `java-code-review-core`、`java-backend-pitfalls`、`cr-brief-generator`，完成 Checker → Judge 审查并返回：**评审结论 + 结构化分级问题清单（P0/P1/P2）+ 完整 `review-data.json` JSON + 完整 `cr-brief.md` Markdown 正文**。
3. **根据评审结论流转**：
   - **存在 P0 或 P1 问题，且 `review_round <= MAX_FIX_ROUNDS`**：
     1. 再次派发新的 `java-coder` subagent，仅传入 `<CHANGE_DIR>/spec.md` 与本次 Reviewer 确认的 P0/P1 问题清单，要求定点修复、补齐对应单测并重跑全量 Maven 单测，同时追加记录到 `<CHANGE_DIR>/impl-summary.md`。
     2. `review_round += 1`，回到步骤 1 重新生成 `diff-index.json` 并启动全新的 `java-reviewer` 复验。
   - **无 P0/P1 问题，或已达到 `MAX_FIX_ROUNDS` 熔断上限**：
     1. 将最终版《CR 导读卡》写入 `<CHANGE_DIR>/cr-brief.md`（若因熔断退出，在顶部显著标注“已达最大自动修复轮次，以下遗留问题需人工拍板”）。
     2. 将 `review-data.json` 写入 `<CHANGE_DIR>/review-data.json`。
     3. **渲染交互式本地 HTML 审阅台**（主会话执行）：
        ```bash
        python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py render \
          --index <CHANGE_DIR>/diff-index.json \
          --review <CHANGE_DIR>/review-data.json \
          --out <CHANGE_DIR>/cr-review.html
        ```
     4. 结束本轮流程并向用户交付。

**完成标准**：`<CHANGE_DIR>/cr-brief.md`、`<CHANGE_DIR>/review-data.json` 与 `<CHANGE_DIR>/cr-review.html` 均已落盘且 100% Hunk 覆盖率校验通过。

---

## 阶段 5：人工 CR 定点修订闭环（用户从 `cr-review.html` 粘贴修改指令时触发）

当用户在浏览器打开 `<CHANGE_DIR>/cr-review.html`，完成行内批注或采纳 AI 建议，点击「一键复制修改指令」并粘贴回对话时：

1. 解析用户粘贴的变更目录、采纳的 AI 意见、人工行内修改意见（含精确 `文件:行号`）与全局说明。
2. 派发新的 **`java-coder` subagent**，仅传入 `CONSTITUTION.md`、`<CHANGE_DIR>/spec.md` 与本轮人工修改清单，要求逐条定点修改、补充回归单测、跑通 `mvn test` 并追加记录到 `<CHANGE_DIR>/impl-summary.md`。
3. 重新执行阶段 4（刷新 `diff-index.json` → 启动全新 `java-reviewer` 核验所有人工意见均已落实 → 更新 `cr-brief.md`、`review-data.json` 并重新渲染新版 `<CHANGE_DIR>/cr-review.html`）。

---

## 6. 最终交付给用户

用精炼的中文向用户汇报 4 件事：
1. **最终状态**：`PASS` / `PASS_WITH_COMMENTS` / `需人工介入（熔断）`，以及经历了多少轮评审回环；
2. **优先打开审阅台**：给出 **`<CHANGE_DIR>/cr-review.html`** 的本地路径，提醒用户直接在浏览器打开即可按分组看 Diff、点击行首 `+` 提修改意见并「一键复制修改指令」发回继续迭代；同时附 `design.md`、`spec.md`、`tasks.md`、`impl-summary.md`、`cr-brief.md` 路径；
3. **关键提示**：列出 2~4 个最需人工肉眼核对的高风险点与团队规范核对摘要；
4. **下一步建议**：若仓库存在 `.opencode/skills/verify-*/SKILL.md`，提示用户可在 CR 定稿后运行 `/verify <目标功能>` 做真实环境端到端接口与 DB/MQ 验证；PR 合并后可将 `<CHANGE_DIR>` 移入 `docs/specs/archive/` 归档。
