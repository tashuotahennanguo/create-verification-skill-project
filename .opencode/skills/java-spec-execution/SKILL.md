---
name: java-spec-execution
description: "Java Spec 编码执行协议（供 java-coder 子 Agent 加载，同时作为全流程团队规范自动发现的唯一权威定义）。定义按阶段懒加载技能、编码前故障路径预演、真 Red→Green 先测后写、3 次失败熔断、分 Phase 交接、MODE: FIX 定点修复与精简版 impl-summary.md 交付门禁。"
license: MIT
compatibility: opencode
metadata:
  category: java-coding
---

# Java Spec 编码执行协议

本技能定义从契约到通过确定性门禁的完整编码流水线，同时承载全流程**团队规范自动发现规则（Single Source of Truth）**。交接单模板见 [`references/impl-summary-template.md`](references/impl-summary-template.md)。

## 1. 动笔前盘点与按需技能加载

### 1.1 团队规范自动发现规则（全流程唯一权威定义）
扫描仓库根目录与本次受影响子模块/父级目录，收集所有存在的规范文件：
- `CONSTITUTION.md`、`AGENTS.md`、`AGENT.md`（含小写 `agent.md`）、`RULE.md`、`CLAUDE.md`
- `.opencode/rules/**/*.md`（如有）
- **优先级**：若多份规范对同一约束存在冲突，**越靠近改动文件的局部规范优先级越高**；仅提取与本次受影响模块/层级相关的硬性约束，跳过无关模块规则避免上下文稀释。

### 1.2 技能按阶段加载节奏（Just-in-Time）
为防止启动期一次性塞入过多重叠规则导致注意力稀释，按执行阶段按需加载：
- **盘点与编码阶段**：加载本技能 + `java-anti-slop`（`SLOP-01..06`）；
- **编写单测阶段**：加载 `java-unit-testing`；
- **交付前自检阶段**：加载 `java-backend-pitfalls`（仅按本次改动实际触及的层级激活对应分区）。
- **`MODE: FIX` 场景**：仅聚焦本技能 §3 与 §4.2，以及 `java-unit-testing` 回归测试约定，无需重读无关规范。

### 1.3 契约、Phase 交接与源码盘点
1. **唯一编码契约**：以 `<CHANGE_DIR>/ai/spec.md` 与 `ai/tasks.md` 为主（若指定 `PHASE`，明确本轮只负责该 Phase 边界）；`<CHANGE_DIR>/design.md` 仅在需要追溯 `D-n` / `B-n` 背景时按需查阅。**严格禁止修改 `design.md`、`ai/spec.md`、`ai/base.txt`**。
2. **Phase 交接承接（`Phase >= 2` 必做）**：先读取 `<CHANGE_DIR>/ai/impl-summary.md` 的 **§1《实现决策日志》** 与 **§3《Phase 交接备忘》**，继承前序 Phase 的真实签名微调、隐式决策与环境踩坑备注。
3. **源码与调用面盘点**：读取 `ai/tasks.md` 涉及的全部目标文件及同包相邻类，用代码搜索定位被修改公共方法/DTO 的全仓调用方、已有单测与 Mapper XML。
4. **冲突即停**：若实读源码后发现 `ai/spec.md` 与现状代码或表结构存在实质矛盾，立即停手并返回 `STATUS: BLOCKED`（附冲突文件、行号与建议）。

---

## 2. 按任务逐块实施（`MODE: IMPLEMENT`）

严格按 `tasks.md` 顺序自底向上推进（契约/DTO/Enum → Mapper/SQL → Service + 单测 → Controller）：

### 2.1 编码前故障路径预演（Failure-Mode Pre-check）
凡涉及**写库 + 外部/第三方调用（OpenFeign RPC / HTTP / SDK / MQ / 缓存）**、**批量/异步任务**或**跨步骤状态流转**的核心 Service 任务，在动笔写测试与业务代码前，先用 3~5 行列出异常与稳定性预演：
- **强/弱依赖与降级策略**：明确外部/第三方调用属于**强依赖**（失败快速阻断）还是**弱依赖**（第三方超时/宕机时 `try-catch` 降级兜底并打告警日志，绝不拖垮本系统现有主流程），并核对连接/读取超时、非幂等防误重试与隔离策略；
- **回滚与补偿边界**：每一步外部调用/写库抛业务异常、超时或运行时异常时，上游已成功步骤如何回滚或补偿；明确哪些属于**确定性业务拒绝**（下游已回滚，**不得误触发补偿**），哪些属于**结果不确定/下游可能已提交**（必须按幂等键补偿）；
- **批量与线程池边界**：批量读写/异步执行是否限制单批上限、使用显式有界隔离线程池（防 OOM 或拖垮公共池）；
- 将关键故障与降级路径同步纳入紧随其后的单元测试用例，把补偿、超时雪崩与竞态漏点消灭在编码之前。

### 2.2 真 Red→Green 先测后写（防镜像测试）
1. **先写测试并验证红灯（RED）**：
   - 针对核心 Service 任务，先按 `spec.md` 的 Given-When-Then 与 §2.1 的故障预演，写出覆盖**正常主路径 + 权限/状态拦截 + 无副作用 `verify(never())` + 故障/并发边界**的单元测试，并在每个 `@Test` 上按 `java-unit-testing` 标注 `@DisplayName("AC-x: ...")`；
   - 保留最小方法骨架（例如空抛 `UnsupportedOperationException` 或尚未修改的旧实现），运行一次定向单测，**确认测试代码编译通过且新用例真实失败（RED）**（证明测试能有效抓出缺失行为）。
