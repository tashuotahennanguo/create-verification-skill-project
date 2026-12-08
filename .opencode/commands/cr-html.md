---
description: 按需单独生成离线交互式 CR 审阅台 cr-review.html（独立于 /spec-dev 主流程，支持逐行看 Diff、全景 SVG 调用图、完整方法展开与一键复制修改指令）
---

完整加载并遵循 `cr-brief-generator` 技能，为本次改动独立生成交互式审阅台 `cr-review.html`。

目标变更目录或补充说明（若为空则自动定位 `docs/specs/changes/` 下最近变更目录或基于当前 `git diff HEAD` 生成）：
$ARGUMENTS
