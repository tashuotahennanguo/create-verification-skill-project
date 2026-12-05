---
name: cr-brief-generator
description: "面向人类的《CR 导读卡》与本地交互式审阅台生成规范（供 java-reviewer 与 spec-dev 调用）。借鉴 ReviewDeck 的逻辑拆包与草稿批注理念，产出 cr-brief.md 与结构化 review-data.json，并由确定性 Python 脚本渲染成离线单文件 cr-review.html，支持行内批注与一键复制 AI 修改指令。"
license: MIT
compatibility: opencode
metadata:
  category: java-review
  inspired-by: neutree-ai/reviewdeck
---

# 《CR 导读卡》与本地交互式审阅台生成规范

目标：让人类 Reviewer 既有一份可入库的精简文本摘要（`cr-brief.md`），又能直接在浏览器打开离线单文件 **`cr-review.html`**，按逻辑分组看 Diff、逐条采纳/忽略 AI 建议、在任意代码行点 `+` 提修改意见，并一键复制指令让 AI 定点修改。

## 确定性渲染架构（严禁 LLM 手写 HTML 或手抄 Diff）

1. **采集 Hunk 索引（主会话在派发 `java-reviewer` 前运行）**：
   ```bash
   python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py index \
     --repo . \
     --out <CHANGE_DIR>/diff-index.json \
     --summary <CHANGE_DIR>/diff-index.txt
   ```
2. **评审编排（`java-reviewer` 只读完成）**：
   - 读取 `<CHANGE_DIR>/diff-index.txt` 中的全部 Hunk 编号；
   - 按 [`references/review-data-schema.md`](references/review-data-schema.md) 产出 `review-data.json`（只包含分组与 `hunks` 编号映射、AC 矩阵、`RULE.md` 合规台账、Focus Points 与行内 `findings`）；
   - 按 [`references/cr-brief-template.md`](references/cr-brief-template.md) 同步产出 7 段式 `cr-brief.md` 正文。
3. **确定性渲染 HTML（主会话在落盘 `review-data.json` 后运行）**：
   ```bash
   python .opencode/skills/cr-brief-generator/scripts/reviewdeck_local.py render \
     --index <CHANGE_DIR>/diff-index.json \
     --review <CHANGE_DIR>/review-data.json \
     --out <CHANGE_DIR>/cr-review.html
   ```
   脚本会自动校验 **100% Hunk 覆盖率**（若有遗漏 hunk 自动兜底归入独立分组），保证绝不漏审任何一行改动。

## 内容编写要点（让人只看一页即可拍板 Go / No-Go）

1. **按「存量影响面 + 业务功能垂直切片」分组（取代机械按技术分层）**：
   - `reviewdeck_local.py index` 已自动对 Java 类连续多方法大 Hunk 按方法边界拆分子 Hunk（标记为 `Class#method`）。
   - 若本次改动包含多个子功能（如“退款”与“时间线”），**必须按业务功能做垂直切片**，把同一个类（如 `OrderService.java`、`OrderController.java`、`OrderServiceTest.java`）中属于不同功能的子 Hunk 分别放入对应功能组！
   - 推荐默认分组结构：
     1. **`kind: "impact"` — 存量影响面与共享基础设施**（仅当修改了既有共享 DTO、存量方法、公共配置或公共 import/字段注入时设置，让 Reviewer 先确认不破坏老链路）；
     2. **`kind: "feature"` — 功能 A（垂直切片）**：组内 `hunks` **严格按运行时调用链排序**（`Controller 入口 → 入参 DTO → 核心 Service/Mapper → 对应单测`），并填写 `flow` 调用链导览条与 `fileRoles` 文件角色标签（DTO/胶水标注 `defaultCollapsed: true` 方便一键折叠）；
     3. **`kind: "feature"` — 功能 B（垂直切片）**：同上。
   - **标题不加序号前缀**：`groups[].title` 不写 `1.`/`2.`（侧边栏会自动编号）。
2. **必选：《失败模式表（`failureModes`）》— 老 Reviewer 视角**：
   - 围绕本次改动直接回答“**线上出问题会怎样？**”，系统性列出 4~8 条典型故障场景（并发重复请求、参数/金额越界、越权访问、序列化/RPC/MQ 失败、历史脏数据、DB 异常回滚），写清**预期行为（状态码/回滚/无副作用）**与**验证证据（单测名 / 原子 SQL / `@Transactional` 行号）**。
3. **必选：《存量影响面与回归涟漪（`impactAnalysis`）》**：
   - 对本次修改到的每个存量共享 DTO、存量方法或存量配置，必须检索仓库列出波及的现有调用方、向后兼容性判断与回归验证状态（纯新增无存量影响时置空数组 `[]`）。
4. **提炼人类重点复核清单（Focus Points）与精准行号绑定**：
   - 挑出 2~4 个最需要人类结合业务经验拍板的点（附精确 `file` 与 `line`，支持一键跳转高亮）；
   - `findings[].line`、`failureModes[].line`、`impactAnalysis[].line`、`ruleLedger[].line` 均填目标文件**新版本右侧实际行号**。
5. **严格实证**：
   - 所有文件路径、行号、Hunk 编号、测试类与门禁结果必须来自本次实际读取与命令输出；不在 `cr-brief.md` 或 `review-data.json` 中整段粘贴完整 Diff 原文。
