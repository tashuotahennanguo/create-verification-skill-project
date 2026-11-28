---
name: create-verification-skill
description: "为当前代码仓库生成项目级中文验证 Skill（.opencode/skills/verify-<app>/），能够像真实用户或上游调用方一样启动并驱动真实应用、采集可核验的证据并产出面向人类阅读的中文验收报告 REPORT.md——适用于任意语言/框架，内置 Java / Spring Boot 专属实战规范。在执行 /create-verification-skill、要求为仓库创建验证或控制 Skill、或项目缺少可脚本化的运行时端到端验证手段时触发。"
license: MIT
compatibility: opencode
metadata:
  source: cursor/plugins/pstack (adapted for OpenCode & Java/Spring Boot)
  category: verification
---

# 创建项目级验证 Skill

任何严肃的工程项目都需要一套可脚本化的手段来驱动真实应用并自证运行时行为：拉起真实服务、以真实用户或调用方的方式触发核心功能、采集可核验的运行证据，并输出清晰的验收报告。本 Skill 负责为当前仓库生成一套项目级 OpenCode 验证技能（`.opencode/skills/verify-<app>/`）。

生成的 Skill 面向**下一个接手任务的 Agent**（同时其验收报告面向**人类开发者阅读**）：下一个 Agent 可能从未见过这个仓库，在开发中途冷启动阅读该 Skill 即可直接照做。

## 语言与输出规范（强制）

- **全中文生成物**：生成的 `.opencode/skills/verify-<app>/SKILL.md`、`REGISTRY.md`、`features/README.md`、`features/<feature>.md`、辅助脚本中的帮助说明/错误提示，以及每次运行产出的验收报告（`.verify-evidence/<run-id>/REPORT.md`）**必须全部使用中文撰写**。
- **保留必要技术标识**：仅 YAML 键名（如 `name`、`description`、`compatibility`）、Skill 名称（`verify-<app>`）、命令行参数、文件路径、API 路径、HTTP 方法、状态码、JSON 字段名、SQL 与代码标识符保留英文原文。

> **Java / Spring Boot 仓库必读**：如果当前仓库包含 Maven（`pom.xml`）、Gradle（`build.gradle` / `build.gradle.kts`）或 Spring Boot 相关依赖，**必须在开始第 1 步前先阅读 [`references/spring-boot-checklist.md`](references/spring-boot-checklist.md)**，严格落实其中的启动、隔离、多账号/多组织鉴权、体检、证据、报告与安全清理规则。

---

## 1. 先调研仓库，再做精准确认

优先通过阅读代码、配置与文档回答以下五个核心问题，**不要把代码里能直接看到的问题丢给用户**：

- **调用面（Surface）**：真实用户或上游调用方接触的是什么？REST / GraphQL / gRPC 接口、Web 界面、CLI/TUI、MQ 消费者、定时任务，还是库？若存在多个调用面，确定主调用面并记录其余部分。
- **启动方式（Run）**：本地如何启动应用？优先复用仓库已有文档或脚本（`mvnw`/`gradlew`、`Makefile`、`docker-compose`、`package.json`、`README`）。查清 Profile、端口、环境变量、Nacos/配置中心接入方式、数据库迁移脚本、种子数据与认证前提。
- **驱动方式（Drive）**：Agent 如何以编程方式驱动它？优先复用已有工具链（RestAssured、Postman/Newman、Bruno、OpenAPI 规范、Playwright/Cypress、curl/httpie 脚本、CLI 二进制）；仅当仓库没有现成工具时，设计一套最小、可重复执行的驱动配方（如 Python/Bash 控制脚本 + HTTP 请求、浏览器/CDP、PTY/tmux）。
- **观测证据（Observe）**：哪些可观测结果能真正证明行为生效？HTTP 请求/响应原文（已脱敏）、读回查询响应、数据库行记录核对、Redis/MQ 状态、应用日志切片、截图或进程退出码。
- **环境隔离（Isolate）**：验证实例能否安全运行而不干扰开发者本地正在跑的应用或共享开发/测试环境（独立端口、临时库/Schema/Docker Compose 项目、独立数据目录、禁用共享注册中心注册）？若无法完全隔离（如共享 Nacos/DB/下游），必须写明精确边界并禁止破坏性操作或误伤他人的并发调用。

### 必做前置门禁：输出「验证蓝图」并经人工确认（调研后、生成文件与启动服务前）

完成上述代码调研后，**在创建任何 `.opencode/skills/verify-<app>/` 文件或拉起服务前，必须严格参照 [`references/blueprint-template.md`](references/blueprint-template.md) 向用户输出一份简洁的中文「验证蓝图」，并暂停等待用户确认**（仅当用户在指令中显式写明“跳过蓝图确认”或“直接执行”时才可跳过暂停）。

