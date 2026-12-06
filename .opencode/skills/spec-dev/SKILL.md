---
name: spec-dev
description: "Java Spec 驱动编码全流程编排入口（对应 /spec-dev）。当用户提出需要按规范完成的新需求、功能改动或复杂缺陷修复时触发：先读仓库宪章与现有代码完成 1~2 轮需求澄清并输出高可读性技术方案 design.md，待人工确认后在 ai/ 子目录生成 spec.md 与 tasks.md，再按基线锁定的 Diff 范围依次派发独立上下文的 java-coder 编码与只读 java-reviewer（AUDIT 找问题回环）；审计收敛后向用户汇报结论并询问是否需要生成 cr-review.html，用户确认后再执行 NARRATE 与确定性渲染。"
license: MIT
compatibility: opencode
metadata:
  category: spec-driven-development
---

# Java Spec 驱动编码全流程（`/spec-dev`）

本技能是面向 Java 后端团队的唯一 Spec 编码主编排器。全流程中文输出（仅保留类名、字段名、路径、SQL、命令等技术标识为英文）。

> **全流程追溯主线**：`design.md` 决策/行为变化（`D-n` / `B-n`）→ `ai/spec.md` 验收标准（`AC-n`）→ `java-coder` 代码与带 `AC-n` 标注的单测 + `ai/impl-summary.md`《实现决策日志》 → `java-reviewer` 审计收敛 →（经用户确认按需）`cr-review.html` 脚本实证核验。

## 0. 启动初始化、产物分层与车道分流

1. 读取仓库根目录 `CONSTITUTION.md`（规范自动发现规则统一以 `java-spec-execution` §1 为准，不在此处重复罗列路径）。
2. 为本次需求确定变更目录：`docs/specs/changes/<YYYYMMDD-kebab-slug>/`（记为 `<CHANGE_DIR>`），并严格执行**人机产物分层**：
   - **顶层 `<CHANGE_DIR>/`（仅放给人看的产物，最多 3 个文件）**：`design.md`、`cr-review.html`（按需）、`cr-brief.md`（按需）；
   - **子目录 `<CHANGE_DIR>/ai/`（统一存放 AI 与脚本中间文件，人日常无需关注）**：`spec.md`、`tasks.md`、`impl-summary.md`、`base.txt`、`contract-lock.json`、`diff-index.json`、`diff-index.prev.json`、`diff-index.txt`、`review-data.json`。
3. **快慢车道判断**（先读相关源码再判断，不凭空猜测）：
   - **Fast Lane（轻量通道）**：仅涉及单模块、无表结构/RPC 契约变更、不涉及复杂并发或状态机的小改动或简单 Bug 修复。
     - 若符合，向用户确认是否走 Fast Lane；同意后跳过完整 `design.md`，用 10 行以内摘要确认根因、行为变化与改法 → 写入精简 `<CHANGE_DIR>/ai/spec.md` 与 `<CHANGE_DIR>/ai/tasks.md` → 直接进入阶段 3 和阶段 4。
   - **Standard Lane（标准通道，默认）**：新接口、改表、跨模块 RPC/MQ、核心业务链路或状态机改动。严格执行阶段 1 → 4。

---

## 阶段 1：需求澄清与技术方案（面向人类 5 分钟拍板）

**目标**：在不浪费用户时间的前提下消除需求歧义，产出一份让研发/TL 5 分钟读完就能拍板的《技术方案》。

