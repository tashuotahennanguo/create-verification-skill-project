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

## 编写高质量、低噪音 `review-data.json`（v3）的 8 条黄金原则

1. **人话结论、分条列清、屏蔽内部黑话（面向业务与研发评审者）**：
   - `summary` 用 **1 句短句（≤ 45 字）**概括总览结论（例如「本次上线 3 项核心能力，59 项单测全绿，未发现阻断性 Bug：」），具体核心能力拆入 **`summaryHighlights[]`** 按条列出（每条 1 句业务人话，严禁把多项功能揉成一大段文字）；
   - `loopHistory` 与 `slopAudit` 一律用自然中文描述审查进度与代码整洁度（如 `"第 1 轮审查未发现阻断性 Bug，有 4 条可选加固建议供你决定。"`），避免出现 `FOCUS: CONTRACT + DEFECT`、`MODE: FIX`、`SLOP-01..06`、`回环` 等 Agent 内部流水线术语；
   - 卡片字段（`decision`/`why`/`alternatives`/`before`/`after`/`callerImpact`/`actionRequired`）保持简洁清晰（≤ 55 字）。
2. **首页「需要你拍板的事」严格控量与去重**：
   - **未决 AI 建议（`findings`）**：合并双视角指向同一位置/同一根因的重复发现；`P0`/`P1` 及涉及**安全权限、资金/库存/事务一致性、弱依赖超时容错、配置边界**的 `P2` 设 `needsDecision: true` 置顶首页（通常 ≤ 4 条）；纯注释微调、单测断言小优化等设 `needsDecision: false` 自动折叠；
   - **Coder 隐式决策（`implicitDecisions`）**：仅把 Spec 未写死且影响**运行行为、异常容错、数据一致性或接口兼容**的拍板设 `needsDecision: true` 置顶首页（通常 0~2 条）；常规判空防御、构造器参数位置、反射单测等纯工程实现细节设 `needsDecision: false` 自动折叠备案；
   - **存量行为变化（`behaviorChanges`）**：仅真正改变老用户/老数据/老调用方既有预期的填 `needsAck: true`，纯新增能力或向后兼容增强填 `false`；
   - 已在上述三类表达过的事项不再重复填入 `focusPoints`（推荐留空 `[]`）。
3. **端到端业务场景分组 + 实体/DTO 归入对应功能 + 精准标注步骤关系**：
   - **按「端到端业务场景（用户/接口视角）」分组**：每个核心分组（`kind: "feature"`，`flowType: "sequence"`）对应一条从入口到落库的完整闭环链路，允许跨微服务串联，不按模块或文件类型硬拆；
   - **归属明确的实体/DTO/错误码直接放进对应业务功能组**：哪个业务功能新增了实体字段、入参 DTO、错误码或局部查询补列，就作为该功能组内的配套步骤（`relation: "model"`）归入该组并说明“为什么该功能需要这个字段”；最后的 `foundation` 组仅收纳真正跨多个功能的数据库 DDL / 增量迁移脚本或全局公共配置（若无跨功能底座变更，可省略 `foundation` 组）；
   - **分组顺序**：核心/高风险业务主链路（`01, 02...`）→ 次要业务链路 → 数据库脚本与公共底座（最后一组，按需查阅）；每组填写 `entryPoint`；
   - **组内步骤关系精准区分（不误用调用箭头）**：
     - 同一运行时调用链的步骤用默认 `relation: "call"`（渲染 `→`），按自顶向下顺序排列（入口 → 编排 → 下游/领域 → SQL）；
     - 跨请求的生命周期后续阶段（如“下单时写入过期时间”到“支付时校验过期”）设 `relation: "lifecycle"`（渲染 `⋯ 后续时机 ⋯▸`）；
     - 同一主题下的另一独立入口（如“下单”与“下单预览”）设 `relation: "sibling"`（渲染 `｜` 分隔）并填写 `entryTag` 写明其独立路由及与前几步的关系；
     - 配套字段/实体/错误码步骤设 `relation: "model"`（渲染 `｜` 分隔，排在业务执行步骤之后）；
     - 单元测试 Hunk 归入对应业务组的 `group.hunks` 即可，不创建单测 `steps[]` 或 `flow[]` 节点（脚本自动剥离到组底折叠测试区）。
4. **步骤旁白讲清职责 + 高亮跨步调用点 + 克制使用参考源码**：
   - **`steps[].narrative`（2~3 句，约 80~160 字）**：用人话讲清楚「① 这块方法做什么（输入、核心动作、输出）② 为什么这样设计（关键边界/取舍）③ 如何衔接下一步」，让人不逐行读代码也能先懂职责；
   - **跨步调用高亮（`steps[].callLinks`）**：标出上一步哪一行调用了下一步方法（脚本也会自动探测补全），HTML 会高亮该行并附一键跳转胶囊，打通上下两步的阅读联系；
   - **克制使用 `steps[].context`（宁缺毋滥）**：同一方法内的未改动代码由 Hunk 顶部「查看完整方法」按钮承接，本次 Diff 已包含的新增/修改代码也不重复贴进 `context`；仅当理解本步必须对照**另一个未改动文件/方法**时才填 `context`，且 `label` 说明对照目的。
5. **贯穿设计追溯链**：从 `design.md`（如有）提取 `decisions[]`（`D-1..D-n`）与 `behaviorChanges[]`（`B-1..B-k`），从 `ai/impl-summary.md` 提取 `implicitDecisions[]`（`ID-1..n`）并按影响面区分 `needsDecision`。
6. **存量影响面只收录真正触及的存量老代码/老表，并写清「受什么影响」与「需要你做什么」**：
   - `impactAnalysis` 只写被修改签名/语义的既有方法、新增写调用方的存量方法、或改结构的存量表，不把纯新增接口/方法塞入此处；
   - 每条必须填写：`changeType`（`签名变更` / `老逻辑替换` / `表结构变更` / `新增调用方` / `语义确认`）、精确 `symbol`（供脚本 `git grep`）、`callerImpact`（受影响的调用方具体发生了什么行为/入参/报错变化）、`actionRequired`（明确告诉审阅人后续要做什么——例如「发布前必须先执行迁移 SQL」「通知前端处理 409 ORDER_EXPIRED」「✅ 无需额外操作，同服务内调用方与单测已同步改完」）；`risk` 严格分级（`high`/`medium` 首页置顶，`low` 自动折叠）。
7. **失败模式明确区分「已实现防御」与「尚未覆盖缺口」**：
   - `failureModes[].expected` 只描述当前代码**已经实现**的防御逻辑；若存在尚未实现的短板（如弱依赖缺超时配置），单独写入 `gap` 字段；如 DDL 未连真实 MySQL 或并发仅 mock，如实在 `status` 标明待 `/verify`。
8. **保留前序回环已修复的 Finding & 禁抄代码**：第 2 轮及以后保留已修问题并设 `fixedInLoop: true, fixedInRound: <k>`；`groups[].title` 不写 `1.`/`2.`；JSON 中不手抄 Diff 原文。
