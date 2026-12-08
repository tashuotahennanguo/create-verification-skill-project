---
name: java-unit-testing
description: "Java 单元测试编写规范（供 /gen-tests 的 java-tester 子 Agent 或用户显式要求补齐单元测试时使用；/spec-dev 默认编码阶段的 java-coder 不加载本技能）。推行 JUnit 5 + Mockito + AssertJ 行为级与无副作用断言、@DisplayName(\"AC-x: ...\") 追溯标注，杜绝镜像测试与假断言。"
license: MIT
compatibility: opencode
metadata:
  category: java-testing
---

# Java 单元测试编写规范

编写轻量、快速、精准验证业务行为的单元测试，让测试成为重构、评审与 CR 审阅台实证核验的可靠安全网。

## 1. 技术栈、命名与 AC 追溯标注

- 优先沿用 `CONSTITUTION.md` 与同模块现有测试类风格（如 JUnit 5 + `@ExtendWith(MockitoExtension.class)` + AssertJ `assertThat` / `assertThatThrownBy`）。
- 优先使用构造器直接实例化被测 `Service`（纯单元测试毫秒级执行，仅在必须验证 Web 路由/`@Valid`/拦截器或复杂 SQL 语义时才使用 Spring 切片测试）。
- **测试方法命名**采用清晰三段式：`methodName_whenCondition_expectedOutcome`，例如：
  `updateRemark_whenOrderBelongsToOtherUser_throwsForbiddenWithoutUpdatingDb`。
- **强制 AC 追溯标注（供脚本自动核验）**：每个对应 Spec 验收标准的 `@Test` 方法必须带 `@DisplayName("AC-x: <中文行为描述>")`（跨多条 AC 时写 `@DisplayName("AC-1, AC-6: ...")`）。这样 `reviewdeck_local.py` 可以直接从源码与 Surefire XML 交叉核验每条 AC 是否真实执行并通过，无需依赖人工手填。

## 2. 真 Red→Green 先测后写与必须覆盖的 4 类用例（对齐 Spec AC）

写核心业务代码前，先从 `spec.md` 的 Given-When-Then 与编码前故障路径预演推导出测试用例，并严格走 **Red→Green** 两拍（先在空骨架/旧实现上运行一次定向测试，确认编译通过且新用例**真实失败**，再写实现跑绿；**严禁通过放宽断言、删 `verify(never())` 或加 `@Disabled` 凑绿**）：

1. **正常主路径**：断言返回值关键字段 + 断言落库/外部调用传入的真实参数（使用 `ArgumentCaptor` 或精确参数校验，而非仅 `verify(mapper).update(any())`）。
2. **权限与状态机拦截**：跨用户越权、非法状态、特殊保护标记（如 `VIP_LOCKED`）等场景，断言抛出精确 `BizException` 及 `ErrorCode`。
3. **无副作用断言**：任何校验失败/拦截/风控拒绝/只读预览分支，均用 `verify(..., never())` 明确断言未触发数据库写操作、未扣库存、未发 RPC/MQ。
4. **边界与并发失败路径**：空输入、超长/越界值、数值边界（等于上限 vs 超出上限）、数据库条件更新返回 `0`（模拟并发冲突/库存不足）或下游抛异常时的补偿行为。

## 3. 克制原则（避免低价值测试噪音）

- 聚焦有分支、计算、校验、状态流转、补偿逻辑的类；不为纯 Lombok Entity/DTO 的 getter/setter 或无逻辑透传代码写凑数测试。
- 每条测试聚焦一个行为假设，准备最小测试夹具，保证测试失败时一眼定位坏在哪里。
- 修复评审打回的 Bug 时，必须**先补一条能稳定复现该 Bug 的回归测试**（标注对应问题编号如 `@DisplayName("Fix F-1: ...")`），运行一次确认红灯复现后再修复代码使其变绿。
