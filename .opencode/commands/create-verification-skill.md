---
description: 为当前仓库生成并端到端自证一套项目级中文验证 Skill（.opencode/skills/verify-<app>/）
---

完整加载并遵循 `create-verification-skill` 技能（如果当前仓库是 Java / Spring Boot 项目，必须同时阅读 `references/spring-boot-checklist.md`，并参照 `references/feature-map-example/` 的中文功能地图结构）。

要求：
1. 所有生成物（`.opencode/skills/verify-<app>/SKILL.md`、`features/`、脚本提示信息与验收报告 `.verify-evidence/<run-id>/REPORT.md`）均使用中文编写（仅保留命令、路径、字段名、状态码、Skill `name` 等技术标识为英文）。
2. 完成仓库调研后、正式生成功能配方与实测前，先向用户确认是否需要单独测试**标准账密登录接口下的某个指定账号及某个指定组织**（以及是否需要覆盖跨组织/跨账号越权场景）。

用户附加说明或限定范围（如有）：
$ARGUMENTS
