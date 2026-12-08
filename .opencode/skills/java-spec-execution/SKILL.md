---
name: java-spec-execution
description: "Java Spec 编码执行协议（供 java-coder 子 Agent 加载，同时作为全流程团队规范自动发现的唯一权威定义）。定义按阶段懒加载技能、对照已确认 AC 与故障路径直接实现生产代码（不新增任何测试用例）、3 次失败熔断、按需分 Phase 交接、MODE: FIX 定点修复与保障存量测试回归的交付门禁。"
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
- **交付前自检阶段**：加载 `java-backend-pitfalls`（仅按本次改动实际触及的层级激活对应分区）；
- **`MODE: FIX` 场景**：仅聚焦本技能 §3 与 §4.2，无需重读无关规范。
- **不加载测试编写技能**：编码与修复阶段均不新增测试用例，不加载 `java-unit-testing`。

### 1.3 契约、Phase 交接与源码盘点
1. **唯一编码契约**：以 `<CHANGE_DIR>/ai/spec.md` 与 `ai/tasks.md` 为主（若指定 `PHASE`，明确本轮只负责该 Phase 边界）；`<CHANGE_DIR>/design.md` 仅在需要追溯 `D-n` / `B-n` 背景时按需查阅。**严格禁止修改 `design.md` 与 `ai/spec.md`**。
2. **Phase 交接承接（`Phase >= 2` 必做）**：先读取 `<CHANGE_DIR>/ai/impl-summary.md` 的 **§1《实现决策日志》** 与 **§3《Phase 交接备忘》**，继承前序 Phase 的真实签名微调、隐式决策与环境踩坑备注。
3. **按锚点直达源码（少做重复 grep）**：优先按 `ai/spec.md` §1.1 提供的**文件路径、行号锚点与已盘点调用方**直接读取目标代码区段，不要对已列出锚点与调用方的文件重复做全仓搜索；仅当新增文件需要对齐同包风格，或修改公共签名且 §1.1 未列出调用方时，才补做最小范围定向搜索。
4. **冲突即停**：若实读源码后发现 `ai/spec.md` 与现状代码或表结构存在实质矛盾，立即停手并返回 `STATUS: BLOCKED`（附冲突文件、行号与建议）。

---

## 2. 按任务逐块实施（`MODE: IMPLEMENT`）

严格按 `ai/tasks.md` 顺序推进，**仅编写/修改生产代码，不新增任何测试用例**：

### 2.1 对照已确认验证用例与故障路径预检
动笔写核心 Service 代码前，逐条核对 `ai/spec.md` §3 中（继承自 `design.md` §2 人工已确认的）`AC-1..N` 与以下故障边界，确保所有路径都在生产代码中落地：
- **正常主路径与无副作用拦截**：核对权限校验、状态机校验、输入/数值边界校验均位于写库、扣库存、发 RPC/MQ 之前，拦截路径零副作用；
- **强/弱依赖与降级策略**：明确外部/第三方调用属于**强依赖**（失败快速阻断）还是**弱依赖**（第三方超时/宕机时 `try-catch` 降级兜底并打告警日志，绝不拖垮本系统现有主流程），并核对连接/读取超时、非幂等防误重试与隔离策略；
- **回滚与补偿边界**：每一步外部调用/写库抛业务异常、超时或运行时异常时，上游已成功步骤如何回滚或补偿；明确区分**确定性业务拒绝**（下游已回滚，**不得误触发补偿**）与**结果不确定/下游可能已提交**（按幂等键补偿）；
- **批量与线程池边界**：批量读写/异步执行是否限制单批上限、使用显式有界隔离线程池（防 OOM 或拖垮公共池）。

### 2.2 克制编码与整批统一编译（不新增测试、不逐任务反复编译）
1. **按锚点连续实现**：按 `ai/tasks.md` 顺序与 `ai/spec.md` §1.1 行号锚点直达目标区段，遵循 `java-anti-slop` 的 7 阶决策梯连续写出本批（或本 Phase）全部任务的最小完整生产代码，每完成一个任务即勾选 `ai/tasks.md` `[x]`；严禁新建测试文件或向既有测试类追加 `@Test` 用例。
2. **整批统一编译 1 次**：**不在每个 Task 中途重复执行 `mvn test-compile`**（避免 Maven 反复冷启动及跨任务半成品误报错），待本批（或本 Phase）全部代码改动完成后，在 §4 门禁阶段统一执行 1 次受影响模块编译检查。

### 2.3 多模块 Maven 与 Shell 命令适配
- 仅验证单模块及其上游依赖编译时，使用：
  ```powershell
  mvn -pl <module> -am test-compile
  ```
- **禁止无故跑全仓全量 `mvn test`**：最终门禁仅对受影响模块执行 `test-compile`；仅当本次修改的类已有对应存量测试类时，定向运行该测试类（`-am` 会连带构建无测试类的共享模块，须附加 `-Dsurefire.failIfNoSpecifiedTests=false`；Windows PowerShell 下 `-D` 参数整体加双引号）：
  ```powershell
  mvn -pl <module> -am test "-Dtest=<AffectedTest1>,<AffectedTest2>" "-Dsurefire.failIfNoSpecifiedTests=false"
  ```

