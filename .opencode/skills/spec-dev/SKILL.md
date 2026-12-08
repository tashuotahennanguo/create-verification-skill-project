---
name: spec-dev
description: "Java Spec 驱动编码全流程编排入口（对应 /spec-dev）。当用户提出需要按规范完成的新需求、功能改动或复杂缺陷修复时触发：先读仓库宪章与现有代码完成 1~2 轮需求澄清并输出含核心验证用例的技术方案 design.md，待人工确认后在 ai/ 子目录生成 spec.md 与扁平 tasks.md，再派发独立上下文的 java-coder（仅写生产代码、不新增单测、整批统一编译 1 次）与只读 java-reviewer（AUDIT 逐条核验 AC 并收敛）；审计收敛后直接生成 1 分钟可读完的验收评审单 cr-review.md（HTML 可视化审阅台已独立至 /cr-html 按需调用）。"
license: MIT
compatibility: opencode
metadata:
  category: spec-driven-development
---

# Java Spec 驱动编码全流程（`/spec-dev`）

本技能是面向 Java 后端团队的唯一 Spec 编码主编排器。全流程中文输出（仅保留类名、字段名、路径、SQL、命令等技术标识为英文）。

> **全流程追溯主线**：`design.md` 决策/行为变化/核心验证用例（`D-n` / `B-n` / `AC-n`，人工前置拍板）→ `ai/spec.md`（含源码行号锚点与调用方）→ `java-coder` 生产代码实现（不新增测试，整批统一编译 1 次）+ `ai/impl-summary.md`（§0 AC 落地对照表 + §1 实现决策日志） → `java-reviewer` 审计收敛（逐条核验 `AC-1..N`）→ **`<CHANGE_DIR>/cr-review.md`**（1 分钟验收与提交评审单）。

## 0. 启动初始化、产物分层与车道分流

1. 读取仓库根目录 `CONSTITUTION.md`（规范自动发现规则统一以 `java-spec-execution` §1 为准，不在此处重复罗列路径）。
2. 为本次需求确定变更目录：`docs/specs/changes/<YYYYMMDD-kebab-slug>/`（记为 `<CHANGE_DIR>`），并严格执行**人机产物分层**：
   - **顶层 `<CHANGE_DIR>/`（仅放给人看的产物，固定 2 个文件）**：`design.md`（编码前拍板）、`cr-review.md`（编码后验收与提交判断）；
   - **子目录 `<CHANGE_DIR>/ai/`（统一存放 AI 与脚本中间文件，人日常无需关注）**：`spec.md`、`tasks.md`、`impl-summary.md`、`diff-index.json`、`diff-index.prev.json`、`diff-index.txt`。
3. **快慢车道判断**（先读相关源码再判断，不凭空猜测）：
   - **Fast Lane（轻量通道）**：仅涉及单模块、无表结构/RPC 契约变更、不涉及复杂并发或状态机的小改动或简单 Bug 修复。
     - 若符合，向用户确认是否走 Fast Lane；同意后跳过完整 `design.md`，用 10 行以内摘要确认根因、行为变化、核心验证场景与改法 → 写入精简 `<CHANGE_DIR>/ai/spec.md` 与 `<CHANGE_DIR>/ai/tasks.md` → 直接进入阶段 3 和阶段 4。
   - **Standard Lane（标准通道，默认）**：新接口、改表、跨模块 RPC/MQ、核心业务链路或状态机改动。严格执行阶段 1 → 4。

---

## 阶段 1：需求澄清与技术方案（面向人类 3~5 分钟拍板）

**目标**：在不浪费用户时间的前提下消除需求歧义，产出一份让研发/TL 3~5 分钟读完就能拍板的《技术方案》（置顶只放需要人确认的存量变化与核心验证用例）。

