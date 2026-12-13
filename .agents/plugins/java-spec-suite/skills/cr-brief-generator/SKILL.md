---
name: cr-brief-generator
description: "独立按需生成交互式 CR 审阅台 cr-review.html 的专用技能（对应 /cr-html，已从 /spec-dev 主流程解耦，仅在用户主动需要可视化审阅台时调用）。自动采集 Diff Hunk 索引，派发只读 java-reviewer（MODE: NARRATE）输出 v3 结构化 review-data.json，再由确定性脚本 reviewdeck_local.py 渲染单文件离线 cr-review.html（含全景 SVG 图、业务链路走读、完整方法展开与一键复制修改指令）。"
license: MIT
metadata:
  category: java-review
  inspired-by: neutree-ai/reviewdeck
---

# 独立交互式 CR 审阅台生成器（`/cr-html` → `cr-review.html`）

本技能已从 `/spec-dev` 主流程独立解耦（`/spec-dev` 默认只产出面向团队快速验收的极简 `cr-review.md`）。当你想在浏览器中逐行可视化走读 Diff、查看可点击 SVG 全景图、展开完整方法或做行内批注时，随时单独调用 `/cr-html [变更目录]`（或本技能）生成离线 `cr-review.html`。

核心设计原则：
1. **先决断、不重复**：首页只放真正需要人拍板的事（未决发现 + Coder 隐式决策 + 需确认的存量变化），绝不把同一件事换几个板块反复讲；
2. **异常优先、底账收纳**：全绿的 AC / 规范 / 失败模式 / 低风险兼容改动全部收进 HTML 独立「验证与规范底账」页，只把异常与待 `/verify` 项置顶露出；
3. **图文并茂、顺链路不打断**：HTML 渲染可点击 SVG 全景图；Walkthrough 步骤只写**生产代码业务链路**，单测由脚本自动剥离到组底折叠规格区；
4. **信证据不盲信 AI**：区分 `🔒 脚本核验`（行号存在 + Surefire 实测通过 + `git grep` 真实调用点）与 `🤖 AI 声明，未核验`。

## 独立执行流程（严禁 LLM 手写 HTML 或手抄代码）

0. **确定输出目录 `<CHANGE_DIR>`**：
   - 若用户指定了 `<CHANGE_DIR>` 直接使用；否则优先取 `docs/specs/changes/` 下与当前 `git diff HEAD` 匹配的最近变更目录；若无对应 spec 目录（纯临时改动），默认输出到 `docs/specs/changes/ad-hoc-cr/`（中间文件放其 `ai/` 子目录）。
1. **采集或刷新 Hunk 索引与确定性预检（默认基于当前 `HEAD`）**：
   ```bash
   python ".agents/plugins/java-spec-suite/skills/cr-brief-generator/scripts/reviewdeck_local.py" index \
     --repo . \
     --out <CHANGE_DIR>/ai/diff-index.json \
     --summary <CHANGE_DIR>/ai/diff-index.txt
   ```
   > 若流程中途用户手动做过 commit，可按需补传 `--base <起始SHA>`；若存在前序 `<CHANGE_DIR>/ai/diff-index.prev.json` 可传入 `--prev-index` 标注本轮增量。
   - 脚本使用完整源码解析 Java 类/接口顶层方法边界，精准标注每个 Hunk 的 `Class#method`，嵌入完整新文件内容供 HTML 展开，并在 `diff-index.txt` 头部输出 `PRECHECK` 块。
2. **派发独立只读 `java-reviewer`（`MODE: NARRATE`）生成 `review-data.json`**：
   - 传入 `<CHANGE_DIR>/ai/diff-index.txt`，以及存在的 `<CHANGE_DIR>/design.md`、`<CHANGE_DIR>/ai/spec.md`、`<CHANGE_DIR>/ai/impl-summary.md`、`<CHANGE_DIR>/cr-review.md`（如有，直接继承已确认的审计 findings 与 AC 核验结果，避免重复审计）；
   - 要求加载本技能与 [`references/review-data-schema.md`](references/review-data-schema.md)（v3），**仅产出 `review-data.json`**，由主会话落盘至 `<CHANGE_DIR>/ai/review-data.json`；
   - **严禁手写 HTML，且默认不覆盖团队已生成的 `<CHANGE_DIR>/cr-review.md`**。
3. **确定性渲染离线 `cr-review.html`（主会话执行）**：
   ```bash
   python ".agents/plugins/java-spec-suite/skills/cr-brief-generator/scripts/reviewdeck_local.py" render \
     --repo . \
     --index <CHANGE_DIR>/ai/diff-index.json \
     --review <CHANGE_DIR>/ai/review-data.json \
     --out <CHANGE_DIR>/cr-review.html
   ```
   > 若存在 `<CHANGE_DIR>/ai/diff-index.prev.json`，额外加 `--prev-index <CHANGE_DIR>/ai/diff-index.prev.json` 开启“仅看本轮新增改动”视图；仅当用户明确要求同时导出旧版导读卡时才加 `--md <CHANGE_DIR>/cr-brief.md`。

   脚本会自动完成 5 项确定性校验与增强：
   - **100% Hunk 覆盖率 & 单测步骤自动分离**：漏分组 Hunk 自动兜底；纯测试 Hunk/步骤自动从业务 Walkthrough 剥离到组底折叠测试规格区；
   - **未改动上下文实读**：读取 `steps[].context` 指向的仓库真实代码行（禁止 LLM 手抄）；
   - **真实影响面检索**：对 `impactAnalysis[].symbol` 执行 `git grep -n`，产出全仓真实生产/测试调用点清单；
   - **实证分级核验**：校验所有 `file:line` 边界 + 解析 `**/target/surefire-reports/TEST-*.xml`，打上 `🔒 脚本核验` / `🤖 AI 声明` / `⚠️ 异常` 标记；
   - **HTML 减噪分层**：拆分为「拍板总览（1.5~2 屏）」与独立「验证与规范底账」页，低风险兼容与全绿底账默认折叠。
4. **交付给用户**：直接给出 `<CHANGE_DIR>/cr-review.html` 本地路径，提示浏览器打开后即可查看全景图、逐行 Diff 与一键复制修改指令（粘贴回对话后可直接触发定点修复）。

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
