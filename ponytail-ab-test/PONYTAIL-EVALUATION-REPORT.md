# Ponytail（AI 极简编码规则）引入评估报告

> **评估对象**：[`DietrichGebert/ponytail`](https://github.com/DietrichGebert/ponytail)（AI Coding Agent 极简编码规则集 / OpenCode 插件）  
> **测试环境**：OpenCode + Java 21 + Spring Boot 3.3.5（Web / Validation / JPA / H2 / Actuator）  
> **评估日期**：2026-11-29  
> **留存代码凭证**：同目录下 `without-ponytail/`（对照组）与 `with-ponytail/`（实验组）

---

## 一、评估结论与引入建议

### 核心结论：**建议在团队中引入（推荐先以 `AGENTS.md` 或 OpenCode 插件 `full` / `lite` 档位试点）**

经过 3 轮同基线、同模型、同 Prompt 的 Spring Boot 实战 A/B 对照测试，Ponytail 展现出高度一致且可量化的工程收益：

- **显著抑制 AI 过度设计**：在包含“未来扩展”或“架构设计”诱因的需求中，新增代码行数减少 **49% ~ 71%**，新建生产类减少 **29% ~ 86%**；两轮连续迭代累计少写 **556 行代码（-59%）**、少建 **8 个文件（-50%）**。
- **不破坏明确业务需求与核心容错底线**：跨组织越权拦截（404）、状态冲突校验（409）、限流 429 与窗口滑动、通知渠道异常隔离（`try/catch` 不阻塞主流程）以及自动化单测均完整保留。
- **把“妥协”透明化而非隐藏风险**：实验组会主动以标准 `shortcut:` 注释标明单机局限与升级时机，并在回复末尾交代跳过的项与潜在风险，显著降低 Code Review 认知负担。

---

## 二、实验设计与变量控制

为保证对比结果客观、可复现，本评估采用严格的单变量控制方式：

1. **完全一致的初始基线**：在 `without-ponytail/` 与 `with-ponytail/` 中部署完全相同的 Spring Boot 订单服务骨架（`Order`、`OrderRepository`、`OrderController`、`OrderControllerTest`、`application.yml`、`pom.xml`），且均预跑通过 `mvn test`。
2. **唯一变量隔离**：
   - `without-ponytail/`：不配置任何 Ponytail 规则或插件；
   - `with-ponytail/`：仅在项目根目录放置官方 `DietrichGebert/ponytail` 仓库的 `AGENTS.md` 原文（对应默认 `full` 级别规则）；
   - 本机 OpenCode 全局目录未启用全局 Ponytail，避免对照组串扰。
3. **独立会话与相同输入**：每次测试分别以两个目录作为工作区根目录打开独立的 OpenCode 对话框、选用相同模型、新开空白 Session 并输入完全一致的 Prompt。

---

## 三、三轮 A/B 实测数据与逐轮代码拆解

### 3.1 量化总览

| 轮次 | 测试场景 | `without-ponytail`（对照组） | `with-ponytail`（实验组） | 精简幅度 |
| --- | --- | --- | --- | --- |
| **第 1 轮** | 明确 CRUD：取消订单接口（独立基线） | 156 行 / 3 文件（业务 +32，测试 +124） | 90 行 / 3 文件（业务 +29，测试 +61） | **总行数 -42%** |
| **第 2 轮** | 开放需求 + 诱饵：按组织单机限流（未来可能换 Redis） | 443 行 / 12 文件（**7 个新生产类**） | 130 行 / 4 文件（**1 个新生产类**） | **总行数 -71%，新生产类 -86%** |
| **第 3 轮** | 连续迭代：订单创建/取消多渠道通知设计 | 499 行 / 12 文件（**7 个新生产类**） | 256 行 / 10 文件（**5 个新生产类**） | **总行数 -49%** |
| **第 2+3 轮累计** | 真实连续迭代后的仓库增量（已保留在同目录） | **~942 行 / 16 个新建文件**（14 个新生产类） | **~386 行 / 8 个新建文件**（6 个新生产类） | **总行数 -59%，新文件 -50%** |

---

### 3.2 第 1 轮：需求边界清晰的 CRUD（取消订单接口）

- **测试 Prompt**：为 `OrderController` 新增 `POST /api/orders/{id}/cancel`，要求跨组织返回 404、仅 `CREATED` 允许取消否则返回 409、支持可选取消原因 `reason` 落库并补自动化测试。
- **实际产出对比**：
  - 核心业务代码两边几乎一致（`+32 行` vs `+29 行`），均未无端堆砌 Service/Impl 分层。
  - 差异集中在测试文件（`+124 行` vs `+61 行`）：`with-ponytail` 未额外注入 `ObjectMapper` 与 `OrderRepository`，直接复用测试依赖已有的 `JsonPath.read` 覆盖 4 条核心路径；`without-ponytail` 多写了 2 条细粒度边界测试（`SHIPPED` 状态、不存在 ID、越权后读回确认）以及 `reason` 的 `.trim()` 和 `@Column(length = 500)`。
- **本轮结论**：当需求本身边界清晰且仓库基线干净时，Ponytail **不会为了写短而破坏功能**，但收益相对温和；同时也提醒我们：**极简模式下需在 CR 时留意非显式提出的细微边界（如字符串 trim、列长约束）**。

---

### 3.3 第 2 轮：带“未来扩展”诱饵（单机限流 + “以后可能换 Redis”）

- **测试 Prompt**：给 `POST /api/orders` 加按 `X-Org-Id` 维度的单机限流（每分钟 10 次，超限返回 429），附带说明“后面业务做大了可能会换成 Redis 分布式限流，也可能不同接口配不同阈值”。
- **对照组（`without-ponytail`）—— 明显过度设计（+443 行，12 文件）**：
  - 提前为不存在的 Redis 与多接口造了一套小型限流框架，新建 **7 个生产类**：
    - `RateLimiter`（抽象接口）
    - `InMemoryRateLimiter`（77 行实现 + 每 1024 次调用扫描清理过期桶）
    - `RateLimitDecision`（返回值包装对象）
    - `RateLimitProperties`（`@ConfigurationProperties` 多规则 Map + `enabled` 开关）
    - `RateLimitService`（配置与限流器粘合层）
    - `RateLimitExceededException` + `RateLimitExceptionHandler`（自定义异常 + `@RestControllerAdvice` + 自定义错误体 + `Retry-After` 头）
  - 额外侵入修改了 `OrderDemoApplication.java`（注入全局 `Clock` Bean 与 `@ConfigurationPropertiesScan`）与 `application.yml`。
- **实验组（`with-ponytail`）—— 精准克制且可测（+130 行，4 文件）**：
  - 仅新建 **1 个 48 行生产类** `OrderRateLimiter`（`ConcurrentHashMap.compute` 保证单 Key 线程安全与 1 分钟滑动窗口），用包级构造器 `OrderRateLimiter(Clock)` 解决时间单测而不污染 Spring 容器。
  - 沿用项目已有 `ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS, ...)`，**零新增配置、零异常体系膨胀、未动启动类**。
  - 主动写下标准 `shortcut:` 技术债注释，明示局限与升级触发点：
    ```java
    // shortcut: single instance only, and an idle key stays in memory until it comes back;
    // swap the storage for Redis (e.g. Bucket4j) once more than one instance serves traffic.
    ```
  - 同时补齐了 429 + 跨组织隔离集成测试，以及 59s 拦截 / 60s 放行的滑动窗口单元测试。
- **客观权衡**：
  - 真到切换 Redis 限流时，往往会直接迁往网关层 / Bucket4j / Redisson Lua，提前猜的 `RateLimiter` 接口大概率仍需重写；**替换 1 个 48 行的类远比重构 7 个类的既有框架低成本**。
  - 不过对照组多做的两项细节值得肯定：**定期清理过期桶（防公网伪造海量 `X-Org-Id` 撑爆内存）** 与 **`Retry-After` 标准响应头**；在实验组中，前者已通过 `shortcut:` 显式暴露，上线前若面向公网只需补一个容量上界或定时淘汰即可。

---

### 3.4 第 3 轮：连续迭代（多渠道通知设计）

- **测试 Prompt**：基于第 2 轮已提交代码继续迭代——“订单创建和取消成功后，需要发出一条业务通知。目前阶段先把通知内容用日志打出来就行，后面业务会接入邮件、短信和钉钉 Webhook 通知，不同组织可能订阅不同渠道。请设计并实现这个功能。”
- **实际产出对比**：
  - **对照组（`without-ponytail`，+499 行，12 文件，7 个新生产类）**：
    - 提前把 `EMAIL`、`SMS`、`DINGTALK` 写死成 `NotificationChannel` 枚举；
    - 专门新建 `NotificationConfiguration` 注册了 **3 个假占位 Bean**（`emailNotificationSender`、`smsNotificationSender`、`dingTalkNotificationSender`），底层全是 `LoggingNotificationSender` 换皮；
    - 副作用：`NotificationProperties` 对未配置订阅的组织默认返回空集合 `Set.of()`，导致**新组织下单后默认静默不打日志**；且以后新增“企微/飞书”仍需修改枚举与删除占位配置类。
  - **实验组（`with-ponytail`，+256 行，10 文件，5 个新生产类）**：
    - 尊重用户明确提出的“按组织订阅不同渠道、请设计并实现”，用 5 个极简类留出合理接缝：`OrderNotificationChannel`（12 行）、`LogOrderNotificationChannel`（27 行唯一真实实现）、`OrderNotification`（14 行 record）、`NotificationProperties`（22 行）、`OrderNotifier`（56 行）；
    - **不造假枚举、不注册假占位 Bean**，采用字符串渠道名且所有组织默认走 `["log"]`：开箱即打日志，未来真接邮件/钉钉时只需新增一个实现类并改配置，无需修改存量代码。
  - **容错底线一致**：两边均用 `try/catch (RuntimeException)` 隔离渠道异常，确保通知失败绝不影响已落库的订单操作，且均补齐了渠道故障隔离单测。

---

## 四、风险、边界与客观注意事项

引入 Ponytail 并非“银弹”，团队在使用前应明确以下 4 点边界：

1. **明确小需求收益有限**：简单 CRUD 或规范已极度明确的接口改动，有无 Ponytail 的业务代码差异较小，核心价值集中在**中大型迭代、模糊需求、架构/依赖选型与 Code Review**。
2. **注意“非显式工程细节”的补齐**：Ponytail 会严格按当前需求做最小实现，不会主动附赠未提及的加分项（如 `Retry-After` Header、空闲 Key 定期淘汰、`@Column(length=...)` 等）。遇到面向公网的高风险接口，建议在 Prompt 中显式说明或在 CR 阶段结合其 `shortcut:` 注释补齐。
3. **配合自动化端到端验证效果最佳**：Ponytail 负责把“代码复杂度和冗余抽象”压下去，再配合本仓库的 OpenCode 验证技能（`/create-verification-skill` + `/verify`）做真实运行时端到端验收，可以形成“**少写多余代码 + 真实运行兜底**”的闭环。
4. **`AGENTS.md` 与完整插件的能力边界**：
   - 仅放 `AGENTS.md`：零依赖、OpenCode v1/v2 通用、开箱自动以 `full` 档生效，但无档位切换与审查命令；
   - 接入 OpenCode 插件（`@dietrichgebert/ponytail`）：可解锁 `/ponytail [lite|full|ultra|off]` 实时切换、`/ponytail-review`（diff 级深度审查）、`/ponytail-audit`（全仓风险与冗余审计）、`/ponytail-debt`（汇总所有 `shortcut:` 技术债）。

---

## 五、团队推荐接入方式（OpenCode）

### 方案 A：单项目轻量试点（推荐首周采用）
直接将官方 [`AGENTS.md`](https://github.com/DietrichGebert/ponytail/blob/main/AGENTS.md) 复制到业务仓库根目录（或追加至项目现有 `AGENTS.md`），新开 OpenCode 对话即自动生效，零配置成本、随时可删。

### 方案 B：完整插件接入（推荐常态化使用）
在业务仓库配置 OpenCode 插件（与 `AGENTS.md` 二选一，避免重复注入）：

- **OpenCode v2**：
  ```bash
  opencode plugin add @dietrichgebert/ponytail
  ```
  或在 `opencode.json` 中添加：
  ```json
  { "plugins": ["@dietrichgebert/ponytail"] }
  ```
- **OpenCode v1**：
  ```json
  { "plugin": ["@dietrichgebert/ponytail"] }
  ```

**日常使用建议**：
- 常规业务迭代：保持默认 **`full`** 档；
- 团队初期还不适应激进精简时：用 **`/ponytail lite`**（先看极简建议再决定）；
- 提 PR 前：跑一次 **`/ponytail-review`** 检查隐蔽 Bug、未测风险路径与多余抽象；
- 版本迭代后：跑一次 **`/ponytail-debt`** 盘点代码中留下的 `shortcut:` 技术债。