1. **先读代码，后提问**：定位需求涉及的 Controller、Service、Mapper/XML、Entity、DTO、RPC/MQ 与数据库脚本，掌握现有调用链与同类实现。禁止询问代码里已经写明的事实。
2. **1~2 轮聚焦追问**：仅针对真正影响设计且代码中无法推导的歧义提问（业务边界、异常行为、历史数据兼容、幂等与权限策略、并发量级）。每个问题给出你的**推荐默认选项**，方便用户快速回复确认。若需求本身已无实质歧义，跳过追问直接出方案。
3. **撰写高可读技术方案 `<CHANGE_DIR>/design.md`**：
   - 先读取 [`references/design-template.md`](references/design-template.md) 并严格遵循结构。
   - **可读性硬约束**：
     - **正文建议 ≤ 160 行**（不含文末折叠区；**信息完整优先，绝不为了机械压字数省略关键边界、存量影响面或调用点**），严禁把完整 DDL、完整接口字段表、SQL 原文塞进 `design.md`（全部下沉到 `ai/spec.md`）；
     - **置顶只放需要人确认的事**：开头依次给出 **§0 一屏结论（TL;DR）**、**§1 行为变化清单（Before → After，`B-1..B-k`）**、**§2 核心验证用例与边界确认（`AC-1..N`）**（把原编码期的 Red→Green 用例与故障预演前置到此处，紧凑覆盖**正常主路径、权限与状态拦截含无副作用、边界与输入校验、并发/故障降级与补偿** 4 类关键场景，仅写本次真正涉及的）与 **§3 存量代码影响面与调用点分析**（必须经源码检索实查本次修改的既有方法/共享 DTO/SQL/表在全仓的真实 `文件:行号` 调用点，写清对存量业务的实际影响与兼容应对）；
     - 附 **1 张着色变更全景图**（绿=新增 / 黄=修改 / 灰=复用）+ **最多 1 张最复杂链路的时序图**；
     - 风险核对表只列“涉及”的维度，不涉及项合并为一行说明；
     - 已对齐或默认推荐的技术选型决策卡（`D-1..D-n`，写清「选择 / 备选及放弃原因 / 代价」）默认收进文末 `<details>` 折叠区供按需展开与下游追溯（若存在尚未敲定的重大技术分歧，须在 §0 中明确点名提示）。
   - **源头反过度设计（YAGNI）**：明确写出 `Out of Scope`，拒绝无真实复用场景的策略模式、多余抽象层和预留扩展点。
4. **【强制人工门禁】**：直接向用户展示 `design.md` 路径，并**原样复述 §0 一屏结论、§1 行为变化清单、§2 核心验证用例清单与 §3 存量影响面摘要**（不再另写冗长总结），**立即停止并等待用户明确回复“确认/通过”**。在用户修改意见全部收敛前，严禁进入阶段 2，严禁修改任何业务源码。

**完成标准**：`<CHANGE_DIR>/design.md` 已落盘（含 `AC-1..N` 验证用例与实查的存量影响面/调用点）且获得用户明确放行。

---

## 阶段 2：生成执行契约（`ai/spec.md`）与任务清单（`ai/tasks.md`）

1. 读取 [`references/spec-template.md`](references/spec-template.md)，将已确认的 `design.md` 固化为 `<CHANGE_DIR>/ai/spec.md`：
   - 在 **§1.1 文件清单**中直接填入阶段 1 已盘点的**源码精确行号锚点、目标方法名与全仓调用方清单**（新增文件注明同包参考类），让 `java-coder` 按锚点直达修改、少做重复 grep；
   - 补齐 `design.md` 中下沉的精确包路径、类名、方法签名、入参/出参 DTO 完整字段表及校验注解、错误码、完整 SQL/DDL；
   - **直接继承并细化 `design.md` §2 已确认的 `AC-1..N`** 为 Given-When-Then 验收标准（每条标注来源 `D-n` / `B-n`），保持与 `design.md` 单向一致，不擅自加需求。
