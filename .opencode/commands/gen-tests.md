---
description: 在 CR 定稿后按需为本次改动补齐高质量单元测试，并用 JaCoCo + Git Diff 增量覆盖率（默认行覆盖率 ≥ 80%）做确定性硬兜底（仅测新增/修改业务代码，不卷历史存量）
---

完整加载并遵循 `java-test-generation` 技能。

本次补测目标（可传入 `<CHANGE_DIR>`、模块名、自定义覆盖率阈值或补充说明；若为空则自动定位最近变更目录及当前 `git diff HEAD` 改动）：
$ARGUMENTS
