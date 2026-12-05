---
name: java-unit-testing
description: "Java 单元测试编写规范（供 java-coder 编写高质量 JUnit 5 + Mockito + AssertJ 单测）。确保每条 Spec 验收标准均有行为级断言与无副作用校验，杜绝凑数测试与假断言。"
license: MIT
compatibility: opencode
metadata:
  category: java-testing
---

# Java 单元测试编写规范

编写轻量、快速、精准验证业务行为的单元测试，让测试成为重构与评审的可靠安全网。

## 1. 技术栈与命名对齐

- 优先沿用 `CONSTITUTION.md` 与同模块现有测试类风格（如 JUnit 5 + `@ExtendWith(MockitoExtension.class)` + AssertJ `assertThat` / `assertThatThrownBy`）。
- 优先使用构造器直接实例化被测 `Service`（纯单元测试毫秒级执行，仅在必须验证 Web 路由/`@Valid`/拦截器或复杂 SQL 语义时才使用 Spring 切片测试）。
- 测试方法命名采用清晰三段式：`methodName_whenCondition_expectedOutcome`，例如：
  `updateRemark_whenOrderBelongsToOtherUser_throwsForbiddenWithoutUpdatingDb`。

## 2. 必须覆盖的 4 类用例（对齐 Spec AC）

对照 `spec.md` 的每条 `AC`，为非平凡业务逻辑编写对应测试：
1. **正常主路径**：断言返回值关键字段 + 断言落库/外部调用传入的真实参数（使用 `ArgumentCaptor` 或精确参数校验，而非仅 `verify(mapper).update(any())`）。
2. **权限与状态机拦截**：跨用户越权、非法状态、特殊保护标记（如 `VIP_LOCKED`）等场景，断言抛出精确 `BizException` 及 `ErrorCode`。
3. **无副作用断言**：任何校验失败/拦截/风控拒绝分支，均用 `verify(..., never())` 明确断言未触发数据库写操作、未扣库存、未发 RPC/MQ。
4. **边界与并发失败路径**：如空输入、超长/越界值、数据库条件更新返回 `0`（模拟并发冲突/库存不足）时的补偿或异常行为。

## 3. 克制原则（避免低价值测试噪音）

- 聚焦有分支、计算、校验、状态流转、补偿逻辑的类；不为纯 Lombok Entity/DTO 的 getter/setter 或无逻辑透传代码写凑数测试。
- 每条测试聚焦一个行为假设，准备最小测试夹具，保证测试失败时一眼定位坏在哪里。
- 修复评审打回的 Bug 时，必须先补一条能稳定复现该 Bug 的回归测试，再修复代码使其变绿。