2. 读取 [`references/tasks-template.md`](references/tasks-template.md)，生成 `<CHANGE_DIR>/ai/tasks.md`：
   - **默认生成扁平任务列表（不划分 Phase）**：按业务内聚与依赖顺序拆分，1~2 个轻量 DTO/错误码/SQL 可直接合并到对应业务任务，严禁为轻量基础改动硬拆独立 Phase；
   - **仅超大需求按需动态拆 Phase**：仅当预计改动**生产文件 `> 8` 个**，或涉及 **`>= 2` 个独立业务微服务（不含 `*-common` 等纯契约模块）且各自都有核心业务逻辑改动**时，才按**完整业务子域 / 端到端功能块**划分为 `Phase 1 / Phase 2`；
   - 每条任务绑定精确涉及文件/锚点与对应 `D-n`/`AC-n`；**不在每个任务中单独配编译命令，改为整批写完在最终交付门禁统一编译 1 次**（不包含编写单元测试）。
3. 向用户用 3 行通报 `ai/spec.md` 与 `ai/tasks.md` 已生成，随即进入阶段 3（若用户在阶段 1 确认时要求先审 Spec/Task，则在此暂停一次）。

**完成标准**：`<CHANGE_DIR>/ai/spec.md` 与 `<CHANGE_DIR>/ai/tasks.md` 均完整落盘，且每条 `D-n` / `B-n` 与 `AC-n` 均有清晰映射。

---

## 阶段 3：派发独立 `java-coder` Subagent 编码

**目标**：让编码 Agent 在干净上下文中按行号锚点直达修改，严格按契约与已确认的 `AC-1..N` 边界完成生产代码实现（**不新增任何测试用例**），整批写完统一编译 1 次并通过定向存量回归门禁。

1. **派发 `java-coder` subagent（`MODE: IMPLEMENT`）**（独立子会话，不倾倒阶段 1 的冗长闲聊）：
   - **默认单次派发（`MODE: IMPLEMENT`，`PHASE: ALL`）**：只要 `ai/tasks.md` 未划分为多 Phase（涵盖所有单模块及「`*-common` + 单个业务微服务」的常规需求），一律单次派发完成全部任务；
   - **仅超大需求分批派发**：当 `ai/tasks.md` 因满足上述超大需求阈值而按**完整业务子域**划分了 `Phase 1..K` 时，按 Phase 分批派发独立 `java-coder` 子会话（每批声明 `MODE: IMPLEMENT`、`PHASE: Phase <k>` 与是否最终 Phase；`Phase >= 2` 同时传入 `<CHANGE_DIR>/ai/impl-summary.md` 承接上一批《Phase 交接备忘》与隐式决策）。
   - 提示词中传递：`MODE: IMPLEMENT`（及 `PHASE` 边界）、`<CHANGE_DIR>/ai/spec.md`、`<CHANGE_DIR>/ai/tasks.md`（`<CHANGE_DIR>/design.md` 仅作只读背景按需查阅；`Phase >= 2` 附 `<CHANGE_DIR>/ai/impl-summary.md`），要求按 `java-spec-execution` 执行：优先按 `ai/spec.md` §1.1 的行号锚点与调用方直达修改（减少重复 grep）、**不新增任何测试用例**、本批代码全部写完后**统一执行 1 次**受影响模块 `test-compile` 与直接关联的存量测试类（如有，**不跑全量 `mvn test`**），按 `impl-summary-template.md` 写入精简 `<CHANGE_DIR>/ai/impl-summary.md`（必填 **§0《AC 落地对照表》** 与 §1《实现决策日志》）。
2. 收到 `java-coder` 回报后：
   - 若其上报 `STATUS: BLOCKED`：立即向用户汇报冲突/熔断原因并裁决，不强行继续；
   - 若为非最终 Phase（`STATUS: PHASE <k> DONE`）：确认本 Phase 任务已勾选且 `ai/impl-summary.md` 已写入交接备忘后，派发下一 Phase；
   - 全部 Phase 完成后，核对 `ai/tasks.md` 全勾选、`<CHANGE_DIR>/ai/impl-summary.md` 中 §0《AC 落地对照表》、定向编译与受影响存量测试及 §1《实现决策日志》均已填写后，进入阶段 4。