1. **先读代码，后提问**：定位需求涉及的 Controller、Service、Mapper/XML、Entity、DTO、RPC/MQ 与数据库脚本，掌握现有调用链与同类实现。禁止询问代码里已经写明的事实。
2. **1~2 轮聚焦追问**：仅针对真正影响设计且代码中无法推导的歧义提问（业务边界、异常行为、历史数据兼容、幂等与权限策略、并发量级）。每个问题给出你的**推荐默认选项**，方便用户快速回复确认。若需求本身已无实质歧义，跳过追问直接出方案。
3. **撰写高可读技术方案 `<CHANGE_DIR>/design.md`**：
   - 先读取 [`references/design-template.md`](references/design-template.md) 并严格遵循结构。
   - **可读性硬约束**：
     - **正文 ≤ 120 行**（不含折叠附录），严禁把完整 DDL、完整接口字段表、SQL 原文塞进 `design.md`（全部下沉到 `ai/spec.md`）；
     - 开头必须给 **§0 一屏结论（TL;DR）** 与 **§1 行为变化清单（Before → After，`B-1..B-k`）**，所有会影响存量用户/老数据/老调用方的变化必须置顶标明；
     - 关键取舍用 **§2 决策卡（`D-1..D-n`）** 写清「选择 / 备选及放弃原因 / 代价」；
     - 附 **1 张着色变更全景图**（绿=新增 / 黄=修改 / 灰=复用）+ **最多 1 张最复杂链路的时序图**；
     - 风险核对表只列“涉及”的维度，不涉及项合并为一行说明。
   - **源头反过度设计（YAGNI）**：明确写出 `Out of Scope`，拒绝无真实复用场景的策略模式、多余抽象层和预留扩展点。
4. **【强制人工门禁】**：直接向用户展示 `design.md` 路径，并**原样复述 §0 一屏结论与 §1 行为变化清单**（不再另写冗长总结），**立即停止并等待用户明确回复“确认/通过”**。在用户修改意见全部收敛前，严禁进入阶段 2，严禁修改任何业务源码。

**完成标准**：`<CHANGE_DIR>/design.md` 已落盘（正文 ≤ 120 行）且获得用户明确放行。

---

## 阶段 2：生成执行契约（`ai/spec.md`）与原子任务清单（`ai/tasks.md`）

1. 读取 [`references/spec-template.md`](references/spec-template.md)，将已确认的 `design.md` 固化为 `<CHANGE_DIR>/ai/spec.md`：
   - 补齐 `design.md` 中下沉的精确包路径、类名、方法签名、入参/出参 DTO 完整字段表及校验注解、错误码、完整 SQL/DDL 与**可验证的 Given-When-Then 验收标准（AC-1..N）**；
   - 每条 AC 必须标注来源决策（`D-n` / `B-n`），保持与 `design.md` 单向一致，不擅自加需求。
2. 读取 [`references/tasks-template.md`](references/tasks-template.md)，生成 `<CHANGE_DIR>/ai/tasks.md`：
   - 按 Java 依赖顺序自底向上分层拆分原子任务；若总任务 `> 5` 或跨多个微服务，划分为 `Phase 1 / Phase 2` 便于分批派发 `java-coder`。
   - 每条任务绑定精确涉及文件、对应 `D-n`/`AC-n` 与定向 Maven 验证命令。
3. 向用户用 3 行通报 `ai/spec.md` 与 `ai/tasks.md` 已生成，随即进入阶段 3（若用户在阶段 1 确认时要求先审 Spec/Task，则在此暂停一次）。

**完成标准**：`<CHANGE_DIR>/ai/spec.md` 与 `<CHANGE_DIR>/ai/tasks.md` 均完整落盘，且每条 `D-n` / `B-n` 与 `AC-n` 均有清晰映射。

---

## 阶段 3：锁定基线并派发独立 `java-coder` Subagent 编码

**目标**：先锁定本次变更的 Git 基线防止 Diff 漂移，再让编码 Agent 在干净上下文中严格按契约、故障预演、真 Red→Green 先测后写与克制原则完成实现并通过确定性门禁。

1. **锁定本次 Diff 基线与契约哈希**（主会话执行，仅首次进入阶段 3 时运行）：
   ```bash
   python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py init-base \
     --repo . \
     --out <CHANGE_DIR>/ai/base.txt
   ```
   > 脚本会同步写入 `<CHANGE_DIR>/ai/contract-lock.json` 锁定 `design.md` / `ai/spec.md` 哈希；后续所有 `index` 命令必须传入 `--base-file <CHANGE_DIR>/ai/base.txt`，即使中途存在 commit 也不会错算审阅范围，且可确定性拦截契约篡改。
