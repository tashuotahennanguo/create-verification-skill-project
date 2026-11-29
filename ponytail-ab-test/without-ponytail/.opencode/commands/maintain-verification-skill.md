---
description: 巡检并实测项目级验证 Skill（.opencode/skills/verify-<app>/），保持中文功能地图与最新代码同步
---

完整加载并遵循 `maintain-verification-skill` 技能。在绝不修改业务代码的前提下完成源码比对与实测，并输出最终结论（`clean`、`changed` 或 `blocked`）、覆盖范围摘要、已确认的文档漂移或真实业务回归，以及本次生成的人类可读中文验收报告路径（`.verify-evidence/<run-id>/REPORT.md`）。

要求：
1. 对 `.opencode/skills/verify-<app>/` 所做的任何补充或修正均保持中文风格。
2. 如目标系统存在多账号/多组织鉴权且用户未提前指定身份，实测前先向用户确认是否需要测试标准账密登录接口下的指定账号及指定组织。

用户附加说明或限定范围（如有）：
$ARGUMENTS
