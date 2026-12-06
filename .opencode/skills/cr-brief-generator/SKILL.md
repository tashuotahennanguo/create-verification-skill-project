---
name: cr-brief-generator
description: "面向人类的交互式 CR 审阅台与导读卡生成规范（供 java-reviewer MODE: NARRATE 与 spec-dev 调用）。LLM 仅输出 v3 结构化 review-data.json，由确定性脚本 reviewdeck_local.py 自动完成 Hunk 覆盖率校验、Java 完整方法与未改动上下文实读、git grep 真实影响面检索、Surefire XML 实证核验，并同步渲染 cr-review.html 与 cr-brief.md。"
license: MIT
compatibility: opencode
metadata:
  category: java-review
  inspired-by: neutree-ai/reviewdeck
---

# CR 导读台（`cr-review.html`）与导读卡（`cr-brief.md`）生成规范（v3）

目标：让人在 AI 完成编码后，**2~3 分钟就能扫完 `cr-brief.md`，或打开 `cr-review.html` 零干扰完成拍板与代码走读**：
1. **先决断、不重复**：首页只放真正需要人拍板的事（未决发现 + Coder 隐式决策 + 需确认的存量变化），绝不把同一件事换几个板块反复讲；
2. **异常优先、底账收纳**：全绿的 AC / 规范 / 失败模式 / 低风险兼容改动全部收进 HTML 独立「验证与规范底账」页或 MD 的 `<details>` 折叠附录，只把异常与待 `/verify` 项置顶露出；
3. **图文并茂、顺链路不打断**：MD 自动渲染 Mermaid 全景调用图、HTML 渲染可点击 SVG 全景图；Walkthrough 步骤只写**生产代码业务链路**，单测由脚本自动剥离到组底折叠规格区；
4. **信证据不盲信 AI**：区分 `🔒 脚本核验`（行号存在 + Surefire 实测通过 + `git grep` 真实调用点）与 `🤖 AI 声明，未核验`。

## 确定性渲染架构（严禁 LLM 手写 HTML、Markdown 或手抄代码）

1. **锁定基线与契约哈希（阶段 3 开始前执行一次）**：
   ```bash
   python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py init-base \
     --repo . \
     --out <CHANGE_DIR>/ai/base.txt
   ```
   - 同步写入 `<CHANGE_DIR>/ai/contract-lock.json` 锁定 `design.md` 与 `ai/spec.md` 的 SHA-256 哈希，防编码期误改契约。
2. **采集 Hunk 索引与 0-Token 确定性预检（每轮评审前执行）**：
   ```bash
   python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py index \
     --repo . \
     --base-file <CHANGE_DIR>/ai/base.txt \
     --out <CHANGE_DIR>/ai/diff-index.json \
     --summary <CHANGE_DIR>/ai/diff-index.txt
   ```
   > 第 2 轮及以上额外传入 `--prev-index <CHANGE_DIR>/ai/diff-index.prev.json`，脚本自动在 `diff-index.txt` 标注 `[CHANGED_THIS_ROUND]` 增量 Hunk。
   - 脚本使用完整源码解析 Java 类/接口顶层方法边界，精准标注每个 Hunk 的 `Class#method`，嵌入完整新文件内容供 HTML 展开，并在 `diff-index.txt` 头部自动输出 **`PRECHECK` 确定性预检块**（变更规模分级 `FULL/SPLIT`、规范自动发现、Surefire XML 实测与时效校验、契约锁、内置与 `RULE.md` 自定义 `机检正则` 红线预扫、测试删行监控、`AC-x`/`Fix` 单测映射）。
3. **导读数据编排（`java-reviewer` 在 `MODE: NARRATE` 下完成，经用户确认需要生成审阅台后执行）**：
   - 读取 `<CHANGE_DIR>/ai/spec.md`、`ai/impl-summary.md`、`ai/diff-index.txt`（Standard Lane 附 `design.md`）与审计阶段确认的 findings/规范台账；
   - 严格按 [`references/review-data-schema.md`](references/review-data-schema.md)（v3）**仅产出 `review-data.json`**（由主会话落盘至 `<CHANGE_DIR>/ai/review-data.json`）；
   - **不再手写 `cr-brief.md`**（避免写两遍造成漂移和 Token 浪费）。
4. **确定性双产物渲染（主会话执行）**：
   ```bash
   python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py render \
     --repo . \
     --index <CHANGE_DIR>/ai/diff-index.json \
     --review <CHANGE_DIR>/ai/review-data.json \
     --out <CHANGE_DIR>/cr-review.html \
     --md <CHANGE_DIR>/cr-brief.md
   ```
   > 第 2 轮及以上额外加 `--prev-index <CHANGE_DIR>/ai/diff-index.prev.json` 开启“仅看本轮新增改动”视图。

   脚本会自动完成 6 项确定性校验与增强：
   - **100% Hunk 覆盖率 & 单测步骤自动分离**：漏分组 Hunk 自动兜底；纯测试 Hunk/步骤自动从业务 Walkthrough 剥离到组底折叠测试规格区；
   - **未改动上下文实读**：读取 `steps[].context` 指向的仓库真实代码行（禁止 LLM 手抄）；
   - **真实影响面检索**：对 `impactAnalysis[].symbol` 执行 `git grep -n`，产出全仓真实生产/测试调用点清单；
   - **实证分级核验**：校验所有 `file:line` 边界 + 解析 `**/target/surefire-reports/TEST-*.xml`，打上 `🔒 脚本核验` / `🤖 AI 声明` / `⚠️ 异常` 标记；
   - **HTML 减噪分层**：拆分为「拍板总览（1.5~2 屏）」与独立「验证与规范底账」页，低风险兼容与全绿底账默认折叠；
   - **同步输出极简 `cr-brief.md`**：自动由 `architectureGraph` 生成 Mermaid 全景图，正文精炼 4 段，全绿底账收进 `<details>`（结构见 [`references/cr-brief-template.md`](references/cr-brief-template.md)）。