2. **派发 `java-coder` subagent（`MODE: IMPLEMENT`）**（独立子会话，不倾倒阶段 1 的冗长闲聊）：
   - 若 `ai/tasks.md` 任务数 `<= 5` 且改动集中：单次派发完成全部任务（`MODE: IMPLEMENT`，`PHASE: ALL`）；
   - 若 `ai/tasks.md` 任务数 `> 5` 或跨 2+ 微服务：按 `ai/tasks.md` 的 `Phase` 分批派发多个独立 `java-coder` 子会话（每批声明 `MODE: IMPLEMENT`、`PHASE: Phase <k>` 与是否最终 Phase；`Phase >= 2` 同时传入 `<CHANGE_DIR>/ai/impl-summary.md` 承接上一批《Phase 交接备忘》与隐式决策），避免长上下文后半程退化。
   - 提示词中传递：`MODE: IMPLEMENT`（及 `PHASE` 边界）、`<CHANGE_DIR>/ai/spec.md`、`<CHANGE_DIR>/ai/tasks.md`（`<CHANGE_DIR>/design.md` 仅作只读背景按需查阅；`Phase >= 2` 附 `<CHANGE_DIR>/ai/impl-summary.md`），要求按 `java-spec-execution` 分阶段按需加载技能（先故障预演 + 真 Red→Green 写带 `@DisplayName("AC-x: ...")` 单测再实现，自检 `java-backend-pitfalls`，最终 Phase 跑通全量 `mvn test` 并保留 `target/surefire-reports/TEST-*.xml`），按 `impl-summary-template.md` 写入精简 `<CHANGE_DIR>/ai/impl-summary.md`（聚焦门禁实录、《实现决策日志》、未验证项与 Phase 交接备忘）。
3. 收到 `java-coder` 回报后：
   - 若其上报 `STATUS: BLOCKED`：立即向用户汇报冲突/熔断原因并裁决，不强行继续；
   - 若为非最终 Phase（`STATUS: PHASE <k> DONE`）：确认本 Phase 任务已勾选且 `ai/impl-summary.md` 已写入交接备忘后，派发下一 Phase；
   - 全部 Phase 完成后，核对 `ai/tasks.md` 全勾选、`<CHANGE_DIR>/ai/impl-summary.md` 中全量单测全绿且《实现决策日志》已填写后，进入阶段 4。

**完成标准**：`<CHANGE_DIR>/ai/base.txt` 已落盘、`ai/tasks.md` 全部勾选、`ai/impl-summary.md` 已落盘、确定性构建与单测门禁全绿。

---

## 阶段 4：两段式只读 `java-reviewer`（审计回环 → 询问确认 → 按需导读渲染）

**目标**：把**“找问题（AUDIT）”**与**“写导读（NARRATE）”**拆成独立步骤，避免冗长 JSON/MD 输出挤占查 Bug 注意力；**4.1 审计收敛后先向用户汇报并询问是否需要生成 `cr-review.html`**，经用户点头确认后再执行 4.2，避免不需要可视化审阅台的需求白耗时间与 Token。

设 `review_round = 1`，最大自动修复回环次数 `MAX_FIX_ROUNDS = 2`：

### 4.1 审计与自动修复回环（`MODE: AUDIT` + 按规模自适应拆分）