### 2.4 编译与存量测试失败诊断及 3 次熔断协议
- 编译或存量测试失败时，优先排查生产代码实现；**仅当修改既有方法签名导致存量单测编译失败时**，才对受影响的存量单测做最小签名适配并在 `ai/impl-summary.md` 说明原因；**严禁通过放宽断言、删除 `verify(..., never())` 或加 `@Disabled` 凑绿**。
- **2 次停手重审**：同一编译或存量测试报错连续修复 **2 次仍失败**时，暂停改代码，先重读完整异常堆栈、相关源码与 `ai/spec.md` 条款，重新提出根因假设再动手。
- **3 次熔断上报**：同一阻塞问题连续 **3 次**无法在不违背 Spec 的前提下通过，立即停止修改并返回 `STATUS: BLOCKED`（附完整错误摘要与定位分析），避免盲目打补丁污染工作区。

---

## 3. 评审打回 / 人工修订模式（`MODE: FIX`）

当主会话带着 `java-reviewer` 的 P0/P1 问题清单或人工 CR 修改指令以 `MODE: FIX` 派发时：
1. **极简上下文**：仅读取问题清单指向的目标文件、关联调用方、`ai/spec.md` 相关条款及 `<CHANGE_DIR>/ai/impl-summary.md`；严禁顺手重构或修改清单范围外文件。
2. **最小定点修复（不新增测试）**：逐条核实 `文件:行号` 与根因 → 对生产代码做最小定点修复（严禁新建或追加测试用例）。
3. **定向回归与追加记录**：跑通最终门禁（§4.2，受影响模块编译 + 仅跑直接关联的存量测试类，不跑全量 `mvn test`），在 `<CHANGE_DIR>/ai/impl-summary.md` 顶部更新门禁实录，并在 **§4《修复前后对照表》** 追加本轮修复行（严格保持模板章节号不变）。

---

## 4. Phase 交接与交付前门禁

### 4.1 非最终 Phase 交接（仅超大需求分批派发且还有后续 Phase 时）
1. 确认本 Phase 所有任务在 `ai/tasks.md` 已勾选 `[x]`，并统一跑通 1 次本 Phase 涉及模块的 `mvn -pl <module> -am test-compile`；
2. 核对 `git status --short`，确保仅触及本 Phase 范围文件、未新增测试文件且未改动 `design.md`/`ai/spec.md`/`pom.xml`；
3. 按 [`references/impl-summary-template.md`](references/impl-summary-template.md) 创建或增量更新 `<CHANGE_DIR>/ai/impl-summary.md`（状态标 `PHASE <k> DONE`，务必写清 **§1《实现决策日志》** 与 **§3《Phase 交接备忘》** 供下一 Phase 首读）；
4. 返回 `STATUS: PHASE <k> DONE`（最终门禁留待最终 Phase 统一执行）。

### 4.2 最终交付门禁（单次派发 / 最终 Phase / `MODE: FIX` 必跑）
1. **AC 逐条行号核对与 Pitfalls 自检**：
   - 对照 `design.md` §2 / `ai/spec.md` §3 的每条 `AC-1..N` 逐条复核生产代码逻辑，并记录每条 `AC` 对应的精确 `文件:行号` 准备写入 `ai/impl-summary.md` §0；
   - 按本次改动触及的层对照 `java-backend-pitfalls`（`TX/SQL/CONC/SEC/JAVA`）逐项自检；
   - 若触及表结构或 SQL 变更，额外交叉核对 **Entity 字段 ↔ Mapper XML/注解 SQL ↔ `sql/init.sql` ↔ `sql/migration_*.sql`** 四方列名、类型与默认值完全一致。
2. **最终定向编译与受影响存量测试（不跑全量 `mvn test`）**：
   - 在**最后一次代码改动之后**，运行受影响模块编译检查（`mvn -pl <受影响模块> -am test-compile`；跨公共契约模块改动公共签名时运行 `mvn test-compile` 确保全仓编译无断链），确认退出码 `0`；
   - **仅当本次修改的生产类已有对应的存量测试类时**，定向运行这些受影响的存量测试类（如 `mvn -pl <module> -am test "-Dtest=<ExistingTest>" "-Dsurefire.failIfNoSpecifiedTests=false"`），确认 0 失败 0 错误 0 跳过并保留 `target/surefire-reports/TEST-*.xml`；若无对应存量测试类，直接以编译通过作为门禁，**不要跑全量 `mvn test`**；
   - 若项目配置了 Checkstyle / SpotBugs / PMD 等静态检查插件，同步执行并清零新增告警。
3. **工作区与新增文件全量核对**：
   - 必须同时运行 `git status --short`（覆盖 untracked 新增文件，弥补 `git diff --stat` 漏统计新文件）与 `git diff --stat`，逐文件核对：全部改动均在任务/修复范围内、**未新增任何测试文件**、`pom.xml` 无未经批准依赖、`design.md`/`ai/spec.md` 未被修改、无残留调试日志或死代码；**严禁执行任何 Git 写历史/暂存/清理命令**。
4. **精简交接单落盘（必填 §0 AC 落地对照表）**：
   - 严格按 [`references/impl-summary-template.md`](references/impl-summary-template.md) 写入或增量更新 `<CHANGE_DIR>/ai/impl-summary.md`（保持精简 25~45 行，必填 **§0《AC 落地对照表》** 与门禁实录、§1《实现决策日志》、§2《已知未验证项与偏差》及按需的 §3/§4，不重复罗列任务表或文件全表）。
