---
description: 仅执行 Spec 流程阶段 2~3：基于已确认的 design.md 生成增量 ai/spec.md、锁定契约基线并派发 java-coder 完成生产代码实现
---

加载 `spec-dev` 技能，**从阶段 2 开始执行至阶段 3 完成**（定位目标 `<CHANGE_DIR>/design.md` → 生成增量 `ai/spec.md` → 执行 `init-base` 锁契约 → 派发 `java-coder` 编码并通过定向编译与存量测试门禁后汇报，不自动进入审查阶段）。

目标变更目录或补充说明（若为空，自动定位 `docs/specs/changes/` 下最近变更目录）：
$ARGUMENTS
