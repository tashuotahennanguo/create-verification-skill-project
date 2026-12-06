---
name: java-spec-execution
description: "Java Spec 编码执行协议（供 java-coder 子 Agent 加载，同时作为全流程团队规范自动发现的唯一权威定义）。定义先测后写实施、任务状态维护、Pitfalls 自检、Maven 确定性门禁、修复对照记录与含《实现决策日志》的 impl-summary.md。"
license: MIT
compatibility: opencode
metadata:
  category: java-coding
---

# Java Spec 编码执行协议

本技能定义从契约到通过确定性门禁的完整编码流水线，同时承载全流程**团队规范自动发现规则（Single Source of Truth）**。编码风格见 `java-anti-slop`，测试写法见 `java-unit-testing`，自检红线见 `java-backend-pitfalls`。

## 1. 动笔前的上下文盘点（读透再改）

### 1.1 团队规范自动发现规则（全流程唯一权威定义）
扫描仓库根目录与本次受影响子模块/父级目录，收集所有存在的规范文件：
- `CONSTITUTION.md`、`AGENTS.md`、`AGENT.md`（含小写 `agent.md`）、`RULE.md`、`CLAUDE.md`
- `.opencode/rules/**/*.md`（如有）
- **优先级**：若多份规范对同一约束存在冲突，**越靠近改动文件的局部规范优先级越高**；仅提取与本次受影响模块/层级相关的硬性约束，跳过无关模块规则避免上下文稀释。

### 1.2 源码与影响面盘点
1. 读取 `<CHANGE_DIR>/design.md`（关注 `D-n` 决策卡与 `B-n` 行为变化）、`spec.md` 与 `tasks.md`（若为分批派发，明确本轮负责的 `Phase` 边界）。
2. 读取 `tasks.md` 涉及的全部目标文件及其同包相邻类，摸清既有命名、注解、异常抛出、日志格式与调用链。
3. 用代码搜索定位被修改公共方法/DTO 的全部调用方、已有单测与 Mapper XML，确保改动后所有调用方均兼容且通过测试。
4. 若发现 `spec.md` 与现状代码或表结构存在实质矛盾，立刻停止并回报 `STATUS: BLOCKED`。

## 2. 按任务逐块实施（自底向上 + 先测后写）

严格按 `tasks.md` 顺序逐条推进（典型顺序：契约/DTO/Enum → Mapper/SQL → Service + 单测 → Controller）：

1. **核心业务逻辑必须先测后写（防镜像测试）**：
   - 针对核心 Service 任务，先依据 `spec.md` 的 Given-When-Then 写出覆盖**正常主路径 + 关键拦截/异常分支**的单元测试，并在测试上按 `java-unit-testing` 标注 `@DisplayName("AC-x: ...")`；
   - 再按 `java-anti-slop` 的 7 阶决策梯写出最小完整业务实现使单测由红变绿（杜绝先写实现再照着实现凑镜像断言）。
2. 完成当前 Task 后，立即运行对应定向验证命令（如 `mvn -pl <module> -am test -Dtest=<TestClass> -Dsurefire.failIfNoSpecifiedTests=false`）。
3. 验证通过后，立即将 `tasks.md` 中该任务由 `- [ ]` 更新为 `- [x]`，再进入下一条任务。
4. 测试失败时先排查业务实现与夹具设置，保留真实断言与业务异常；仅当旧夹具与新 Spec 契约明确冲突时才同步更新并记录原因。

## 3. 评审打回 / 人工修订模式（Fix Pass）

当主会话带着 `java-reviewer` 的 P0/P1 问题清单或人工 CR 修改指令再次派发时：
1. 逐条核实问题对应的 `文件:行号` 与根因；
2. 先补一条能稳定复现该缺陷的回归单元测试，再做精准最小修复使其变绿；
3. 重跑全量 `mvn test`，在 `impl-summary.md` 底部追加本轮 **《修复前后对照表》**：
   `| 问题编号 | 修复位置（文件:行号） | 修复前 → 修复后 | 新增回归测试名 |`

## 4. 交付前确定性门禁（全部满足才算完成）

1. **Pitfalls 交付前自检**：按本次改动触及的层对照 `java-backend-pitfalls`（`TX-01..04` / `SQL-01..04` / `CONC-01..04` / `SEC-01..03` / `JAVA-01..03`）逐项过一遍，把明显坑点消灭在进入 Reviewer 之前。
2. **全量编译与单测**：运行 `CONSTITUTION.md` 定义的全量测试命令（如 `mvn test`），确认退出码为 `0`、0 失败 0 错误，且**保留 `target/surefire-reports/TEST-*.xml`** 供后续 `reviewdeck_local.py` 做脚本实证核验。
3. 若项目配置了 Checkstyle / SpotBugs / PMD 等静态检查插件，同步执行并清零新增告警。
4. 运行 `git status` 与 `git diff --stat`，逐文件核对：全部改动均在任务范围内、`pom.xml` 无未经批准依赖、无残留调试日志/死代码；**严禁执行 `git commit/push/reset/stash`**。
5. 生成或更新 `<CHANGE_DIR>/impl-summary.md`，必须包含以下 6 个区块：
   - **任务完成情况**：`tasks.md` 勾选汇总；
   - **变更文件清单**：按模块列出新增/修改文件与一句话说明；
   - **设计决策落地映射**：`D-n / B-n` → `文件:方法` → 对应验证单测；
   - **实现决策日志（Implicit Decisions，必选）**：凡 `spec.md` 未写死、由编码期自行拍板的边界策略/补偿条件/空值处理/复用取舍，按表逐条列出：
     `| 编号 | 位置（文件:行号） | 决定 | 理由 | 备选方案 |`
     （若确实零隐式决策，写明“全部实现均由 spec.md 显式锁定，无隐式拍板”。）
   - **AC 映射与确定性门禁实录**：实际执行的命令、通过的测试类与用例数；
   - **已知偏差或未验证项（1~3 行）**：诚实说明未覆盖场景（如真实 MySQL/RocketMQ 留待 `/verify`）或 `shortcut:` 标记。