## 编写高质量、低噪音 `review-data.json`（v3）的 7 条黄金原则

1. **短句控噪（防信息过载）**：
   - `summary` 限 **1~2 句（≤ 80 字）**，只说本次改了什么、最核心的机制变化与回环结果；
   - 每条 `steps[].narrative` 限 **1~2 句（≤ 70 字）**，只写 **Why（设计动机/边界取舍）**，严禁逐行翻译代码；
   - 表格字段（`decision`/`why`/`alternatives`/`before`/`after`/`compatibility`）一律用短句（≤ 45 字）。
2. **强制去重（同一件事只讲一次）**：
   - 已在 `findings`、`implicitDecisions` 或 `behaviorChanges` 表达过的事项，**严禁**再复制一条进 `focusPoints`（`focusPoints` 为可选字段，通常直接留空 `[]`）；
   - `behaviorChanges` 严格区分 `needsAck`：仅真正影响存量用户/灰度/老数据的填 `true`，常规功能增强填 `false`（将自动收入折叠区）。
3. **端到端业务场景分组 + 自顶向下（Top-Down）阅读顺序铁律（最核心体验约束）**：
   - **按「端到端业务场景（用户/接口视角）」分组，严禁按微服务模块或文件类型硬拆**：
     - 每个核心分组（`kind: "feature"`，`flowType: "sequence"`）必须对应一条**从入口到落库的完整闭环业务链路**（例如「下单主链路」「下单试算预览」「取消/补偿幂等退券」），允许跨微服务串联（上游 Controller/Service → 下游 Service → Mapper SQL），绝不要把上游放一组、下游放另一组迫使读者跨组拼图；
     - 共享 DTO 扩展字段、Entity 字段、配置项、建表/迁移 DDL 统一收纳到**最后一个底座附录组**（`kind: "foundation"`，`flowType: "parallel"`），**严禁把契约/DTO/DDL 排在 `01` 第一组**；
     - 分组先后顺序固定为：**核心/高风险主业务链路（01, 02...）→ 次要/分支业务链路 → 底座与契约附录（最后一组，按需查阅）**；
     - 每组必须填写 `entryPoint`（业务组填触发入口，如 `POST /api/v1/orders → OrderService#createOrder`；底座组填 `按需查阅（读完业务链路后再核对字段与 DDL）`）。
   - **组内步骤严格按「Top-Down 自顶向下调用流」排列（2~5 步，严禁混入单测步骤）**：
     - **第 1 步必须是入口/触发点**（Controller 路由、入口 Service、MQ 消费或外部回调），严禁把 DTO / Entity / DDL 排在第一步；
     - 后续步骤严格沿**真实运行时调用顺序**逐层向下（入口校验 → 业务编排 → 跨服务 RPC / 核心领域逻辑 → Mapper SQL 落点 → 异常补偿）；
     - 同一步骤含多个文件时，`steps[].hunks` 的排列顺序也遵循自顶向下（调用方在前、被调 SQL/工具在后）；
     - **跨场景共享方法处理**：若同一方法同时服务多条链路（如 `calculateAndConsumeCoupon` 同时服务下单核销与预览 `dryRun`），该 Hunk 归主链路组拥有，另一场景通过 `steps[].context` 实读其核心分支行（禁止手抄代码），保证两条链路都完整不断裂；
     - **`flowType` 语义铁律**：仅当步骤间存在真实运行时先后调用关系时设 `flowType: "sequence"`（渲染 `→` 箭头）；底座或并列目录组必须设 `flowType: "parallel"`（渲染平级 `·` 导航，严禁伪装成调用箭头）；
     - 单元测试 Hunk 归入对应业务场景的 `group.hunks` 即可，**不要**为单元测试创建 `steps[]` 或 `flow[]` 节点（脚本会自动剥离并收纳到组底折叠测试区）。
4. **贯穿设计追溯链**：从 `design.md`（如有）提取 `decisions[]`（`D-1..D-n`）与 `behaviorChanges[]`（`B-1..B-k`），从 `ai/impl-summary.md` 提取 `implicitDecisions[]`（`ID-1..n`）。
5. **存量影响面提供精确 `symbol` 与准确 `risk`**：填准确类名/方法名/表名交由脚本 `git grep`，`risk` 严格分级（`high`/`medium` 首页置顶，`low` 自动折叠）。
6. **保留前序回环已修复的 Finding**：第 2 轮及以后保留已修问题并设 `fixedInLoop: true, fixedInRound: <k>`，脚本会将其收纳到「验证底账」页，不干扰首页未决列表。
7. **诚实标注未实测项 & 禁抄代码**：如 DDL 未连真实 MySQL、并发锁仅 mock，在 `failureModes` / `acMatrix` 如实标明待 `/verify`；`groups[].title` 不写 `1.`/`2.`；JSON 中严禁手抄 Diff 原文。