2. **再写最小实现跑绿（GREEN）**：
   - 按 `java-anti-slop` 的 7 阶决策梯写出最小完整业务实现，重跑定向单测直至全部通过（GREEN）。
3. **即时勾选**：定向验证通过后，立即将 `tasks.md` 中该任务由 `- [ ]` 更新为 `- [x]`，再进入下一条任务。

### 2.3 多模块 Maven 与 Shell 命令适配
- 使用 `-pl <module> -am` 定向跑单测时，`-am` 会连带构建共享模块（如无同名测试类的 `order-common`），**必须附加 `-Dsurefire.failIfNoSpecifiedTests=false`**；
- 在 Windows PowerShell 环境下，`-D` 参数整体加引号，避免被拆词：
  ```powershell
  mvn -pl <module> -am test "-Dtest=<TestClass>" "-Dsurefire.failIfNoSpecifiedTests=false"
  ```

### 2.4 测试失败诊断与 3 次熔断协议
- 测试或编译失败时，优先排查业务实现与夹具设置，**严禁通过放宽断言、删除 `verify(..., never())` 或加 `@Disabled` 凑绿**；仅当旧夹具与新 Spec 契约明确冲突时才同步更新并在交接单说明原因。
- **2 次停手重审**：同一编译或测试报错连续修复 **2 次仍失败**时，暂停改代码，先重读完整异常堆栈、相关源码与 `spec.md` 条款，重新提出根因假设再动手。
- **3 次熔断上报**：同一阻塞问题连续 **3 次**无法在不违背 Spec 的前提下通过，立即停止修改并返回 `STATUS: BLOCKED`（附完整错误摘要与定位分析），避免盲目打补丁污染工作区。

---

## 3. 评审打回 / 人工修订模式（`MODE: FIX`）

当主会话带着 `java-reviewer` 的 P0/P1 问题清单或人工 CR 修改指令以 `MODE: FIX` 派发时：
1. **极简上下文**：仅读取问题清单指向的目标文件、关联调用方、对应测试类、`ai/spec.md` 相关条款及 `<CHANGE_DIR>/ai/impl-summary.md`；严禁顺手重构或修改清单范围外文件。
2. **先红后绿回归**：逐条核实 `文件:行号` 与根因 → 先补一条带 `@DisplayName("Fix <编号>: ...")` 的回归单测并运行确认能稳定复现缺陷（RED） → 做最小定点修复使其变绿（GREEN）。
3. **全量复测与追加记录**：跑通最终门禁（§4.2），在 `<CHANGE_DIR>/ai/impl-summary.md` 顶部更新门禁实录，并在 **§4《修复前后对照表》** 追加本轮修复行（严格保持模板章节号不变）。

---

## 4. Phase 交接与交付前门禁

### 4.1 非最终 Phase 交接（仅分批派发且还有后续 Phase 时）
1. 确认本 Phase 所有任务在 `ai/tasks.md` 已勾选 `[x]`，并跑通本 Phase 对应的定向编译/单测命令；
2. 核对 `git status --short`，确保仅触及本 Phase 范围文件且未改动 `design.md`/`ai/spec.md`/`ai/base.txt`/`pom.xml`；
3. 按 [`references/impl-summary-template.md`](references/impl-summary-template.md) 创建或增量更新 `<CHANGE_DIR>/ai/impl-summary.md`（状态标 `PHASE <k> DONE`，务必写清 **§1《实现决策日志》** 与 **§3《Phase 交接备忘》** 供下一 Phase 首读）；
4. 返回 `STATUS: PHASE <k> DONE`（全量 `mvn test` 留待最终 Phase 统一执行）。

### 4.2 最终交付门禁（单次派发 / 最终 Phase / `MODE: FIX` 必跑）
1. **Pitfalls 与四方一致性自检**：
   - 按本次改动触及的层对照 `java-backend-pitfalls`（`TX/SQL/CONC/SEC/JAVA`）逐项自检；
   - 若触及表结构或 SQL 变更，额外交叉核对 **Entity 字段 ↔ Mapper XML/注解 SQL ↔ `sql/init.sql` ↔ `sql/migration_*.sql`** 四方列名、类型与默认值完全一致。
2. **最终全量编译与单测**：
   - 在**最后一次源码/测试改动之后**运行 `CONSTITUTION.md` 定义的全量测试命令（如 `mvn test`），确认退出码 `0`、0 失败 0 错误 0 跳过，并**保留 `target/surefire-reports/TEST-*.xml`** 供后续 `reviewdeck_local.py` 做脚本实证核验；
   - 若项目配置了 Checkstyle / SpotBugs / PMD 等静态检查插件，同步执行并清零新增告警。
3. **工作区与新增文件全量核对**：
   - 必须同时运行 `git status --short`（覆盖 untracked 新增文件，弥补 `git diff --stat` 漏统计新文件）与 `git diff --stat`，逐文件核对：全部改动均在任务/修复范围内、`pom.xml` 无未经批准依赖、`design.md`/`ai/spec.md`/`ai/base.txt` 未被修改、无残留调试日志或死代码；**严禁执行任何 Git 写历史/暂存/清理命令**。
4. **精简交接单落盘**：
   - 严格按 [`references/impl-summary-template.md`](references/impl-summary-template.md) 写入或增量更新 `<CHANGE_DIR>/ai/impl-summary.md`（保持精简 20~40 行，聚焦门禁实录、§1《实现决策日志》、§2《已知未验证项与偏差》及按需的 §3/§4，不重复罗列任务表、文件全表或 AC 全表）。
