---
description: 仅执行 Spec 流程阶段 5：按人工 CR 修改意见派发 java-coder（MODE: FIX）定点修复，并增量复验刷新 cr-review.md
---

加载 `spec-dev` 技能的**阶段 5**（人工 CR 定点修订闭环）：解析用户的逐条修改意见（支持自然语言或 `F-n` / `ID-n` / `文件:行号`）→ 派发 `java-coder`（`MODE: FIX`）定点修复生产代码 → 备份 `diff-index.json` 并执行增量复验 → 刷新 `cr-review.md`。

本次修改意见（必填；可附 `<CHANGE_DIR>`）：
$ARGUMENTS
