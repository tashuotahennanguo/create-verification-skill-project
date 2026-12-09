---
name: java-spec-execution
description: "Java Spec 编码执行协议（供 java-coder 加载，同时是团队规范自动发现的唯一权威定义）。定义规范发现、按签名从下往上编码、故障边界预检、MODE: FIX、Phase 交接与最终门禁。"
license: MIT
compatibility: opencode
metadata:
  category: java-coding
---

# Java Spec 编码执行协议

本技能定义 `java-coder` 的执行流水线与**团队规范自动发现规则（Single Source of Truth）**。通用 4 条铁律（只读契约、不新增测试、统一编译 1 次、3 次熔断）见 `java-coder.md`，此处不重复。交接单模板见 [`references/impl-summary-template.md`](references/impl-summary-template.md)。

## 1. 团队规范自动发现与盘点

1. **规范发现（全流程唯一权威）**：扫描仓库根目录与受影响子模块/父级目录的 `CONSTITUTION.md`、`AGENTS.md`、`AGENT.md`/`agent.md`、`RULE.md`、`CLAUDE.md` 及 `.opencode/rules/**/*.md`。冲突时**越靠近改动文件优先级越高**；仅提取与受影响模块相关的硬约束。
2. **技能节奏（Just-in-Time）**：编码期加载本技能 + `java-anti-slop`；交付前自检再按触及层级加载 `java-backend-pitfalls`；`MODE: FIX` 仅看本技能 §3 与 §4.2。
3. **契约与锚点定位**：
   - `design.md` §2（或 `fast-design.md`）是 `AC-1..N` 唯一权威；`ai/spec.md` 提供技术增量与常规需求 §5 任务清单（拆 Phase 时读 `ai/tasks.md`，`Phase >= 2` 先读 `ai/impl-summary.md` §1/§3）。
   - 按 `ai/spec.md` §1.1 的**方法签名 + 参考行号**直达源码，**同一文件多处修改从下往上改**防行号漂移，不对已列出调用方的文件重复全仓 grep。

## 2. 生产代码实现（`MODE: IMPLEMENT`）

1. **核心 Service 动笔前 4 项预检**：
   - 权限/状态/入参校验均在写库、扣库存、发 RPC/MQ 之前（拦截零副作用）；
   - 明确外部依赖强/弱属性（弱依赖超时/宕机时 `try-catch` 降级并打告警日志，绝不拖垮主流程）；
   - 区分**确定性业务拒绝**（下游已回滚，不误补偿）与**结果不确定**（按幂等键补偿）；
   - 批量操作限单批上限，异步任务用显式有界隔离线程池。
2. **连续编码、整批编译**：按任务清单连续实现并勾选 `[x]`，遵循 `java-anti-slop` 7 阶决策梯；全部任务写完后在 §4 统一执行 1 次编译。
3. **多模块 Maven 命令（Windows PowerShell `-D` 加双引号）**：
   ```powershell
   # 受影响模块编译（改公共契约签名时跑 mvn test-compile）
   mvn -pl <module> -am test-compile
   # 仅当修改的类已有对应存量测试类时定向运行
   mvn -pl <module> -am test "-Dtest=<ExistingTest1>,<ExistingTest2>" "-Dsurefire.failIfNoSpecifiedTests=false"
   ```

## 3. 定点修复（`MODE: FIX`）

仅读问题清单指向的文件、直接调用方、`ai/spec.md` 相关条款与 `ai/impl-summary.md` → 最小定点修复生产代码 → 跑通 §4.2 门禁 → 更新 `ai/impl-summary.md` 顶部门禁实录并在 §4 追加修复对照行。

## 4. Phase 交接与交付门禁

### 4.1 非最终 Phase（仅超大需求拆 Phase 时）
勾选本 Phase 任务 → 跑 1 次本 Phase 模块 `test-compile` → `git status --short` 核对零越界 → 增量更新 `ai/impl-summary.md`（写清 §1 隐式决策与 §3 Phase 交接备忘）→ 返回 `STATUS: PHASE <k> DONE`。

### 4.2 最终交付门禁（单次 / 最终 Phase / `MODE: FIX` 必跑）
1. **AC 与 Pitfalls 自检**：逐条核对 `AC-1..N` 并记精确 `文件:行号`（准备写入 `impl-summary.md` §0）；按触及层级过一遍 `java-backend-pitfalls`；改表/SQL 时核对 Entity / Mapper / `init.sql` / `migration_*.sql` 四方一致。
2. **最后一次改完代码后跑编译与定向存量测试**：退出码 `0`；如跑了定向存量测试，确认 0 失败 0 错误 0 跳过并保留 `target/surefire-reports/TEST-*.xml`；若项目配置了 Checkstyle/SpotBugs 则同步清零新增告警。
3. **工作区核对**：同时运行 `git status --short`（含新增未跟踪文件）与 `git diff --stat`，确认零越界、未新增测试文件、`pom.xml` 与契约未篡改。
4. **交接单落盘**：按模板写入精简 `ai/impl-summary.md`（25~45 行，必填 §0 AC 落地对照表、门禁实录、§1 隐式决策、§2 未验证项及按需的 §3/§4）。
