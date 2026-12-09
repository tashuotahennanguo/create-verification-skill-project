---
description: 独立执行只读代码审查（支持 Spec 变更或日常手写代码）：运行确定性预检、派发 java-reviewer 审计并由脚本生成含「人工必看 Hunk 清单」的 cr-review.md
---

加载 `spec-dev` 技能的**阶段 4**（独立审查模式）：
1. 若指定了 `<CHANGE_DIR>` 或 `docs/specs/changes/` 下存在对应变更目录，使用其 `ai/base.txt`、`design.md`、`ai/spec.md`、`ai/impl-summary.md`；
2. 若用于审查日常**手写代码**（无变更目录），临时创建 `docs/specs/changes/<YYYYMMDD-manual-cr>/ai/` 存放 `diff-index.*` 与 `audit-*.json`，基于 `git diff HEAD` 执行预检与 `java-reviewer`（`MODE: AUDIT`）审计，并调用 `reviewdeck_local.py render-review` 直接产出 `<CHANGE_DIR>/cr-review.md`。

目标变更目录、分支或审查范围说明（可留空，默认审查当前工作区改动）：
$ARGUMENTS