1. **生成确定性 Diff Hunk 索引与 0-Token 预检**（主会话执行）：
   ```bash
   # 第 1 轮：
   python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py index \
     --repo . \
     --base-file <CHANGE_DIR>/ai/base.txt \
     --out <CHANGE_DIR>/ai/diff-index.json \
     --summary <CHANGE_DIR>/ai/diff-index.txt

   # 第 2 轮及以上（先备份上一轮 diff-index.json -> diff-index.prev.json，再传入 --prev-index）：
   python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py index \
     --repo . \
     --base-file <CHANGE_DIR>/ai/base.txt \
     --prev-index <CHANGE_DIR>/ai/diff-index.prev.json \
     --out <CHANGE_DIR>/ai/diff-index.json \
     --summary <CHANGE_DIR>/ai/diff-index.txt
   ```
   > 脚本自动在 `ai/diff-index.txt` 头部产出 `# === PRECHECK ===` 确定性事实块（变更规模分级 `FULL / SPLIT / INCREMENTAL_SINGLE`、规范自动发现、Surefire XML 实测与时效校验、契约锁、红线正则预扫、测试删行监控、`AC-x`/`Fix` 单测映射），第 2 轮起自动标注 `[CHANGED_THIS_ROUND]` 增量 Hunk。
2. **按规模自适应派发全新的 `java-reviewer` subagent（`MODE: AUDIT`）**：
   读取脚本输出的 `precheck.recommendedRoundScope`（及是否 Fast Lane）路由：
   - **情形 1：大变更首轮（`round == 1`、非 Fast Lane 且 `recommendedAuditScope == SPLIT`，即 `prodFiles > 6` 或有效 Hunk `> 35` 或跨 `>= 2` 个业务服务模块 / `>= 3` 个子模块）** → **并行派发 2 个独立只读 `java-reviewer`**：
     - **视角 1（`MODE: AUDIT`, `FOCUS: CONTRACT`, `round = 1`）**：仅加载 `java-code-review-core` + `java-anti-slop`，专注 Spec/决策一致性、隐式决策与 `// shortcut:` 漏报、团队规范逐条台账、单测有效性及防测试删行削弱、去 AI 味（编号 `FC-*`）；
     - **视角 2（`MODE: AUDIT`, `FOCUS: DEFECT`, `round = 1`）**：仅加载 `java-code-review-core` + `java-backend-pitfalls`，专注 Java 后端排雷（`TX/SQL/CONC/SEC/JAVA`）、SQL/DDL 四方一致性、删除行副作用、`git grep` 影响面、故障模式与跨版本灰度兼容（编号 `FD-*`）；
     - 两个视角均传入：`<CHANGE_DIR>/ai/diff-index.txt`、`ai/base.txt`、`ai/spec.md`、`ai/tasks.md`、`ai/impl-summary.md`、`design.md`；
     - **主会话合并去重**：待两者均返回后，按 `文件:行号`（同文件 ±5 行内）合并重复问题（保留较严级别并汇总双方证据），按 `P0 → P1 → P2` 汇总；任一视角存在未决 P0/P1 则综合 `VERDICT: BLOCKED`；团队规范台账取自 `CONTRACT` 视角。
   - **情形 2：常规中小变更或 Fast Lane 首轮（`round == 1` 且 `recommendedAuditScope == FULL` 或 Fast Lane）** → **派发 1 个 `java-reviewer`（`MODE: AUDIT`, `FOCUS: ALL`, `round = 1`）**：
     - 传入 `ai/diff-index.txt`、`ai/base.txt`、`ai/spec.md`、`ai/tasks.md`、`ai/impl-summary.md`（Standard Lane 附 `design.md`，Fast Lane 省略 `design.md`）。
   - **情形 3：复审收敛轮（`round >= 2`）**：
     - 当 `recommendedRoundScope == INCREMENTAL_SINGLE`（本轮增量 Hunk `<= 15`，默认路径）：仅派发 **1 个 `java-reviewer`（`MODE: AUDIT`, `FOCUS: ALL`, `round = <review_round>`）** 走极简增量复审路径，传入 `ai/diff-index.txt`（含 `[CHANGED_THIS_ROUND]` 与 `PRECHECK`）、`ai/base.txt`、`ai/spec.md`、`ai/impl-summary.md` 与**上一轮合并后的已确认问题清单**（不重读 `design.md` 与无关规范）；
     - 若单轮修复改动极大导致 `recommendedRoundScope == SPLIT`（增量 Hunk `> 15`）：沿用情形 1 双视角并行复验（各自核销对应前序问题 + 扫描增量 Hunk）。
   - 所有 `MODE: AUDIT` 均**只返回评审结论（VERDICT/COUNTS）+ 预检核验摘要 + Judge 反向验真后的结构化问题清单（P0/P1/P2）+ 规范核对摘要（`DEFECT` 视角省略）**，本阶段严禁输出 `review-data.json` 与 `cr-brief.md`。
