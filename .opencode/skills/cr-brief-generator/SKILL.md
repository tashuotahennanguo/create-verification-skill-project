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

目标：让人在 AI 完成编码后，**只打开一个 `cr-review.html` 页面**就能看清：
1. **先决断**：哪些未决问题、Coder 隐式决策、存量行为变化需要人拍板；
2. **看全景与影响面**：一张可点击的全景调用图 + 脚本 `git grep` 查出的全仓真实调用点；
3. **顺链路不遗忘**：按「实现导读（Walkthrough）」逐步顺着调用链看代码，每步有“为什么”旁白、未改动上下游上下文与一键展开完整方法；
4. **信证据不盲信 AI**：区分 `🔒 脚本核验`（行号存在 + Surefire 实测通过）与 `🤖 AI 声明，未核验`。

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
   - 读取 `<CHANGE_DIR>/design.md`、`ai/spec.md`、`ai/impl-summary.md`、`ai/diff-index.txt` 与审计阶段确认的 findings/规范台账；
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

   脚本会自动完成 5 项确定性校验与增强：
   - **100% Hunk 覆盖率**：漏分组 Hunk 自动兜底；
   - **未改动上下文实读**：读取 `steps[].context` 指向的仓库真实代码行（禁止 LLM 手抄）；
   - **真实影响面检索**：对 `impactAnalysis[].symbol` 执行 `git grep -n`，产出全仓真实生产/测试调用点清单；
   - **实证分级核验**：校验所有 `file:line` 边界 + 解析 `**/target/surefire-reports/TEST-*.xml`，给失败模式、AC 矩阵、设计决策打上 `🔒 脚本核验` / `🤖 AI 声明` / `⚠️ 异常` 标记；
   - **同步输出 `cr-brief.md`**：结构参见 [`references/cr-brief-template.md`](references/cr-brief-template.md)。

## 编写高质量 `review-data.json`（v3）的 6 条黄金原则

1. **贯穿设计追溯链**：从 `design.md` 提取 `decisions[]`（`D-1..D-n`）与 `behaviorChanges[]`（`B-1..B-k`），从 `ai/impl-summary.md` 提取 `implicitDecisions[]`（Coder 自行拍板的点），让首页「需要你决定的事」一目了然。
2. **业务功能分组必须写 `steps[]`（实现导读 Walkthrough）**：
   - 把复杂功能拆成 3~7 个线性步骤，每步写 **1~3 句“为什么这么写”旁白**（绝不复述代码字面意思），绑定对应 `hunks[]` 与关联编号 `refs: ["D-1", "AC-5"]`；
   - 当某一步调用了**本次未改动但读懂逻辑必需**的关键方法（如补偿网关、取消订单原逻辑、全局异常处理器），在 `context[]` 中填 `{ label, file, startLine, endLine }`，脚本会自动读取真实源码附在该步下方；
   - `flow[]` 用对象节点 `[{ label, step, status: "new"|"modified"|"reuse" }]` 绑定步骤号，让顶部固定导览条可点击并高亮当前所在位置。
3. **存量影响面提供精确 `symbol`**：为每条 `impactAnalysis` 填准确符号（如 `PricingCalculateRequest`、`releaseCoupon`、`t_coupon`），由脚本通过 `git grep` 拉出全仓调用点，AI 专注写兼容性判断与回归结论。
4. **保留前序回环已修复的 Finding**：第 2 轮及以后不要把第 1 轮修掉的 P0/P1 删掉，保留在 `findings[]` 中并设置 `fixedInLoop: true, fixedInRound: 1`，方便人类直接跳转核对修复质量。
5. **诚实标注未实测项**：如 DDL 未连真实 MySQL、并发锁行为仅单测 mock，在 `failureModes` / `acMatrix` 中如实写明，脚本会将其标记为 `🤖 AI 声明，未核验` 提醒人工重点关注。
6. **禁止大段代码粘贴与序号前缀**：`groups[].title` 不写 `1.`/`2.`；JSON 中严禁手抄 Diff 原文。