**完成标准**：`ai/tasks.md` 全部勾选、`ai/impl-summary.md` 已落盘、定向编译与受影响存量测试（如有）门禁通过。

---

## 阶段 4：独立只读 `java-reviewer` 审计收敛 + 生成 `cr-review.md`

**目标**：让只读 `java-reviewer` 聚焦 **Spec/`AC-1..N` 逐条兑现核验 + 真实 Bug 排雷**，审计收敛后直接产出 **1 分钟可读完的 `<CHANGE_DIR>/cr-review.md`**，帮团队快速判断「代码是否符合约定」与「能否提交」。（交互式 `cr-review.html` 审阅台已独立为 `/cr-html` 按需触发，不再耦合在本流程内。）

设 `review_round = 1`，最大自动修复回环次数 `MAX_FIX_ROUNDS = 2`：

### 4.1 审计与自动修复回环（`MODE: AUDIT` + 按规模自适应拆分）

1. **生成确定性 Diff Hunk 索引与 0-Token 预检**（主会话执行，默认基于当前 `HEAD`）：
   ```bash
   # 第 1 轮：
   python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py index \
     --repo . \
     --out <CHANGE_DIR>/ai/diff-index.json \
     --summary <CHANGE_DIR>/ai/diff-index.txt

   # 第 2 轮及以上（先备份上一轮 diff-index.json -> diff-index.prev.json，再传入 --prev-index）：
   python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py index \
     --repo . \
     --prev-index <CHANGE_DIR>/ai/diff-index.prev.json \
     --out <CHANGE_DIR>/ai/diff-index.json \
     --summary <CHANGE_DIR>/ai/diff-index.txt
   ```
   > 若流程中途用户手动做过 commit，可按需补传 `--base <起始SHA>`。脚本自动在 `ai/diff-index.txt` 头部产出 `# === PRECHECK ===` 确定性事实块（变更规模分级、规范自动发现、红线正则预扫、存量测试删行监控、`pom.xml` 检查、Surefire 失败检查），第 2 轮起自动标注 `[CHANGED_THIS_ROUND]` 增量 Hunk。
2. **按规模自适应派发全新的 `java-reviewer` subagent（`MODE: AUDIT`）**：
   读取脚本输出的 `precheck.recommendedRoundScope`（及是否 Fast Lane）路由：
   - **情形 1：大变更首轮（`round == 1`、非 Fast Lane 且 `recommendedAuditScope == SPLIT`）** → **并行派发 2 个独立只读 `java-reviewer`**：
     - **视角 1（`MODE: AUDIT`, `FOCUS: CONTRACT`, `round = 1`）**：仅加载 `java-code-review-core` + `java-anti-slop`，专注 **`AC-1..N` 逐条源码兑现核验**（对照 `impl-summary.md` §0 实读源码验证）、团队规范异常优先核查（只报 `❌ 违规`）、存量测试防删行削弱、隐式决策提示与去 AI 味（编号 `FC-*`）；
     - **视角 2（`MODE: AUDIT`, `FOCUS: DEFECT`, `round = 1`）**：仅加载 `java-code-review-core` + `java-backend-pitfalls`，专注 Java 后端排雷（`TX/SQL/CONC/SEC/JAVA`）、SQL/DDL 四方一致性、删除行副作用、`git grep` 影响面、故障模式与跨版本灰度兼容（编号 `FD-*`）；
     - 两个视角均传入：`<CHANGE_DIR>/ai/diff-index.txt`、`ai/spec.md`、`ai/tasks.md`、`ai/impl-summary.md`、`design.md`；
     - **主会话合并去重**：待两者均返回后，按 `文件:行号`（同文件 ±5 行内）合并重复问题（保留较严级别并汇总双方证据），按 `P0 → P1 → P2` 汇总；任一视角存在未决 P0/P1 则综合 `VERDICT: BLOCKED`；`AC` 逐条核验表与规范异常摘要取自 `CONTRACT` 视角。
   - **情形 2：常规中小变更或 Fast Lane 首轮（`round == 1` 且 `recommendedAuditScope == FULL` 或 Fast Lane）** → **派发 1 个 `java-reviewer`（`MODE: AUDIT`, `FOCUS: ALL`, `round = 1`）**：
     - 传入 `ai/diff-index.txt`、`ai/spec.md`、`ai/tasks.md`、`ai/impl-summary.md`（Standard Lane 附 `design.md`，Fast Lane 省略 `design.md`）。
   - **情形 3：复审收敛轮（`round >= 2`）**：
     - 当 `recommendedRoundScope == INCREMENTAL_SINGLE`（本轮增量 Hunk `<= 15`，默认路径）：仅派发 **1 个 `java-reviewer`（`MODE: AUDIT`, `FOCUS: ALL`, `round = <review_round>`）** 走极简增量复审路径，传入 `ai/diff-index.txt`（含 `[CHANGED_THIS_ROUND]` 与 `PRECHECK`）、`ai/spec.md`、`ai/impl-summary.md` 与**上一轮合并后的已确认问题清单**（不重读 `design.md` 与无关规范）；
     - 若单轮修复改动极大导致 `recommendedRoundScope == SPLIT`（增量 Hunk `> 15`）：沿用情形 1 双视角并行复验（各自核销对应前序问题 + 扫描增量 Hunk）。
   - 所有 `MODE: AUDIT` 均**只返回评审结论（VERDICT/COUNTS）+ 预检核验摘要 + 显式 `AC-1..N` 逐条兑现核验表（`DEFECT` 视角省略）+ Judge 反向验真后的结构化问题清单（P0/P1/P2，严守 P1 打回克制铁律）+ 团队规范异常摘要（仅列 `❌ 违规`）**，本阶段**不要求 `java-coder` 新增任何单元测试**。