3. **根据审计结论流转**：
   - **存在 P0 或 P1，且 `review_round <= MAX_FIX_ROUNDS`**：
     1. 派发新的 `java-coder` subagent（**`MODE: FIX`**），仅传入 `MODE: FIX`、`<CHANGE_DIR>/ai/spec.md`、`<CHANGE_DIR>/ai/impl-summary.md` 与本轮合并后的 P0/P1 问题清单，要求走极简上下文定点修复、先红后绿补齐 `@DisplayName("Fix <编号>: ...")` 回归单测、重跑全量 `mvn test`（保留新鲜 `target/surefire-reports/TEST-*.xml`），并在 `ai/impl-summary.md` 顶部更新门禁实录、在 §4《修复前后对照表》追加本轮记录。
     2. `review_round += 1`，备份上一轮 `ai/diff-index.json` → `ai/diff-index.prev.json`，回到步骤 4.1.1（加 `--prev-index`）复验。
   - **无 P0/P1，或已达到 `MAX_FIX_ROUNDS` 熔断上限**：进入下方 **【按需渲染确认门禁】**。

### 【按需渲染确认门禁】（完成 4.1 后暂停询问用户）

在 4.1 审计回环结束后，**严禁直接启动 `MODE: NARRATE` 生成 `cr-review.html`**；主会话必须先向用户精炼汇报 4 项审计结果并询问确认：
1. **审计状态与门禁**：`PASS` / `PASS_WITH_COMMENTS` / `需人工介入（熔断）`、经历轮次、全量 `mvn test` 通过情况；
2. **未决问题摘要**：如有 P2 建议或熔断残留 P0/P1，列出精简条目（`文件:行号` + 一句话原因）；
3. **关键人工关注点**：摘录 `<CHANGE_DIR>/ai/impl-summary.md` 中最需确认的 1~3 条《实现决策日志》与未验证项；
4. **明确询问**：「是否需要继续生成交互式 CR 审阅台 `cr-review.html`（及归档用 `cr-brief.md`）？（回复**需要/生成**则继续执行 4.2；回复**不需要/跳过**则直接收尾结束）」

- 若用户确认**需要**：继续执行 **4.2 最终导读生成与确定性渲染**；
- 若用户回复**不需要/跳过**：跳过 4.2，直接进入阶段 6 做精简收尾（不再生成 `ai/review-data.json`、`cr-review.html` 与 `cr-brief.md`）。

### 4.2 最终导读生成（`MODE: NARRATE`）与确定性渲染（仅用户确认后执行）

1. **启动全新的 `java-reviewer` subagent（`MODE: NARRATE`）**，传递：
   - 模式声明：`MODE: NARRATE`；
   - 路径：`<CHANGE_DIR>/design.md`、`<CHANGE_DIR>/ai/spec.md`、`<CHANGE_DIR>/ai/impl-summary.md`、`<CHANGE_DIR>/ai/diff-index.txt`；
   - 审计输入：上述审计阶段的最终结论、未决 findings、前序回环已修复 findings（标记 `fixedInLoop: true, fixedInRound: <k>`）与规范核对台账；
   - 要求加载 `cr-brief-generator` 并严格遵循 `review-data-schema.md`（v3），**仅输出一份完整 `review-data.json`**（包含设计决策映射 `decisions`、行为变化 `behaviorChanges`、隐式决策 `implicitDecisions`、带步骤旁白与未改动上下文引用的垂直功能 `groups[].steps`、带 `symbol` 的 `impactAnalysis` 与 `failureModes`；**严禁手写 `cr-brief.md` 或 HTML**）。
