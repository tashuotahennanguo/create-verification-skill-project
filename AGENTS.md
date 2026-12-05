# 项目 Agent 工作指南（AGENTS.md）

本仓库为 `order-hub-parent`（Java 21 + Spring Boot 3.2.2 多模块微服务）。所有在本仓库工作的 AI Agent 须遵守以下入口指针：

## 1. 必读规范（单一事实源）

- **仓库工程宪章**：[CONSTITUTION.md](CONSTITUTION.md) — 技术栈、模块边界、代码风格、Maven 构建与单测命令。
- **团队编码红线**：[RULE.md](RULE.md) — 带编号的强制规范（例如 `[RULE-JSON-01]` 严禁使用 Fastjson、越权校验与事务红线），编码前必须遵守，评审阶段逐条审计。

## 2. 标准研发工作流

- **新需求 / 功能迭代 / 复杂修复**：使用 `/spec-dev <需求描述>` 启动 4 阶段 Spec 驱动开发流程（澄清与方案评审 → Spec/Task → 独立 `java-coder` 编码自检 → 独立只读 `java-reviewer` 评审与《CR 导读卡》）。详见 [docs/specs/README.md](docs/specs/README.md)。
- **编码克制原则**：编写或修改任何 Java 代码时，遵循 `.opencode/skills/java-anti-slop/SKILL.md`（Ponytail 最小改动与贴合原仓风格）。
- **端到端实测验证**：代码评审通过后，如需在真实 MySQL / Nacos / RocketMQ 环境下做接口与副作用取证，使用 `/verify <目标功能或Controller>`。