3. **根据审计结论流转**：
   - **存在 P0 或 P1，且 `review_round <= MAX_FIX_ROUNDS`**：
     1. 派发新的 `java-coder` subagent（**`MODE: FIX`**），仅传入 `MODE: FIX`、`<CHANGE_DIR>/ai/spec.md`、`<CHANGE_DIR>/ai/impl-summary.md` 与本轮合并后的 P0/P1 问题清单，要求走极简上下文定点修复生产代码（**不新增测试用例**）、跑通受影响模块 `test-compile` 与直接关联的存量测试类（如有，不跑全量 `mvn test`），并在 `ai/impl-summary.md` 顶部更新门禁实录、在 §4《修复前后对照表》追加本轮记录。
     2. `review_round += 1`，备份上一轮 `ai/diff-index.json` → `ai/diff-index.prev.json`，回到步骤 4.1.1（加 `--prev-index`）复验。
   - **无 P0/P1，或已达到 `MAX_FIX_ROUNDS` 熔断上限**：进入 **4.2 生成验收评审单 `cr-review.md`**。

### 4.2 生成验收评审单 `<CHANGE_DIR>/cr-review.md`（主会话汇总直接写入）

审计收敛后，**由主会话（综合多个 Reviewer 合并去重后的完整结论）**读取 [`references/cr-review-template.md`](references/cr-review-template.md)，直接汇总 4.1 审计结果、`ai/impl-summary.md` 与 `design.md` 落盘 **`<CHANGE_DIR>/cr-review.md`**（**不再启动 `MODE: NARRATE`，不再生成 `cr-review.html` 与 `review-data.json`**）：
- **正文建议控制在 120 行以内**（不含文末折叠文件清单；**信息完整优先，绝不为了压字数漏掉检出的缺陷、规范违规/例外或高风险存量影响**）；
- **首屏 3 行**给出「能否提交」结论、评审/编译门禁实测与上线前置动作；
- **§1 做了什么**：3 句话业务人话速览；
- **§2 Spec / Design 验收核对**：直接列出 `AC-1..N` 逐条代码落点与 `✅ 符合 / ❌ 偏差` 核验表，并确认契约只读与 `pom.xml` 状态；
- **§3 检出问题与项目规范核查**：**§3.1** 列出全部 P0/P1 阻断项与高价值 P2 建议（含规则来源、位置与影响）；**§3.2** 明确列出所有不符合项目约定（`CONSTITUTION.md`/`RULE.md`/`AGENTS.md`）的违规项及设计例外项（全合规无例外时一行说明）；
- **§4 编码期隐式拍板、存量影响与上线提醒**：列出影响运行行为的隐式拍板、上线必做动作、受影响存量调用方及待 `/gen-tests` / `/verify` 项；
- **文末折叠区**：变更文件清单（生产文件 `+A/-D` + 一句话职责）及如有修复轮次记录。