2. 主会话将 `review-data.json` 写入 `<CHANGE_DIR>/ai/review-data.json`。
3. **确定性渲染 HTML + Markdown**（主会话执行）：
   ```bash
   python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py render \
     --repo . \
     --index <CHANGE_DIR>/ai/diff-index.json \
     --review <CHANGE_DIR>/ai/review-data.json \
     --out <CHANGE_DIR>/cr-review.html \
     --md <CHANGE_DIR>/cr-brief.md
   ```
   > 若存在 `<CHANGE_DIR>/ai/diff-index.prev.json`，额外传入 `--prev-index <CHANGE_DIR>/ai/diff-index.prev.json`。脚本会自动完成：100% Hunk 覆盖率校验、Java 完整方法与未改动上下文实读、`git grep` 真实调用点检索、Surefire XML 实证核验，以及 `cr-review.html` + `cr-brief.md` 双产物同步渲染。

**完成标准（当用户选择生成时）**：`<CHANGE_DIR>/ai/review-data.json`、`<CHANGE_DIR>/cr-review.html` 与 `<CHANGE_DIR>/cr-brief.md` 均已落盘，100% Hunk 覆盖率通过且无越界行号告警。

---

## 阶段 5：人工 CR 定点修订闭环（用户从 `cr-review.html` 粘贴修改指令时触发）

当用户在浏览器打开 `<CHANGE_DIR>/cr-review.html`，完成行内批注、采纳 AI 建议或对隐式决策提出改法，点击「一键复制修改指令」并粘贴回对话时：

1. 解析用户粘贴的变更目录、采纳的 AI 意见、隐式决策意见、人工行内修改意见（含精确 `文件:行号`）与全局说明。
2. 派发新的 **`java-coder` subagent（`MODE: FIX`）**，传入 `MODE: FIX`、`<CHANGE_DIR>/ai/spec.md`、`<CHANGE_DIR>/ai/impl-summary.md` 与本轮人工修改清单，按极简上下文逐条定点修改、先红后绿补齐回归单测、跑通全量 `mvn test`，并在 `ai/impl-summary.md` 顶部更新门禁实录、在 §4《修复前后对照表》追加记录。
3. 备份 `ai/diff-index.json` → `ai/diff-index.prev.json`，重新执行 4.1 复验（沿用 `<CHANGE_DIR>/ai/base.txt` 并传入 `--prev-index <CHANGE_DIR>/ai/diff-index.prev.json` 刷新索引与预检 → `AUDIT` 增量核验所有人工意见已落实）；因用户已在审阅台内交互，复验通过后直接刷新 4.2（`NARRATE` 更新 `ai/review-data.json` → 脚本重渲染新版 `cr-review.html` 与 `cr-brief.md`），无需再次询问。

---

## 6. 最终交付给用户

用精炼的中文向用户汇报：
1. **最终状态**：`PASS` / `PASS_WITH_COMMENTS` / `需人工介入（熔断）`，经历轮次与单测实测结果；
2. **产物路径**：
   - 若已执行 4.2：优先给出 **`<CHANGE_DIR>/cr-review.html`** 本地路径，提醒首页直接看「需要你决定的事」与全景调用图；同时附 `design.md` 与 `cr-brief.md` 路径（AI 中间文件统一收纳在 `<CHANGE_DIR>/ai/`）；
   - 若用户跳过 4.2：给出 `<CHANGE_DIR>/design.md` 路径（如需后续补出审阅台，随时告知即可基于 `<CHANGE_DIR>/ai/` 直接生成 4.2）；
3. **关键提示**：列出 2~4 个最需人工拍板的点（未决问题 / Coder 隐式决策 / 未实测项）；
4. **下一步建议**：若仓库存在 `.opencode/skills/verify-*/SKILL.md`，提示用户可在 CR 定稿后运行 `/verify <目标功能>` 做真实环境端到端接口与 DB/MQ 验证；PR 合并后可将 `<CHANGE_DIR>` 移入 `docs/specs/archive/` 归档。