蓝图必须在一轮内讲清四件事，避免反复追问：
1. **启动与环境隔离方案**：涉及服务、精确验证端口/Profile、数据库/Nacos/MQ/缓存的隔离与清理边界；
2. **拟覆盖功能与测试场景清单（表格）**：按模块列出 Top 3–5 核心功能（或用户通过 `$ARGUMENTS` 限定的指定范围），每行明确写出接口路径、正常主链路、异常/边界/幂等场景、权限/越权场景与底层副作用断言，方便人类一眼揪出“代码漏写但业务必测的规则”；
3. **账号身份、越权与安全边界**：
   - 明确询问本次是否需要单独测试**标准账密登录接口下的某个指定账号及某个指定组织**（如需，请确认账号别名、目标组织标识及 gitignored 的本地凭据路径，如 `.verify/identities.env`，严禁将真实密码写入 Git）；
   - 如存在多组织/多租户或角色权限边界，一并确认跨组织/跨账号越权用例及对比样本来源；
   - 如实列出将触达的真实外部依赖、只读边界与 Mock/替代环境边界；
4. **明确等待放行**：收到用户回复“确认”或按用户增补/删减场景调整蓝图后，再进入第 2 步生成文件并执行端到端自证。

如果当前代码检出本身就无法编译或无法启动，必须先修复或明确汇报具体阻塞原因，再继续生成；绝不在损坏的基线上编写一套本身跑不通的验证 Skill。若因缺少无关紧要的占位资源（如示例配置或空目录）导致无法启动，可在生成 Skill 中临时创建、明确标注为“验证脚手架”，并在清理阶段删除。

---

## 2. 生成项目级验证 Skill（全中文）

创建 `.opencode/skills/verify-<app>/SKILL.md`，使用合法的 OpenCode YAML frontmatter（`description` 必须为中文）：

```yaml
---
name: verify-<app>
description: "对 <app>（<调用面>）的真实运行实例执行端到端验证，采集原始证据并生成面向人类阅读的中文验收报告。适用于代码改动、缺陷修复或提交 PR 前的自证。"
compatibility: opencode
---
```

文档正文必须全部落地为本仓库**真实可执行的命令、路由、端口与路径**（**严禁留有任何 `<TODO>` 或占位符**），并包含以下固定中文章节：

- **身份与组织确认（前置）**：若系统包含登录与组织/租户上下文，明确要求 Agent 在驱动业务测试前先向用户确认本次使用的**标准账密登录账号与所属组织**（或指定使用已配置的本地身份档案），并写清本地凭据存放位置（如 `.verify/identities.env`，已加入 `.gitignore`）及密码脱敏规则。
- **启动（Launch）**：构建与启动验证实例的精确命令、如何记录精确 PID 与日志文件、以及如何确认应用**真正就绪**（端口打开不等于就绪，必须确认迁移脚本、种子数据与核心依赖健康检查全部完成）。尽量提供从干净/空状态启动的方法；对于短生命周期 CLI，启动指编译一次并在隔离临时目录/会话中执行。
- **体检（Doctor）**：一条只读体检命令/脚本，回答“当前实例是否值得测试”——进程存活、端口确实归本次启动的 PID 所有、运行中的产物与当前工作区代码/提交一致（防测到旧 JAR/旧构建）、依赖组件健康、以及认证/指定账号与组织身份有效。Agent 每次开始会话或发现异常时都必须先跑体检。
- **驱动验证（Drive）**：全部使用本仓库真实字面命令、接口路径、请求体与选择器——严禁写假设示例。优先依赖稳定锚点（带版本号的 API 路径、JSON 字段名、ARIA 角色/名称、JSON 输出的 CLI 参数），避免脆弱细节。
- **证据留存与中文报告（Evidence）**：写明证据输出目录（如 `.verify-evidence/<run-id>/`，必须加入 `.gitignore`）及以下强制取证标准：
  - 必须走真实用户/调用方链路，严禁通过内部 setter、后门接口或纯单元测试替代；
  - 同时记录“触发动作（请求）”与“结果状态（响应与副作用）”，绝不只看一个 HTTP 状态码；
  - 验证真实副作用（数据库已提交行记录、读回查询 API 响应、文件落盘、MQ/事件消费记录，以及应用日志无预期外 `ERROR` 堆栈）；
  - 仅在生产架构本身已做隔离的外部第三方边界上允许使用 Mock/Stub，且必须在报告中如实披露；
  - 若使用 dry-run 或测试模式，必须通过实际观测（文件、数据库、网络）确认其跳过了什么，不能轻信开关名称；
  - **强制生成人类可读中文验收报告与模块总览台账**：每次验证结束（且在清理完成后），必须在 `.verify-evidence/<run-id>/REPORT.md` 生成一份面向人类阅读的中文 Markdown 验收报告，严格参照 [`references/report-template.md`](references/report-template.md) 的 5 段式结构（总体结论、基本信息与隔离环境表、启动与体检结果表、功能与用例明细表、清理收尾状态及说明/风险提示），并附所有原始证据的相对路径链接；同时必须参照 [`references/registry-template.md`](references/registry-template.md) 更新入 Git 共享的按模块划分总览台账 `.opencode/skills/verify-<app>/REGISTRY.md`（更新对应流程的最新实测状态/时间/Commit/Run ID，并在历史执行记录表顶部追加本次运行）。生成 `.opencode/skills/verify-<app>/` 时，必须把 `references/report-template.md` 和 `references/registry-template.md` 一并复制到 `.opencode/skills/verify-<app>/references/` 下，确保后续每次单独运行都能稳定产出同格式报告并维护统一台账。