**完成标准**：`<CHANGE_DIR>/cr-review.md` 已落盘，清晰回答「是否符合 Spec 约定」「有无违规/缺陷」与「能否提交」。

---

## 阶段 5：人工 CR 定点修订闭环（用户提出修改意见时触发）

当用户审阅 `<CHANGE_DIR>/cr-review.md` 后直接提出修改意见（或用户通过独立 `/cr-html` 打开审阅台复制修改指令粘贴回对话）时：

1. 解析用户的逐条修改意见（含 `文件:行号` 或采纳的 P2/隐式决策改法）。
2. 派发新的 **`java-coder` subagent（`MODE: FIX`）**，传入 `MODE: FIX`、`<CHANGE_DIR>/ai/spec.md`、`<CHANGE_DIR>/ai/impl-summary.md` 与本轮人工修改清单，按极简上下文逐条定点修改生产代码（不新增测试用例）、跑通受影响模块 `test-compile` 与直接关联的存量测试类（如有，不跑全量 `mvn test`），并在 `ai/impl-summary.md` 顶部更新门禁实录、在 §4《修复前后对照表》追加记录。
3. 备份 `ai/diff-index.json` → `ai/diff-index.prev.json`，重新执行 4.1 增量复验，复验通过后直接刷新 `<CHANGE_DIR>/cr-review.md`（若用户之前用 `/cr-html` 生成过 `cr-review.html`，提示其可按需重新执行 `/cr-html <CHANGE_DIR>` 刷新页面）。

---

## 6. 最终交付给用户与按需补测确认

用精炼的中文向用户汇报：
1. **最终状态**：`✅ 可直接提交` / `🟡 确认建议后提交` / `❌ 阻断（熔断）`，经历轮次、`AC-1..N` 逐条兑现汇总与定向编译/存量测试结果；
2. **产物路径**：优先给出 **`<CHANGE_DIR>/cr-review.md`**（验收与提交评审单）与 `<CHANGE_DIR>/design.md` 路径（AI 中间文件统一收纳在 `<CHANGE_DIR>/ai/`）；
3. **关键提示**：列出 1~3 个最需人工拍板、规范例外或上线留意的点（高影响 P2 / 隐式拍板 / DDL 迁移等）；
4. **【主动询问是否顺手补测】**：在汇报末尾主动向用户询问一句：
   > 「是否需要顺手执行 `/gen-tests` 补齐单元测试（派发独立 `java-tester` 基于 `design.md` §2 已确认的 `AC-1..N` 写单测，并用 JaCoCo Diff 增量覆盖率 ≥ 80% 兜底）？（回复**需要/补测**则立即加载 `java-test-generation` 继续执行；回复**不需要/跳过**则本次流程收尾结束）」
   - 若用户确认**需要**：直接加载 `java-test-generation` 技能，以 `<CHANGE_DIR>` 为目标派发 `java-tester` 完成补测与增量覆盖率核验；
   - 若用户回复**不需要/跳过**：流程结束。
5. **其他按需命令**：
   - **可视化逐行 CR（个人按需）**：随时运行 **`/cr-html <CHANGE_DIR>`** 单独生成离线交互式 `cr-review.html`；
   - **端到端实测验证**：若仓库存在 `.opencode/skills/verify-*/SKILL.md`，运行 **`/verify <目标功能>`** 做真实环境接口与 DB/MQ 验证；PR 合并后可将 `<CHANGE_DIR>` 移入 `docs/specs/archive/` 归档。
