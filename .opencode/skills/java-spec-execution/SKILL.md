---
name: java-spec-execution
description: "Java Spec 编码执行协议（供 java-coder 子 Agent 加载）。定义如何读取 CONSTITUTION.md、spec.md 与 tasks.md，按 Java 分层顺序逐块编码与自测、执行 Maven 确定性验证门禁、处理评审打回修复以及输出 impl-summary.md。"
license: MIT
compatibility: opencode
metadata:
  category: java-coding
---

# Java Spec 编码执行协议

本技能定义从契约到通过确定性门禁的完整编码流水线。编码风格与克制原则见 `java-anti-slop`，测试写法见 `java-unit-testing`。

## 1. 动笔前的上下文盘点（读透再改）

1. 读取 `CONSTITUTION.md`、`spec.md`、`tasks.md`，并同步检查仓库根目录与受影响子模块下是否存在团队规范文件（`AGENTS.md`、`AGENT.md`、`RULE.md`、`CLAUDE.md`、`.opencode/rules/**/*.md`），将其中与本次改动相关的硬性规则纳入执行约束。
2. 读取 `tasks.md` 涉及的全部目标文件及其同包相邻类，摸清本仓库既有命名、注解、异常抛出、日志格式与调用链。
3. 盘点影响面：用代码搜索定位被修改方法的全部调用方、已有单测与 Mapper XML，确保改动后所有调用方仍编译并通过测试。
4. 若发现 `spec.md` 存在与现状代码冲突的假设，立刻停止并回报 `STATUS: BLOCKED`。

## 2. 按任务逐块实施（自底向上）

严格按 `tasks.md` 顺序逐条推进（典型顺序：契约/DTO/Enum → Mapper/SQL → Service + 单测 → Controller）：

1. 对当前 Task，按 `java-anti-slop` 的 7 阶决策梯写出最小完整实现；核心业务逻辑优先写对应单测（红 → 绿）验证 `spec.md` 中的每条 AC。
2. 完成该 Task 后，立即执行其对应的定向验证命令（如 `mvn -pl <module> -am test -Dtest=<TestClass>`）。
3. 验证通过后，将 `tasks.md` 中该任务由 `- [ ]` 更新为 `- [x]`，再进入下一条任务。
4. 测试失败时先排查业务实现与夹具设置，保留真实断言与业务异常；仅当测试夹具本身与新 Spec 契约冲突时才同步更新测试并记录原因。

## 3. 评审打回修复模式（Fix Pass）

当主会话带着 `java-reviewer` 的 P0/P1 问题清单再次派发时：
1. 逐条核实问题对应的 `文件:行号` 与根因；
2. 做精准最小修复，并为每个修复的缺陷补充回归单元测试用例（确保该 Bug 无法复发）；
3. 重跑全量门禁，在 `impl-summary.md` 底部追加本轮修复记录（问题编号 → 修改点 → 新增回归测试）。

## 4. 交付前确定性门禁（全部满足才算完成）

1. 运行 `CONSTITUTION.md` 定义的全量编译与单元测试命令（如 `mvn test`），确认退出码为 `0` 且无失败/错误用例。
2. 若项目配置了 Checkstyle / SpotBugs / PMD 等静态检查插件，同步执行并清零新增告警。
3. 运行 `git status` 与 `git diff --stat`，逐文件核对：
   - 全部变更均在任务或修复范围内；
   - `pom.xml` 无未经 Spec 批准的新增依赖；
   - 无残留调试日志、临时文件或注释掉的死代码。
4. 生成或更新 `<CHANGE_DIR>/impl-summary.md`，包含：
   - **任务完成情况**：对应 `tasks.md` 勾选汇总与每条 AC 的实现落点（`文件:方法`）；
   - **变更文件清单**：按模块列出新增/修改文件与一句话说明；
   - **确定性门禁实录**：实际执行的命令、通过的测试类与用例数；
   - **已知偏差或风险提示（1~2 行）**：诚实说明未覆盖的场景（如需要真实 MySQL/RocketMQ 的端到端链路留待 `/verify`）或任何 `shortcut:` 标记。