- **清理（Cleanup）**：如何停止本次启动的实例并清理临时状态。**严禁按泛化进程名强杀进程**（例如严禁 `pkill java` 或 `taskkill /IM java.exe`），只允许按本次记录的精确 PID 与唯一 Compose 项目名回收资源。清理只删除运行时进程与临时脏数据，**绝不能删除证据目录**：原始证据与 `REPORT.md` 在清理后必须完整保留在磁盘上。
- **辅助脚本（Helpers）**：放在 `.opencode/skills/verify-<app>/scripts/` 下的任何辅助脚本都必须可直接执行（或跨平台干净调用），并在 `SKILL.md` 中完整写明调用方式、参数说明、JSON 输出与退出码约定，同时让脚本的帮助信息与错误提示使用中文。需要下一个 Agent 反向猜源码才能用的脚本不算辅助脚本。

---

## 3. 初始化中文功能地图（`features/`）

创建 `.opencode/skills/verify-<app>/features/README.md`，以及每个目标功能对应的中文配方文件：
- **默认范围**：从 Controller、路由、CLI 命令或文档中挑选最核心的 **3–5 个**用户/调用方功能；
- **限定范围**：如果用户通过 `$ARGUMENTS` 指定了单个功能或某个 Controller，则**只生成用户指定的范围**，不要额外堆砌无关功能。

严格遵循 [`references/feature-map-example/`](references/feature-map-example/) 中的中文结构与契约：

- `features/README.md`：包含基线前提条件、驱动约定、取证与中文报告规则、功能条目契约以及功能索引链接。
- 每个功能一个 `<feature>.md`，开头为 H1 中文标题 + 一段调用方视角的功能概述，紧接着**严格按顺序包含四个中文二级标题**：
  1. `## 子功能`
  2. `## 调用入口（用户/调用方视角）`
  3. `## 使用 <工具名> 驱动验证`（以 `前提条件：` 开头，其后每条带标签的列表项配对给出动作、精确命令与可观测结果）
  4. `## 注意事项与避坑点`

功能地图中不要混入内部实现细节（Java 类名、私有方法名等）。若本地环境或种子数据缺少某条路径必需的前提条件，该路径必须如实汇报失败并将缺失前提写入 `注意事项与避坑点`，**严禁为了跑绿而删减或弱化验证路径**。

---

## 4. 交付前必须端到端自证一遍

完整按刚刚生成的 Skill 自己跑通一次端到端闭环：

1. 执行 **启动（Launch）** 并等待服务真正就绪；
2. 执行 **体检（Doctor）** 并确认全部通过；
3. 端到端真实驱动 **至少 1 个**已映射的核心功能（若用户指定了某个账号/组织或某组接口，优先驱动该目标）；
4. 采集 **原始证据**；
5. 执行 **清理（Cleanup）**；
6. 严格按 `references/report-template.md` 汇总本次全链路真实证据（包含 `cleanup.json` 的清理结果），生成面向人类阅读的中文验收报告 `.verify-evidence/<run-id>/REPORT.md`，并按 `references/registry-template.md` 初始化 `.opencode/skills/verify-<app>/REGISTRY.md`（按模块列出全部已建配方、标注本次实测通过项与待实测项，并记录本次历史运行）；
7. 复核清理后：原始证据、`REPORT.md` 与 `REGISTRY.md` 均完整保留在磁盘上、报告内所有相对链接有效，且没有任何验证进程、端口或容器残留。

若任意一步失败，必须修复生成的 Skill（**每次失败后都要执行清理，防止端口和进程泄漏**）并重新验证。**从未真正端到端跑通的验证 Skill 只是草稿，不能交付。**

如果本次自证使用了替代环境（如 H2 / Testcontainers 或 Mock 下游而非真实测试栈），必须在 `REPORT.md` 和交付说明中逐条列出与真实目标环境的差异及尚未验证的部分。

---

## 5. 移交并提示维护闭环

交付已自证通过的 Skill 时：
1. 给出本次生成的中文验收报告 `.verify-evidence/<run-id>/REPORT.md` 路径，方便用户直接审阅测试内容与结论；
2. 提醒用户将 `.opencode/skills/verify-<app>/` 提交到 Git，并将 `.verify/` 与 `.verify-evidence/` 加入 `.gitignore`；
3. 提示用户在后续代码演进后，可随时运行 `/maintain-verification-skill` 巡检并同步验证 Skill 与功能地图。
